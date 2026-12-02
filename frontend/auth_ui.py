"""Separate staff/customer Streamlit authentication screens."""

import streamlit as st
import auth


def workspace_for_role(role: str) -> str:
    return "staff" if role == "emp" else "customer"


def _go(page: str) -> None:
    st.session_state.auth_page = page
    st.rerun()


def render_auth(workspace: str) -> bool:
    """Render the login flow for one portal; return True after valid login.

    workspace must be 'staff' or 'customer'. Both portals use the same
    authentication backend and PostgreSQL users table, but enforce roles here.
    """
    if workspace not in ("staff", "customer"):
        raise ValueError("workspace must be 'staff' or 'customer'")

    state = st.session_state
    expected_role = "emp" if workspace == "staff" else "customer"

    if state.get("authenticated") and state.get("user"):
        if state["user"].get("role") == expected_role:
            return True
        # Do not allow a session from the other portal to pass this gate.
        for key in ("authenticated", "user", "auth_page", "signup_email",
                    "reset_email", "auth_message"):
            state.pop(key, None)
        state["authenticated"] = False
        state["auth_page"] = "login"

    page = state.get("auth_page", "login")
    portal_title = "Staff Portal" if workspace == "staff" else "Customer Portal"

    st.title(f"Riverside Gadgets · {portal_title}")
    if workspace == "staff":
        st.caption("Employee access only. Use your staff account to sign in.")
    else:
        st.caption("Sign in to access your customer order portal.")

    if page == "login":
        st.subheader("Staff login" if workspace == "staff" else "Customer login")
        state.setdefault("show_login_password", False)
        st.checkbox("Show password", key="show_login_password")
        with st.form(f"{workspace}_login_form"):
            email = st.text_input("Work email" if workspace == "staff" else "Email address",
                                  key=f"{workspace}_login_email")
            password = st.text_input(
                "Password",
                type="default" if state.get("show_login_password") else "password",
                key=f"{workspace}_login_password",
            )
            submitted = st.form_submit_button("Log in", type="primary", width="stretch")

        if submitted:
            if not auth.validate_email(email):
                st.error("Please enter a valid email address.")
            else:
                success, user = auth.login_user(email, password)
                if success and user.get("role") == expected_role:
                    state.authenticated = True
                    state.user = user
                    state.auth_workspace = workspace
                    st.rerun()
                elif success:
                    st.error(
                        "This account does not have staff access."
                        if workspace == "staff"
                        else "This account is a staff account. Please use the staff portal."
                    )
                else:
                    st.error("Invalid email or password, or too many failed attempts.")

        if st.button("Forgot password?"):
            _go("reset_request")

        if workspace == "customer":
            if st.button("Create a customer account"):
                _go("signup")
        else:
            st.info("Customer accounts cannot register for staff access. Contact the system administrator for an employee account.")

    elif page == "signup" and workspace == "customer":
        st.subheader("Create a customer account")
        st.checkbox("Show password", key="show_signup_password")
        with st.form("customer_signup_form"):
            name = st.text_input("Full name")
            email = st.text_input("Email address")
            password = st.text_input(
                "Password (at least 8 characters)",
                type="default" if state.get("show_signup_password") else "password",
            )
            submitted = st.form_submit_button("Send verification code", type="primary")
        if submitted:
            ok, message = auth.begin_signup(name, email, password)
            if ok:
                state.signup_email = email.strip().lower()
                state.auth_message = message
                _go("verify_signup")
            else:
                st.error(message)
        if st.button("Back to customer login"):
            _go("login")

    elif page == "verify_signup" and workspace == "customer":
        st.subheader("Verify your email")
        st.info(state.get("auth_message", "Enter the six-digit code sent to your email."))
        with st.form("verify_signup_form"):
            code = st.text_input("6-digit verification code", max_chars=6)
            submitted = st.form_submit_button("Verify and create account", type="primary")
        if submitted:
            ok, message = auth.confirm_signup(state.get("signup_email", ""), code.strip())
            if ok:
                state.pop("signup_email", None)
                state.pop("auth_message", None)
                st.success(message)
                _go("login")
            else:
                st.error(message)
        if st.button("Back to customer login"):
            _go("login")

    elif page == "reset_request":
        st.subheader("Reset password")
        with st.form(f"{workspace}_reset_request_form"):
            email = st.text_input("Email address")
            submitted = st.form_submit_button("Send reset code", type="primary")
        if submitted:
            ok, message = auth.begin_password_reset(email)
            if ok:
                state.reset_email = email.strip().lower()
                state.auth_message = message
                _go("reset_confirm")
            else:
                st.error(message)
        if st.button("Back to login"):
            _go("login")

    elif page == "reset_confirm":
        st.subheader("Enter reset code")
        st.info(state.get("auth_message", "If the account exists, a code was sent."))
        st.checkbox("Show new password", key="show_reset_password")
        with st.form(f"{workspace}_reset_confirm_form"):
            code = st.text_input("6-digit reset code", max_chars=6)
            password = st.text_input(
                "New password (at least 8 characters)",
                type="default" if state.get("show_reset_password") else "password",
            )
            submitted = st.form_submit_button("Reset password", type="primary")
        if submitted:
            ok, message = auth.complete_password_reset(
                state.get("reset_email", ""), code.strip(), password
            )
            if ok:
                state.pop("reset_email", None)
                state.pop("auth_message", None)
                st.success(message)
                _go("login")
            else:
                st.error(message)
        if st.button("Back to login"):
            _go("login")

    else:
        # Staff portal has no sign-up route.
        state.auth_page = "login"
        st.rerun()

    return False


def render_account_controls() -> None:
    """Display account settings, logout and account deletion."""
    user = st.session_state.get("user")
    if not user:
        return

    with st.expander("Account settings"):
        st.write(f"Signed in as {user['full_name']} ({user['role']}).")

        if st.button("Logout", key="logout_button"):
            # Clear authentication and temporary portal/chat state.
            st.session_state.clear()
            st.session_state["authenticated"] = False
            st.session_state["auth_page"] = "login"
            st.rerun()

        st.divider()
        with st.form("delete_account_form"):
            confirm_password = st.text_input(
                "Re-enter your password to delete this account",
                type="password",
            )
            submitted = st.form_submit_button("Delete account permanently")

        if submitted:
            ok, message = auth.delete_account(user["email"], confirm_password)
            if ok:
                st.session_state.clear()
                st.session_state["authenticated"] = False
                st.session_state["auth_page"] = "login"
                st.success(message)
                st.rerun()
            else:
                st.error(message)
