"""Conservative routing guards for chat replies and acknowledgement-only mail."""

FORMAL_CATEGORIES = {"refund", "product_issue", "legal"}
FORMAL_MARKERS = (
    "refund", "return", "chargeback", "lawyer", "legal", "complaint", "broken", "damaged",
    "not received", "did not receive", "haven't received", "have not received", "never arrived",
    "didn't get", "not delivered", "wrong item", "cancel my order",
)
NONRECEIPT_MARKERS = (
    "not received", "did not receive", "haven't received", "have not received", "never arrived",
    "didn't get", "not delivered",
)


def response_decision(model_mode: str, acknowledgement_only: bool, ticket: str,
                      category: str, refund_requested: bool, order_status: str) -> dict[str, object]:
    """Apply fixed policy guards after the model recommends a response channel."""
    text = (ticket or "").lower()
    status = (order_status or "").lower()
    formal = (category in FORMAL_CATEGORIES or refund_requested
              or any(marker in text for marker in FORMAL_MARKERS))
    mode = "chat" if model_mode == "chat" and not formal else "email"
    delivered_nonreceipt = status == "delivered" and any(marker in text for marker in NONRECEIPT_MARKERS)
    protected = (refund_requested or category in {"refund", "legal"}
                 or any(marker in text for marker in ("refund", "chargeback", "lawyer", "legal")))
    ack_only = bool(acknowledgement_only or delivered_nonreceipt) and mode == "email" and not protected
    if delivered_nonreceipt and not protected:
        mode = "email"
        ack_only = True
    return {"response_mode": mode, "acknowledgement_only": ack_only}
