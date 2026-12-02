"""STEP 8: order_app.py - the customer's chat. No sign-up. The privacy notice is the first thing in the first chat.

   notice (choose: with AI / without AI) -> order number -> e-mail -> code -> order status and questions

   streamlit run order_app.py --server.port 8614 --server.address 127.0.0.1

"""

import json

import re

import secrets

import time

import psycopg

import streamlit as st

import chat

import db

import privacy

import tools

import verify

import auth_ui

# the words on the screen, in both languages (section 7(3): notice and choice in the national and English languages)

WORDS = {

    "en": {"title": "Check your order", "read": "Privacy notice", "choose": "First choose one of the buttons above",

           "agree": "Agree and chat with AI", "without": "Continue without AI", "end": "End chat",

           "ask_order": "What is your order number? For example RG-1003.",

           "bad_order": "I did not find an order number. Type it as written, for example RG-1003.",

           "ask_email": "What is the e-mail address on that order?",

           "bad_email": "That is not an e-mail address. Please type it again.",

           "sent": "If these details match an order, a 6-digit code is on its way to that e-mail address. Type the code. "

                   "Type NEW to start with other details.",

           "bad_code": "Type the 6-digit code, or NEW to start with other details.",

           "verified": "Verified. Here is your order:", "ask_ai": "You can now ask about this order.",

           "no_ai": "The AI chat is off, so here is your order from our records:",

           "turn_on": "Turn on the AI chat", "withdraw": "Withdraw my consent", "withdrawn": "Consent withdrawn. The AI chat is off.",

           "turned_on": "The AI chat is on. Ask about this order.", "download": "Download my data",

           "hint_order": "Order number", "hint_email": "E-mail address", "hint_code": "6-digit code",

           "hint_ask": "Ask about this order"},

    "ms": {"title": "Semak pesanan anda", "read": "Notis privasi", "choose": "Pilih satu butang di atas dahulu",

           "agree": "Setuju dan sembang AI", "without": "Teruskan tanpa AI", "end": "Tamatkan sembang",

           "ask_order": "Apakah nombor pesanan anda? Contohnya RG-1003.",

           "bad_order": "Nombor pesanan tidak dijumpai. Taip seperti yang tertulis, contohnya RG-1003.",

           "ask_email": "Apakah alamat e-mel pada pesanan itu?",

           "bad_email": "Itu bukan alamat e-mel. Sila taip semula.",

           "sent": "Jika butiran ini sepadan dengan pesanan, kod 6 digit sedang dihantar ke alamat e-mel tersebut. "

                   "Taip kod itu. Taip BARU untuk mula dengan butiran lain.",

           "bad_code": "Taip kod 6 digit, atau BARU untuk mula dengan butiran lain.",

           "verified": "Disahkan. Ini pesanan anda:", "ask_ai": "Anda boleh bertanya tentang pesanan ini.",

           "no_ai": "Sembang AI dimatikan, jadi ini pesanan anda daripada rekod kami:",

           "turn_on": "Hidupkan sembang AI", "withdraw": "Tarik balik persetujuan",

           "withdrawn": "Persetujuan ditarik balik. Sembang AI dimatikan.",

           "turned_on": "Sembang AI dihidupkan. Tanya tentang pesanan ini.", "download": "Muat turun data saya",

           "hint_order": "Nombor pesanan", "hint_email": "Alamat e-mel", "hint_code": "Kod 6 digit",

           "hint_ask": "Tanya tentang pesanan ini"},

}

st.set_page_config(page_title="Riverside Gadgets: check your order", page_icon=":speech_balloon:")

# Initialize authentication state before rendering the authentication UI.
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False
if "user" not in st.session_state:
    st.session_state.user = None
if "auth_page" not in st.session_state:
    st.session_state.auth_page = "login"

if not auth_ui.render_auth("customer"):

    st.stop()

if auth_ui.workspace_for_role(st.session_state.user.get("role")) != "customer":

    st.warning("This account is an employee account. Open the staff app with `streamlit run app.py`.")

    auth_ui.render_account_controls()

    st.stop()

auth_ui.render_account_controls()

language = privacy.LANGUAGES[st.radio("Language / Bahasa", list(privacy.LANGUAGES), horizontal=True, key="language")]

T = WORDS[language]

st.title(T["title"])

@st.cache_resource(ttl=3600)

def housekeeping() -> None:

    privacy.purge()                                    # at most once an hour while the page is used

# nothing is asked of the visitor until the database and the privacy settings are ready

if privacy.problems():

    st.error("This page is not set up yet. Run: python manage.py check-db")

    st.stop()

try:

    with db.connect() as conn:

        conn.execute("SELECT 1 FROM challenges, notices, acknowledgements, consents, access_log LIMIT 1")

    housekeeping()

except (psycopg.Error, RuntimeError):

    st.error("The database is not ready. Run: python manage.py check-db")

    st.stop()

state = st.session_state

SESSION_KEYS = ("step", "ref", "messages", "history", "order_id", "email", "challenge", "seen", "tick", "tick_later")

def end_chat() -> None:

    for name in SESSION_KEYS:

        state.pop(name, None)

if "step" in state and time.time() - state.get("seen", 0) > privacy.IDLE_MINUTES * 60:

    end_chat()

