from response_routing import response_decision


def test_unimportant_other_question_can_be_answered_in_chat():
    result = response_decision("chat", False, "What are your opening hours?", "other", False, "")

    assert result == {"response_mode": "chat", "acknowledgement_only": False}


def test_complaints_and_policy_categories_cannot_be_routed_to_chat():
    for category in ("shipping", "refund", "product_issue", "legal"):
        result = response_decision("chat", False, "Please help with this order", category, False, "")
        assert result["response_mode"] == "email"


def test_delivered_but_not_received_gets_acknowledgement_email_only():
    result = response_decision(
        "chat", False, "My parcel says delivered but I did not receive it", "shipping", False, "delivered"
    )

    assert result == {"response_mode": "email", "acknowledgement_only": True}


def test_refund_or_legal_request_never_uses_acknowledgement_shortcut():
    refund = response_decision("email", True, "I want a refund; it says delivered", "refund", True, "delivered")
    legal = response_decision("email", True, "I will call my lawyer", "legal", False, "delivered")

    assert refund["acknowledgement_only"] is False
    assert legal["acknowledgement_only"] is False
