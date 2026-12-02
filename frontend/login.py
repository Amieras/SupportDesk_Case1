import streamlit as st
import auth


def show_login():
    st.title("Support Desk")
    st.subheader("Login")

    with st.form("login_form"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")

        submitted = st.form_submit_button(
            "Login",
            type="primary",
            width="stretch"
        )

    if submitted:
        success, user = auth.login_user(email, password)

        if success:
            st.session_state.authenticated = True
            st.session_state.user = user

            st.success(f"Welcome, {user['full_name']}!")
            st.rerun()
        else:
            st.error("Invalid email or password.")

    st.divider()

    col1, col2 = st.columns(2)

    with col1:
        if st.button("Sign Up", width="stretch"):
            st.session_state.auth_page = "signup"
            st.rerun()

    with col2:
        if st.button("Forgot Password?", width="stretch"):
            st.session_state.auth_page = "forgot_password"
            st.rerun()