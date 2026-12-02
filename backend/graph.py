"""LangGraph workflow for ticket triage, reply routing, risk review and delivery.

PostgreSQL-backed checkpoints keep interrupted human approvals available after
the Streamlit process restarts.
"""

import os
import operator
import uuid
from typing import Annotated, Literal, TypedDict

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

import db
import gmail_tool
import response_routing
import tools

load_dotenv()

REFUND_LIMIT_RM = 100

NODE_TITLES = {
    "triage": "Triage the ticket",
    "response_mode": "Choose a reply channel",
    "lookup": "Look up the order",
    "policy": "Find the policy",
    "draft": "Draft a reply",
    "risk_check": "Check the risks",
    "human_review": "Human review",
    "send": "Send the reply",
    "direct_reply": "Reply in chat",
    "escalate": "Escalate to team lead",
}

# Keep one connection pool and checkpointer for the lifetime of this process.
# Streamlit's st.cache_resource around build_graph() also reuses the compiled graph.
_CHECKPOINT_POOL = None
_CHECKPOINTER = None


def get_llm():
    """Create the configured chat model."""
    return init_chat_model(
        model=os.environ["LLM_MODEL"],
        model_provider=os.environ["LLM_PROVIDER"],
    )


class SupportState(TypedDict, total=False):
    ticket: str
    customer_email: str
    category: str
    urgency: str
    sentiment: str
    summary: str
    refund_requested: bool
    order_id: str
    order: dict
    policy: str
    draft: str
    response_mode: str
    acknowledgement_only: bool
    risk_reasons: list[str]
    needs_human: bool
    decision: str
    final_reply: str
    delivery: str
    log: Annotated[list[str], operator.add]


class Triage(BaseModel):
    category: Literal["shipping", "refund", "product_issue", "account", "legal", "other"]
    urgency: Literal["low", "medium", "high"]
    sentiment: Literal["positive", "neutral", "negative", "angry"]
    order_id: str | None = Field(
        default=None,
        description="Order number if the customer wrote one",
    )
    refund_requested: bool = Field(
        description="True only if the customer asks for money back",
    )
    summary: str = Field(description="One short sentence: what the customer wants")


class ResponseMode(BaseModel):
    channel: Literal["chat", "email"]
    acknowledgement_only: bool = Field(
        description="True only for an email that confirms receipt and states no outcome",
    )


def triage(state: SupportState):
    try:
        result = get_llm().with_structured_output(Triage).invoke(
            "Triage this support ticket. Classify category, urgency and sentiment; "
            "extract any order number; summarize the request in one sentence.\n\n"
            "Ticket:\n"
            + state["ticket"]
        )
        info = result.model_dump()
    except Exception as error:
        info = {
            "category": "other",
            "urgency": "medium",
            "sentiment": "neutral",
            "order_id": None,
            "refund_requested": False,
            "summary": "Triage failed; a person must read this ticket.",
        }
        return {
            **info,
            "log": [
                f"Triage failed ({type(error).__name__}); sent to a person."
            ],
        }

    return {
        **info,
        "log": [
            f"Category {info['category']}, urgency {info['urgency']}, "
            f"sentiment {info['sentiment']}."
        ],
    }


def choose_response_mode(state: SupportState):
    """Let the LLM recommend a channel, then apply deterministic safety rules."""
    try:
        result = get_llm().with_structured_output(ResponseMode).invoke(
            "Use chat for routine, low-risk questions, including simple order-status "
            "or tracking questions when the order record can answer them. Use email "
            "for complaints, refunds, damaged items, legal issues and decisions. "
            "Set acknowledgement_only only when the email confirms receipt "
            "without deciding the complaint.\n\n"
            f"Category: {state.get('category')}\n"
            f"Refund requested: {state.get('refund_requested')}\n"
            f"Ticket: {state['ticket']}\n"
            f"Draft: {state.get('draft', '')}"
        )
        proposed_mode = result.channel
        proposed_ack = result.acknowledgement_only
        note = "Response channel selected."
    except Exception as error:
        proposed_mode, proposed_ack = "email", False
        note = (
            f"Channel selection failed ({type(error).__name__}); using email."
        )

    order = state.get("order") or {}
    selected = response_routing.response_decision(
        proposed_mode,
        proposed_ack,
        state["ticket"],
        state.get("category", "other"),
        state.get("refund_requested", False),
        order.get("status", ""),
    )

    changes = {
        **selected,
        "log": [note + f" Route: {selected['response_mode']}."],
    }

    if selected["acknowledgement_only"]:
        changes["draft"] = (
            f"{tools.greeting(order)}\n\n"
            "Thank you for contacting us. We acknowledge your report that your "
            "parcel is marked delivered but has not arrived. The order record "
            "shows a delivered status, but that alone does not confirm receipt. "
            "Our support team will review your report and follow up. This message "
            "confirms receipt of your concern only; it does not decide the "
            "complaint or offer a refund.\n\n"
            "Riverside Gadgets Support"
        )
        changes["log"].append(
            "Draft limited to an acknowledgement; no complaint outcome was stated."
        )

    return changes


