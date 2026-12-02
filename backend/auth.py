"""Account validation, email-code verification, login and account deletion."""

import hashlib
import hmac
import re
import secrets

import db
import gmail_tool

ITERATIONS = 600_000
MIN_PASSWORD_LENGTH = 8
CODE_LENGTH = 6
CODE_ATTEMPTS = 5
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\Z")
DUPLICATE_EMAIL_MESSAGE = (
    "Email existed in the system. Please Log in. "
    "Forgot password? Click here to reset password."
)


def validate_email(email: str) -> bool:
    """Accept one complete, syntactically valid e-mail address."""
    return bool(EMAIL_PATTERN.fullmatch((email or "").strip()))


def validate_password(password: str) -> bool:
    """Require at least eight characters, matching the assessment's unspecified 'xx'."""
    return isinstance(password, str) and len(password) >= MIN_PASSWORD_LENGTH


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2 with a random salt."""
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"{ITERATIONS}${salt.hex()}${password_hash.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password hash without leaking comparison timing."""
    try:
        iterations_text, salt_hex, hash_hex = stored_hash.split("$")
        iterations = int(iterations_text)
        if not 100_000 <= iterations <= 1_000_000:
            return False
        salt = bytes.fromhex(salt_hex)
        expected_hash = bytes.fromhex(hash_hex)
        actual_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual_hash, expected_hash)
    except (ValueError, TypeError, AttributeError):
        return False


def _code_hash(code: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode("ascii"), bytes.fromhex(salt_hex), 100_000).hex()


def _new_code() -> tuple[str, str, str]:
    code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
    salt_hex = secrets.token_bytes(16).hex()
    return code, salt_hex, _code_hash(code, salt_hex)


def _normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def begin_signup(full_name: str, email: str, password: str) -> tuple[bool, str]:
    """Check the database before creating a pending account or sending its code."""
    full_name, email = (full_name or "").strip(), _normalise_email(email)
    if not full_name:
        return False, "Please enter your full name."
    if not validate_email(email):
        return False, "Please enter a valid email address."
    if not validate_password(password):
        return False, f"Password must be at least {MIN_PASSWORD_LENGTH} characters."

    try:
        with db.connect() as conn:
            existing = conn.execute("SELECT user_id FROM users WHERE lower(email) = %s", (email,)).fetchone()
            if existing:
                return False, DUPLICATE_EMAIL_MESSAGE

            code, salt_hex, code_hash = _new_code()
            challenge_id = secrets.token_urlsafe(24)
            password_hash = hash_password(password)
            conn.execute(
                """DELETE FROM account_challenges
                   WHERE lower(email) = %s AND purpose = 'signup'""",
                (email,),
            )
            conn.execute(
                """INSERT INTO account_challenges
                   (challenge_id, email, full_name, password_hash, purpose, code_salt,
                    code_hash, expires_at, attempts)
                   VALUES (%s, %s, %s, %s, 'signup', %s, %s, now() + interval '10 minutes', 0)""",
                (challenge_id, email, full_name, password_hash, salt_hex, code_hash),
            )
            gmail_tool.send_email(email, "Verify your Riverside Gadgets account",
                                  f"Your account verification code is {code}. It expires in 10 minutes.")
        return True, "A 6-digit verification code was sent to your email address."
    except Exception as error:
        if isinstance(error, getattr(gmail_tool, "MailError", ())):
            return False, str(error)
        return False, "Unable to start sign-up. Please try again."


