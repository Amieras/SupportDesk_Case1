"""Staff console: shared authentication, support dashboard and approval queue."""

import json
from pathlib import Path

import streamlit as st

import auth_ui
import cases
import gmail_tool
import graph as support
import tools


st.set_page_config(
    page_title="Support desk agent",
    page_icon=":ledger:",
    layout="wide",
)

# Staff-only login; customer accounts use order_app.py.
if not auth_ui.render_auth("staff"):
    st.stop()

user = st.session_state.user

# Only employee accounts can use this workspace.
if auth_ui.workspace_for_role(user.get("role")) != "staff":
    st.warning(
        "This is the employee work area. Customer accounts should use the customer portal."
    )
    st.markdown(
        "Run `streamlit run order_app.py --server.port 8614` "
        "to open the customer portal."
    )
    auth_ui.render_account_controls()
    st.stop()

auth_ui.render_account_controls()


@st.cache_resource
def get_graph():
    """Build the workflow once and reuse its PostgreSQL checkpointer."""
    return support.build_graph()


try:
    app_graph = get_graph()
except Exception as error:
    st.error(
        "Could not initialise the support workflow or PostgreSQL checkpoint "
        f"storage ({type(error).__name__}). Check your database connection, "
        "DB_PASSWORD, and database permissions."
    )
    st.stop()


data_path = Path(__file__).parent / "data" / "sample_tickets.json"

try:
    datas = json.loads(data_path.read_text(encoding="utf-8"))
except Exception as error:
    st.error(
        "Could not load data/sample_tickets.json "
        f"({type(error).__name__})."
    )
    st.stop()


st.title("Staff support desk")
st.caption(f"Signed in as {user['full_name']} · employee workspace")

tab_dashboard, tab_pending, tab_work = st.tabs(
    ["Work dashboard", "Pending approvals", "Handle a ticket"]
)


with tab_dashboard:
    st.subheader("Work overview")

    try:
        counts = cases.dashboard_counts()

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Completed · past 7 days", counts["week"])
        col2.metric("Completed · yesterday", counts["yesterday"])
        col3.metric("Completed · today", counts["today"])
        col4.metric("Pending · today", counts["pending_today"])

    except Exception as error:
        st.error(
            "The work database is not ready "
            f"({type(error).__name__}). Check your .env settings and database tables."
        )


with tab_pending:
    st.subheader("Pending approvals")

    try:
        pending = cases.pending_cases()
    except Exception as error:
        pending = []
        st.error(
            "Could not load the approval queue "
            f"({type(error).__name__}). Check the PostgreSQL setup."
        )

    if not pending:
        st.info("There are no pending approvals.")

    else:
        choices = {
            (
                f"{row['created_by']} · {row['customer_email']} · "
                f"{row['thread_id'][:8]}"
            ): row
            for row in pending
        }

        selected_label = st.selectbox(
            "Choose a case",
            list(choices.keys()),
        )
        row = choices[selected_label]

        st.write("**Customer ticket**")
        st.write(row["ticket"])

        # The saved LangGraph interrupt is the authoritative approval state.
        # Never send an email directly if the checkpoint cannot be recovered.
        try:
            interrupt_data = support.pending_review(
                app_graph,
                row["thread_id"],
            )
        except Exception as error:
            interrupt_data = None
            st.error(
                "Could not retrieve this case's saved approval checkpoint "
                f"({type(error).__name__}). No action can be taken until the "
                "checkpoint is available."
            )

        if not interrupt_data:
            st.warning(
                "This case is listed as pending in the work database, but its "
                "LangGraph approval checkpoint was not found. The system will "
                "not send or reject it automatically. Check that the same "
                "PostgreSQL database and thread ID are being used."
            )

        else:
            draft_text = interrupt_data.get("draft") or row.get("draft") or ""
            reasons = (
                interrupt_data.get("reasons")
                or row.get("risk_reasons")
                or []
            )

            st.warning(
                "Human decision required: "
                + "; ".join(reasons)
            )

            edited = st.text_area(
                "Draft reply (edit before approving if needed)",
                value=draft_text,
                key=f"pending_edit_{row['case_id']}",
                height=220,
            )

            note = st.text_input(
                "Note (used when rejecting)",
                key=f"pending_note_{row['case_id']}",
            )

            approve_col, reject_col = st.columns(2)

            if approve_col.button(
                "Approve and send",
                type="primary",
                key=f"approve_{row['case_id']}",
            ):
                try:
                    answer = {
                        "action": "approve",
                        "text": edited,
                        "note": note,
                    }

                    for update in support.resume_case(
                        app_graph,
                        row["thread_id"],
                        answer,
                    ):
                        for node, changes in update.items():
                            if node != "__interrupt__":
                                log_lines = changes.get("log", [])
                                if log_lines:
                                    st.write(
                                        f"**{support.NODE_TITLES.get(node, node)}**: "
                                        + " ".join(log_lines)
                                    )

                    values = support.case_state(
                        app_graph,
                        row["thread_id"],
                    )
                    cases.save_case_state(
                        row["thread_id"],
                        values,
                    )

                    if values.get("delivery"):
                        st.success("Approved case sent.")
                    else:
                        st.warning(
                            "The approval workflow resumed, but no delivery "
                            "confirmation was returned. Check the case status "
                            "before trying again."
                        )

                    st.rerun()

                except gmail_tool.MailError as error:
                    st.error(f"Not sent: {error}")

                except Exception as error:
                    st.error(
                        "Could not complete this approval "
                        f"({type(error).__name__})."
                    )

            if reject_col.button(
                "Reject and escalate",
                key=f"reject_{row['case_id']}",
            ):
                try:
                    for update in support.resume_case(
                        app_graph,
                        row["thread_id"],
                        {
                            "action": "reject",
                            "note": note,
                        },
                    ):
                        for node, changes in update.items():
                            if node != "__interrupt__":
                                log_lines = changes.get("log", [])
                                if log_lines:
                                    st.write(
                                        f"**{support.NODE_TITLES.get(node, node)}**: "
                                        + " ".join(log_lines)
                                    )

                    values = support.case_state(
                        app_graph,
                        row["thread_id"],
                    )
                    cases.save_case_state(
                        row["thread_id"],
                        values,
                    )

                    st.warning("Case escalated. No reply was sent.")
                    st.rerun()

                except Exception as error:
                    st.error(
                        "Could not reject this case "
                        f"({type(error).__name__})."
                    )