def lookup(state: SupportState):
    order = tools.find_order(
        state.get("order_id"),
        state.get("customer_email"),
    )

    if (
        order
        and order["customer_email"].strip().lower()
        != state["customer_email"].strip().lower()
    ):
        return {
            "order": None,
            "log": [
                "That order belongs to another e-mail address; "
                "its details stay hidden."
            ],
        }

    return {
        "order": order,
        "log": [tools.describe_order(order)],
    }


def policy(state: SupportState):
    policy_text = tools.search_policy(
        state["category"],
        state["ticket"],
    )
    return {
        "policy": policy_text,
        "log": [
            "Policy found."
            if policy_text
            else "No policy text matches this ticket."
        ],
    }


def draft(state: SupportState):
    reply = get_llm().invoke(
        "You are a polite Riverside Gadgets support agent in Malaysia. "
        "Write an 80-120 word email. Use only the ticket, order facts and policy "
        "below. Never invent facts, dates, tracking numbers or promises. Approve "
        "a refund only when policy permits the amount and the order is inside its "
        "return window. Do not ask for information already provided. For lawyers, "
        "legal action or chargebacks, do not argue or promise an outcome; say a "
        "team will contact the customer.\n"
        f"Start exactly: {tools.greeting(state.get('order'))}\n"
        "Sign off 'Riverside Gadgets Support'.\n\n"
        f"Ticket: {state['ticket']}\n"
        f"Request: {state['summary']}\n"
        f"Order facts: {tools.describe_order(state.get('order'))}\n"
        f"Policy: {state.get('policy') or '(none)'}"
    )

    return {
        "draft": reply.content.strip(),
        "log": ["Reply drafted."],
    }


def risk_check(state: SupportState):
    reasons = []
    text = state["ticket"].lower()
    order = state.get("order")

    if any(word in text for word in tools.LEGAL_WORDS):
        reasons.append("Legal or chargeback threat")

    if state.get("sentiment") == "angry":
        reasons.append("Angry customer")

    if state.get("urgency") == "high":
        reasons.append("High urgency")

    if state.get("refund_requested") and order is None:
        reasons.append("Refund requested but no matching order")

    if (
        state.get("refund_requested")
        and order
        and order["amount_rm"] > REFUND_LIMIT_RM
    ):
        reasons.append(
            f"Refund of RM {order['amount_rm']:.2f} is above "
            f"the RM {REFUND_LIMIT_RM} agent limit"
        )

    if (
        not state.get("policy")
        and state.get("response_mode") != "chat"
        and not state.get("acknowledgement_only")
    ):
        reasons.append("No matching policy text for this email request")

    if (state.get("summary") or "").startswith("Triage failed"):
        reasons.append("Triage failed; a person must read the ticket")

    return {
        "risk_reasons": reasons,
        "needs_human": bool(reasons),
        "log": [
            (
                "Human review needed: " + "; ".join(reasons)
                if reasons
                else "No risk found: reply can proceed automatically."
            )
        ],
    }


def human_review(state: SupportState):
    """Pause the graph until an employee approves, edits or rejects the draft."""
    answer = interrupt(
        {
            "ticket": state["ticket"],
            "draft": state["draft"],
            "reasons": state["risk_reasons"],
        }
    )

    if answer["action"] == "reject":
        return {
            "decision": "rejected",
            "log": [
                "Person in charge rejected the draft. "
                f"Note: {answer.get('note') or '-'}"
            ],
        }

    reply_text = (answer.get("text") or state["draft"]).strip()
    edited = reply_text != state["draft"].strip()

    return {
        "decision": "edited" if edited else "approved",
        "final_reply": reply_text,
        "log": [
            "Person edited the reply."
            if edited
            else "Person approved the reply."
        ],
    }