def confirm_signup(email: str, code: str) -> tuple[bool, str]:
    """Create the customer account only after a valid one-time code is confirmed."""
    email = _normalise_email(email)
    if not re.fullmatch(r"\d{6}", code or ""):
        return False, "Enter the 6-digit verification code."
    try:
        with db.connect() as conn:
            row = conn.execute(
                """SELECT challenge_id, full_name, password_hash, code_salt, code_hash, attempts
                   FROM account_challenges
                   WHERE lower(email) = %s AND purpose = 'signup' AND expires_at > now()
                   ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
                (email,),
            ).fetchone()
            if not row:
                return False, "That code has expired. Start sign-up again."
            if row["attempts"] >= CODE_ATTEMPTS:
                return False, "Too many incorrect codes. Start sign-up again."
            if not hmac.compare_digest(_code_hash(code, row["code_salt"]), row["code_hash"]):
                conn.execute("UPDATE account_challenges SET attempts = attempts + 1 WHERE challenge_id = %s",
                             (row["challenge_id"],))
                return False, "The verification code is incorrect."
            conn.execute(
                """INSERT INTO users (full_name, email, password_hash, role, is_active)
                   VALUES (%s, %s, %s, 'customer', true)""",
                (row["full_name"], email, row["password_hash"]),
            )
            conn.execute("DELETE FROM account_challenges WHERE challenge_id = %s", (row["challenge_id"],))
        return True, "Account created successfully. Please log in."
    except Exception:
        return False, "Unable to verify the account. Please try again."



def begin_password_reset(email: str) -> tuple[bool, str]:
    """Send a password reset code with a daily request limit."""
    email = _normalise_email(email)

    if not validate_email(email):
        return False, "Please enter a valid email address."

    # Hash email before storing it in the request tracking table.
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()

    generic_message = (
        "If an active account exists, a reset code was sent "
        "to its email address."
    )

    try:
        with db.connect() as conn:

            # Prevent simultaneous requests bypassing the daily limit.
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (email_hash,)
            )

            # Count requests made within the last 24 hours.
            result = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM password_reset_requests
                WHERE email_hash = %s
                  AND requested_at >= NOW() - INTERVAL '24 hours'
                """,
                (email_hash,)
            ).fetchone()

            # Maximum 3 requests within 24 hours.
            if result["total"] >= 3:
                return True, generic_message

            # Record this request, including requests for unknown emails.
            conn.execute(
                """
                INSERT INTO password_reset_requests (email_hash)
                VALUES (%s)
                """,
                (email_hash,)
            )

            # Only send a reset code if an active account exists.
            user = conn.execute(
                """
                SELECT user_id
                FROM users
                WHERE lower(email) = %s
                  AND is_active = true
                """,
                (email,)
            ).fetchone()

            if user:
                code, salt_hex, code_hash = _new_code()
                challenge_id = secrets.token_urlsafe(24)

                conn.execute(
                    """
                    DELETE FROM account_challenges
                    WHERE lower(email) = %s
                      AND purpose = 'password_reset'
                    """,
                    (email,)
                )

                conn.execute(
                    """
                    INSERT INTO account_challenges
                    (challenge_id, email, purpose, code_salt,
                     code_hash, expires_at, attempts)
                    VALUES (
                        %s, %s, 'password_reset', %s,
                        %s, NOW() + INTERVAL '10 minutes', 0
                    )
                    """,
                    (challenge_id, email, salt_hex, code_hash)
                )

                gmail_tool.send_email(
                    email,
                    "Reset your Riverside Gadgets password",
                    f"Your password reset code is {code}. "
                    "It expires in 10 minutes."
                )

        return True, generic_message

    except Exception as error:
        if isinstance(error, getattr(gmail_tool, "MailError", ())):
            return False, str(error)

        print(f"PASSWORD RESET ERROR: {error}")
        return False, "Unable to start password reset. Please try again."



def complete_password_reset(email: str, code: str, new_password: str) -> tuple[bool, str]:
    email = _normalise_email(email)
    if not validate_email(email):
        return False, "Please enter a valid email address."
    if not validate_password(new_password):
        return False, f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if not re.fullmatch(r"\d{6}", code or ""):
        return False, "Enter the 6-digit reset code."
    try:
        with db.connect() as conn:
            row = conn.execute(
                """SELECT challenge_id, code_salt, code_hash, attempts FROM account_challenges
                   WHERE lower(email) = %s AND purpose = 'password_reset' AND expires_at > now()
                   ORDER BY created_at DESC LIMIT 1 FOR UPDATE""", (email,),
            ).fetchone()
            if not row or row["attempts"] >= CODE_ATTEMPTS:
                return False, "The reset code is invalid or expired."
            if not hmac.compare_digest(_code_hash(code, row["code_salt"]), row["code_hash"]):
                conn.execute("UPDATE account_challenges SET attempts = attempts + 1 WHERE challenge_id = %s",
                             (row["challenge_id"],))
                return False, "The reset code is invalid or expired."
            conn.execute("UPDATE users SET password_hash = %s WHERE lower(email) = %s AND is_active = true",
                         (hash_password(new_password), email))
            conn.execute("DELETE FROM account_challenges WHERE challenge_id = %s", (row["challenge_id"],))
        return True, "Password reset successfully. Please log in."
    except Exception:
        return False, "Unable to reset the password. Please try again."



