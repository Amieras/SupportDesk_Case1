import streamlit as st
import auth


def show_signup():
    st.title("Support Desk")
    st.subheader("Create an Account")

    with st.form("signup_form"):
        full_name = st.text_input("Full Name")
        email = st.text_input("Email")

        password = st.text_input(
            "Password",
            type="password"
        )

        confirm_password = st.text_input(
            "Confirm Password",
            type="password"
        )

        submitted = st.form_submit_button(
            "Sign Up",
            type="primary",
            width="stretch"
        )

    if submitted:
        if password != confirm_password:
            st.error("Passwords do not match.")

        else:
            success, message = auth.register_user(
                full_name,
                email,
                password
            )

            if success:
                st.success(message)
                st.info("Your account has been created. Please log in.")

                st.session_state.auth_page = "login"
                st.rerun()

            else:
                st.error(message)

    st.divider()

    if st.button("Back to Login", width="stretch"):
        st.session_state.auth_page = "login"
        st.rerun()