if "step" not in state:

    state.step, state.ref, state.messages, state.history = "notice", secrets.token_urlsafe(24), [], []

state.seen = time.time()

def say(text: str, who: str = "assistant") -> None:

    state.messages.append((who, text))

def mask(email: str) -> str:

    name, _, domain = email.partition("@")

    return f"{name[:1]}***@{domain}"

def choose(ai: bool) -> None:

    if ai and not state.get("tick"):

        return

    privacy.record_choice(state.ref, language, ai)

    state.step = "order"

    say(WORDS[language]["ask_order"])

def current_order() -> dict | None:

    return verify.find_order(state.order_id, state.email)

def received() -> None:

    """One message from the customer. Before verification, plain code reads it: nothing goes to the AI.

    The transcript never keeps the raw text, only the part that was used, masked or redacted."""

    text = (state.typed or "").strip()

    state.seen = time.time()

    if state.step in ("email", "code") and text.upper() in ("NEW", "BARU"):

        state.step = "order"

        say(text.upper(), "user")

        say(T["ask_order"])

    elif state.step == "order":

        found = re.search(r"\b[A-Za-z]{2}-\d{3,10}\b", text)

        say(found.group().upper() if found else "...", "user")

        if not found:

            say(T["bad_order"])

            return

        state.order_id, state.step = found.group().upper(), "email"

        say(T["ask_email"])

    elif state.step == "email":

        found = re.search(r'[^@\s,;<>"\\]+@[^@\s,;<>"\\]+\.[A-Za-z]{2,}', text)

        email = found.group().lower().rstrip(".") if found else ""

        say(mask(email) if email else "...", "user")

        if not email:

            say(T["bad_email"])

            return

        try:

            state.challenge = verify.request_code(state.order_id, email)

            state.email, state.step = email, "code"

            say(T["sent"])

        except verify.VerifyError as error:

            say(str(error))

    elif state.step == "code":

        found = re.search(r"(?<!\d)\d{6}(?!\d)", text)

        say("••••••" if found else "...", "user")

        if not found:

            say(T["bad_code"])

            return

        try:

            state.order_id = verify.confirm(state.challenge, found.group(), state.email)

        except verify.VerifyError as error:

            say(f"{error} {T['bad_code']}")

            return

        privacy.link(state.ref, state.email, state.order_id)

        state.step = "ready"

        say(f"{T['verified']}\n{tools.describe_order(current_order())}")

        if privacy.has_consent(state.ref):

            say(T["ask_ai"])

    elif state.step == "ready":

        order = current_order()

        if not order:

            end_chat()

        elif not privacy.has_consent(state.ref):          # straight from the records: no AI, nothing sent abroad

            say(privacy.redact(text), "user")

            say(f"{T['no_ai']}\n{tools.describe_order(order)}")

        else:

            try:

                with st.spinner("..."):

                    sent, reply = chat.ask(order, state.email, state.ref, text, state.history)

                say(sent, "user")

                say(reply)

                state.history += [{"role": "customer", "content": sent}, {"role": "agent", "content": reply}]

            except chat.ChatError as error:

                say(str(error))

def turn_on() -> None:

    if state.get("tick_later"):

        privacy.give_consent(state.ref, state.email, state.order_id, language)

        say(WORDS[language]["turned_on"])

def take_back() -> None:

    privacy.withdraw(state.ref, state.email, state.order_id)

    state.history = []

    state.pop("tick", None)

    state.pop("tick_later", None)

    say(WORDS[language]["withdrawn"])

if state.step != "notice":

    st.button(T["end"], on_click=end_chat)

window = st.container(height=460)

with window:

    with st.chat_message("assistant"):                 # the first message of every chat is the notice

        if state.step == "notice":

            st.markdown(privacy.notice(language))

        else:

            with st.expander(T["read"]):

                st.markdown(privacy.notice(language))

    for who, text in state.messages:

        with st.chat_message(who):

            st.text(text)                              # st.text: shown as it is, never as a page

if state.step == "notice":

    st.checkbox(privacy.consent_wording(language), key="tick")             # never ticked in advance

    agree, without = st.columns(2)

    agree.button(T["agree"], type="primary", on_click=choose, args=(True,), disabled=not state.get("tick"), width="stretch")

    without.button(T["without"], on_click=choose, args=(False,), width="stretch")

    st.chat_input(T["choose"], disabled=True)          # nothing can be typed before the notice and a choice

    st.stop()

if state.step == "ready":

    order = current_order()

    if not order:

        end_chat()

        st.rerun()

    if privacy.has_consent(state.ref):

        st.button(T["withdraw"], on_click=take_back)

    else:

        st.checkbox(privacy.consent_wording(language), key="tick_later")

        st.button(T["turn_on"], on_click=turn_on, disabled=not state.get("tick_later"))

    st.download_button(T["download"], json.dumps(privacy.export(state.email, order), indent=2, ensure_ascii=False),

                       "my_data.json", "application/json", on_click=privacy.log,

                       args=(state.email, state.order_id, "data_downloaded"))

st.chat_input(T[{"order": "hint_order", "email": "hint_email", "code": "hint_code", "ready": "hint_ask"}[state.step]],

              key="typed", on_submit=received, max_chars=chat.MAX_QUESTION)