def send(state: SupportState):
    reply = state.get("final_reply") or state["draft"]
    order = state.get("order")

    subject = "Your support request"
    if order:
        subject += f" - order {order['order_id']}"

    delivery = gmail_tool.send_email(
        state["customer_email"],
        subject,
        reply,
    )

    return {
        "final_reply": reply,
        "decision": state.get("decision") or "auto",
        "delivery": delivery,
        "log": [delivery],
    }


def direct_reply(state: SupportState):
    result = get_llm().invoke(
        "Answer this routine customer question directly in the support chat, "
        "in plain language and at most 80 words. Do not invent shop policies, "
        "order details or promises. If it needs an order or policy decision, "
        "direct the customer to the support team.\n\n"
        "Customer message:\n"
        + state["ticket"]
    )

    return {
        "final_reply": result.content.strip(),
        "decision": "chat",
        "log": [
            "Routine question answered directly in chat; no email sent."
        ],
    }


def escalate(state: SupportState):
    return {
        "final_reply": "",
        "decision": "rejected",
        "log": ["Case escalated to a team lead. No reply was sent."],
    }


def after_risk_check(state: SupportState):
    if state["needs_human"]:
        return "human_review"

    if state.get("response_mode") == "chat":
        return "direct_reply"

    return "send"


def after_review(state: SupportState):
    if state["decision"] == "rejected":
        return "escalate"

    if state.get("response_mode") == "chat":
        return "direct_reply"

    return "send"


def _get_checkpointer():
    """Create and initialise one PostgreSQL checkpointer for this app process."""
    global _CHECKPOINT_POOL, _CHECKPOINTER

    if _CHECKPOINTER is None:
        _CHECKPOINT_POOL = ConnectionPool(
            conninfo=db.conninfo(),
            min_size=1,
            max_size=5,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
            open=False,
        )
        _CHECKPOINT_POOL.open()
        _CHECKPOINT_POOL.wait()

        _CHECKPOINTER = PostgresSaver(_CHECKPOINT_POOL)
        _CHECKPOINTER.setup()

    return _CHECKPOINTER


def build_graph():
    builder = StateGraph(SupportState)

    nodes = [
        ("triage", triage),
        ("response_mode", choose_response_mode),
        ("lookup", lookup),
        ("policy", policy),
        ("draft", draft),
        ("risk_check", risk_check),
        ("human_review", human_review),
        ("send", send),
        ("direct_reply", direct_reply),
        ("escalate", escalate),
    ]

    for name, function in nodes:
        builder.add_node(name, function)

    builder.add_edge(START, "triage")
    builder.add_edge("triage", "lookup")
    builder.add_edge("lookup", "policy")
    builder.add_edge("policy", "response_mode")

    def after_response_mode(state: SupportState):
        if state.get("response_mode") == "email" and not state.get("acknowledgement_only"):
            return "draft"
        return "risk_check"

    builder.add_conditional_edges(
        "response_mode",
        after_response_mode,
        ["draft", "risk_check"],
    )
    builder.add_edge("draft", "risk_check")

    builder.add_conditional_edges(
        "risk_check",
        after_risk_check,
        ["human_review", "send", "direct_reply"],
    )
    builder.add_conditional_edges(
        "human_review",
        after_review,
        ["send", "direct_reply", "escalate"],
    )

    for node in ("send", "direct_reply", "escalate"):
        builder.add_edge(node, END)

    return builder.compile(checkpointer=_get_checkpointer())


def new_thread_id():
    """Return a unique checkpoint thread ID for a support case."""
    return uuid.uuid4().hex


def _config(thread_id: str):
    return {"configurable": {"thread_id": thread_id}}


def start_case(graph, thread_id: str, ticket: str, email: str):
    """Start a ticket workflow using its persistent thread ID."""
    yield from graph.stream(
        {
            "ticket": ticket,
            "customer_email": email,
            "log": [],
        },
        _config(thread_id),
        stream_mode="updates",
    )


def resume_case(graph, thread_id: str, answer: dict):
    """Resume a paused approval workflow."""
    yield from graph.stream(
        Command(resume=answer),
        _config(thread_id),
        stream_mode="updates",
    )


def case_state(graph, thread_id: str):
    """Return the saved state for a support case."""
    return graph.get_state(_config(thread_id)).values


def pending_review(graph, thread_id: str):
    """Return the saved human-review interrupt, if this case is waiting."""
    for task in graph.get_state(_config(thread_id)).tasks:
        if task.interrupts:
            return task.interrupts[0].value

    return None