def login_user(email: str, password: str):
    """Authenticate customers and employees with login rate limiting."""
    email = _normalise_email(email)

    if not validate_email(email) or not password:
        return False, None

    # Hash the email before storing it in login_attempts.
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()

    try:
        with db.connect() as conn:

            # Prevent simultaneous login requests bypassing the limit.
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (email_hash,)
            )

            # Remove attempts older than one minute for this email.
            conn.execute(
                """
                DELETE FROM login_attempts
                WHERE email_hash = %s
                  AND attempted_at < NOW() - INTERVAL '1 minute'
                """,
                (email_hash,)
            )

            # Count failed attempts within the last minute.
            result = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM login_attempts
                WHERE email_hash = %s
                  AND attempted_at >= NOW() - INTERVAL '1 minute'
                """,
                (email_hash,)
            ).fetchone()

            # Block login if five failed attempts have occurred.
            if result["total"] >= 5:
                return False, None

            # Retrieve the account.
            user = conn.execute(
                """
                SELECT user_id, full_name, email,
                       password_hash, is_active, role
                FROM users
                WHERE lower(email) = %s
                """,
                (email,)
            ).fetchone()

            # Check whether the account and password are valid.
            if (
                user is None
                or not user["is_active"]
                or not verify_password(password, user["password_hash"])
            ):
                # Record this failed attempt.
                conn.execute(
                    """
                    INSERT INTO login_attempts (email_hash)
                    VALUES (%s)
                    """,
                    (email_hash,)
                )
                return False, None

            # Successful login: clear previous failed attempts.
            conn.execute(
                """
                DELETE FROM login_attempts
                WHERE email_hash = %s
                """,
                (email_hash,)
            )

            return True, {
                "user_id": user["user_id"],
                "full_name": user["full_name"],
                "email": user["email"],
                "role": user["role"]
            }

    except Exception as e:
        print(f"LOGIN ERROR: {e}")
        return False, None



def delete_account(email: str, password: str) -> tuple[bool, str]:
    """Permanently delete the account only after its owner re-enters the password."""
    email = _normalise_email(email)
    if not validate_email(email) or not password:
        return False, "Enter your email and password to confirm deletion."
    try:
        with db.connect() as conn:
            user = conn.execute("SELECT user_id, password_hash FROM users WHERE lower(email) = %s AND is_active = true",
                                (email,)).fetchone()
            if not user or not verify_password(password, user["password_hash"]):
                return False, "Password confirmation failed. The account was not deleted."
            conn.execute("DELETE FROM account_challenges WHERE lower(email) = %s", (email,))
            conn.execute("DELETE FROM users WHERE user_id = %s", (user["user_id"],))
        return True, "Account deleted."
    except Exception:
        return False, "Unable to delete the account. Please try again."


def promote_staff(email: str) -> tuple[bool, str]:
    """Promote an existing account to the employee role; callable by the setup command."""
    email = _normalise_email(email)
    if not validate_email(email):
        return False, "Please enter a valid email address."
    try:
        with db.connect() as conn:
            result = conn.execute("UPDATE users SET role = 'emp' WHERE lower(email) = %s RETURNING user_id",
                                  (email,)).fetchone()
        return (True, "Employee role assigned.") if result else (False, "No account exists for that email.")
    except Exception:
        return False, "Unable to update the account role."