with tab_work:
    st.subheader("Process a customer ticket")

    if not datas:
        st.warning("There are no sample tickets in data/sample_tickets.json.")

    else:
        choice = st.selectbox(
            "Sample tickets",
            range(len(datas)),
            format_func=lambda index: datas[index]["title"],
        )

        ticket = st.text_area(
            "Customer ticket",
            value=datas[choice]["text"],
            height=160,
            key="ticket_text",
        )

        email = st.text_input(
            "Customer email",
            value=datas[choice]["email"],
            key="ticket_email",
        )

        if st.button("Run the agent", type="primary"):
            if not ticket.strip() or not email.strip():
                st.error(
                    "Enter both the ticket and the customer's email address."
                )

            else:
                thread_id = support.new_thread_id()
                st.session_state.current_thread_id = thread_id

                try:
                    cases.create_case(
                        thread_id,
                        ticket,
                        email,
                        user["email"],
                    )

                    with st.status(
                        "Agent is processing the case...",
                        expanded=True,
                    ) as status:
                        try:
                            for update in support.start_case(
                                app_graph,
                                thread_id,
                                ticket,
                                email,
                            ):
                                for node, changes in update.items():
                                    if node != "__interrupt__":
                                        log_lines = changes.get("log", [])
                                        if log_lines:
                                            st.write(
                                                f"**{support.NODE_TITLES.get(node, node)}**: "
                                                + " ".join(log_lines)
                                            )

                            values = support.case_state(
                                app_graph,
                                thread_id,
                            )

                            needs_review = (
                                support.pending_review(
                                    app_graph,
                                    thread_id,
                                )
                                is not None
                            )

                            cases.save_case_state(
                                thread_id,
                                values,
                                pending=needs_review,
                            )

                            if needs_review:
                                status.update(
                                    label="Waiting for human approval",
                                    state="running",
                                    expanded=True,
                                )
                            else:
                                status.update(
                                    label="Case finished",
                                    state="complete",
                                    expanded=False,
                                )

                        except gmail_tool.MailError as error:
                            values = support.case_state(
                                app_graph,
                                thread_id,
                            )
                            cases.save_case_state(
                                thread_id,
                                values,
                                failed=True,
                            )
                            st.error(f"NOT SENT: {error}")
                            status.update(
                                label="Not sent",
                                state="error",
                                expanded=True,
                            )

                    values = support.case_state(
                        app_graph,
                        thread_id,
                    )

                    if (
                        values.get("response_mode") == "chat"
                        and values.get("final_reply")
                    ):
                        st.success(
                            "Answered directly in chat. No email was sent."
                        )
                        st.info(values["final_reply"])

                    elif values.get("delivery"):
                        st.success(values["delivery"])
                        st.text_area(
                            "Reply sent",
                            value=values.get("final_reply", ""),
                            disabled=True,
                        )

                    elif support.pending_review(
                        app_graph,
                        thread_id,
                    ):
                        st.info(
                            "This case is waiting in the Pending approvals tab."
                        )

                    st.caption(
                        f"Decision: {values.get('decision', 'pending')} · "
                        f"Route: {values.get('response_mode', 'email')}"
                    )

                    with st.expander("Order and policy details"):
                        st.write(
                            tools.describe_order(values.get("order"))
                        )

                        if values.get("policy"):
                            st.text(values["policy"])

                except Exception as error:
                    try:
                        current_values = support.case_state(app_graph, thread_id)
                        cases.save_case_state(thread_id, current_values, failed=True)
                    except Exception:
                        pass
                    st.error(
                        "Could not process this case "
                        f"({type(error).__name__}). Check the LLM and database setup."
                    )
                    with st.expander("Technical details"):
                        st.exception(error)


with st.sidebar:
    st.header("Support Desk")
    st.caption(
        "Triage → channel choice → order/policy lookup → draft → "
        "risk check → approval or reply"
    )
    st.caption(
        "Human review is required for legal risk, angry/high-urgency tickets, "
        f"and refunds over RM {support.REFUND_LIMIT_RM}."
    )
