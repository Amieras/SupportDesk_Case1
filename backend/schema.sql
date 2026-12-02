-- Shared customer/employee accounts and one-time verification codes.
CREATE TABLE IF NOT EXISTS users (
    user_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name       text NOT NULL,
    email           text NOT NULL,
    password_hash   text NOT NULL,
    role            text NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'emp')),
    is_active       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'customer';
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true;
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower ON users (lower(email));

CREATE TABLE IF NOT EXISTS account_challenges (
    challenge_id    text PRIMARY KEY,
    email           text NOT NULL,
    full_name       text,
    password_hash   text,
    purpose         text NOT NULL CHECK (purpose IN ('signup', 'password_reset')),
    code_salt       text NOT NULL,
    code_hash       text NOT NULL,
    attempts        int NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS account_challenges_lookup
    ON account_challenges (lower(email), purpose, created_at DESC);

-- Support workflow records drive the employee dashboard and approval queue.
CREATE TABLE IF NOT EXISTS support_cases (
    case_id         text PRIMARY KEY,
    thread_id       text NOT NULL UNIQUE,
    ticket          text NOT NULL,
    customer_email  text NOT NULL,
    created_by      text NOT NULL,
    status          text NOT NULL DEFAULT 'processing'
                    CHECK (status IN ('processing', 'pending_approval', 'completed', 'escalated', 'failed')),
    category        text,
    response_mode   text,
    decision        text,
    draft           text,
    final_reply     text,
    risk_reasons    jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    completed_at    timestamptz
);
CREATE INDEX IF NOT EXISTS support_cases_status_created ON support_cases (status, created_at DESC);
CREATE INDEX IF NOT EXISTS support_cases_completed_at ON support_cases (completed_at DESC);

-- One-time codes for the privacy-notice order-check workflow.
CREATE TABLE IF NOT EXISTS challenges (
    id              text PRIMARY KEY,
    email_hash      text NOT NULL,
    order_id        text,
    code_hash       text NOT NULL,
    tries           int NOT NULL DEFAULT 0,
    used            boolean NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS challenges_by_email ON challenges (email_hash, created_at);

-- The exact wording a person saw, saved once per version.
CREATE TABLE IF NOT EXISTS notices (
    version         text PRIMARY KEY,
    body            text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- Proof that the notice was shown at the first chat and a choice was made.
CREATE TABLE IF NOT EXISTS acknowledgements (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_ref     text NOT NULL,
    email_hash      text,
    order_id        text,
    notice_version  text NOT NULL REFERENCES notices(version),
    language        text NOT NULL CHECK (language IN ('en', 'ms')),
    recorded_at     timestamptz NOT NULL DEFAULT now()
);

-- Consent records (Regulations 2013, reg 3).
CREATE TABLE IF NOT EXISTS consents (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_ref     text NOT NULL,
    email_hash      text,
    order_id        text,
    purpose         text NOT NULL CHECK (purpose = 'ai_chat'),
    notice_version  text NOT NULL REFERENCES notices(version),
    language        text NOT NULL CHECK (language IN ('en', 'ms')),
    given_at        timestamptz NOT NULL DEFAULT now(),
    withdrawn_at    timestamptz
);
CREATE INDEX IF NOT EXISTS consents_by_session ON consents (session_ref, id);
CREATE INDEX IF NOT EXISTS consents_by_email ON consents (email_hash);

-- Who did what and when: security checks and data breach investigation.
CREATE TABLE IF NOT EXISTS access_log (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email_hash      text NOT NULL,
    order_id        text,
    event           text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS log_by_email ON access_log (email_hash, created_at);

CREATE TABLE IF NOT EXISTS login_attempts (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email_hash      text NOT NULL,
    attempted_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS login_attempts_email_time
    ON login_attempts (email_hash, attempted_at);

    -- Track password reset requests for daily rate limiting.
CREATE TABLE IF NOT EXISTS password_reset_requests (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email_hash      text NOT NULL,
    requested_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS password_reset_requests_email_time
    ON password_reset_requests (email_hash, requested_at);
-- Efficient customer and employee case history lookups.
CREATE INDEX IF NOT EXISTS support_cases_customer_created ON support_cases (lower(customer_email), created_at DESC);
