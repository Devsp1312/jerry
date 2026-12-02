from __future__ import annotations

import pytest

from jerry.privacy import apply_gate, luhn_valid

VISA = "4111 1111 1111 1111"
AMEX = "378282246310005"


def test_luhn():
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")


@pytest.mark.parametrize("pan", [VISA, "4111-1111-1111-1111", "4111111111111111", AMEX])
def test_card_numbers_are_masked_keeping_last4(pan):
    result = apply_gate(f"Paid with card {pan} total $12.00")
    assert not result.rejected
    assert pan not in result.text
    assert "".join(ch for ch in pan if ch.isdigit()) not in result.text.replace(" ", "")
    assert f"[CARD ending {pan[-4:]}]" in result.text
    assert result.card_last4 == pan[-4:]
    assert "card_number" in result.masked


def test_network_detection():
    assert apply_gate(f"card {VISA}").card_network == "visa"
    assert apply_gate(f"card {AMEX}").card_network == "amex"
    assert apply_gate("card 5555 5555 5555 4444").card_network == "mastercard"


def test_card_number_next_to_a_date_is_still_masked():
    result = apply_gate("Date 2026-12-01 4111111111111111")
    assert "4111111111111111" not in result.text
    assert "2026-12-01" in result.text


def test_luhn_invalid_long_number_is_kept():
    result = apply_gate("Tracking 4111111111111112 shipped")
    assert result.text == "Tracking 4111111111111112 shipped"
    assert result.masked == []


def test_luhn_valid_order_number_with_order_context_is_kept():
    result = apply_gate("Order # 4111111111111111 confirmed")
    assert "4111111111111111" in result.text
    assert result.masked == []


def test_card_context_beats_identifier_context():
    result = apply_gate("Order paid with card 4111111111111111")
    assert "4111111111111111" not in result.text


def test_ending_in_hint_gives_last4_without_masking():
    result = apply_gate("Visa ending in 4242, total $5")
    assert result.card_last4 == "4242"
    assert result.masked == []
    assert "4242" in result.text


def test_cvv_is_masked():
    result = apply_gate("Card 4111 1111 1111 1111 CVV: 123 exp 12/28")
    assert "123" not in result.text
    assert "[CVV removed]" in result.text
    assert "cvv" in result.masked


@pytest.mark.parametrize(
    "text,reason",
    [
        ("SSN 123-45-6789", "ssn"),
        ("My social security number is on file", "government_id"),
        ("Bank statement for November. Beginning balance $5", "bank_or_brokerage_statement"),
        ("Beginning balance 10 ... Ending balance 20", "bank_or_brokerage_statement"),
        ("Account number: 123456789012", "account_number"),
        ("Routing number 021000021", "routing_number"),
        ("password: hunter2", "credentials"),
        ("Your verification code is 123456", "two_factor_code"),
        ("Driver's license D1234567", "government_id"),
        ("Patient name: A B. Diagnosis: flu", "medical_record"),
    ],
)
def test_excluded_documents_are_rejected_with_no_text_retained(text, reason):
    result = apply_gate(text)
    assert result.rejected
    assert reason in result.reasons
    assert result.text == ""


def test_normal_receipt_passes_untouched():
    text = "Wawa 11/30/2026 Unleaded 10.2 gal $31.45 Order #8841234 Visa ending 1234"
    result = apply_gate(text)
    assert not result.rejected
    assert result.text == text
    assert result.card_last4 == "1234"


def test_brand_names_containing_excluded_words_do_not_trigger():
    assert not apply_gate("Ibanez guitar strings $9.99").rejected
