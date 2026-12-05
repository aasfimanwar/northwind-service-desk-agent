"""Redact PII and secrets from ticket text, replies and audit data (ADR-0026).

These are regular-expression heuristics, not a classifier. They catch common formats of
UK National Insurance numbers, card numbers (Luhn-checked), IBANs, UK phone numbers,
credentials with a digit or symbol, API-token formats and dates of birth. They do not detect
names or postal addresses. Email addresses and UPNs are deliberately kept, because the tools
need them as arguments.
"""

import re
from collections import Counter
from typing import Any

_NI = re.compile(
    r"\b(?!BG|GB|NK|KN|TN|NT|ZZ)[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z]"
    r"\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b",
    re.IGNORECASE,
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_PHONE = re.compile(r"(?<![\w+.-])(?:\+44|0) ?\d(?: ?\d){8,9}(?![\w-])")
_CREDENTIAL = re.compile(
    r"\b(?P<label>password|passwd|pwd|passcode|otp|mfa code|verification code"
    r"|one[- ]time (?:code|passcode))\b(?P<sep>\s*(?:is|=|:)\s*)(?P<value>\S*[\d!@#$%^&*]\S*)",
    re.IGNORECASE,
)
_TOKEN = re.compile(
    r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/-]{20,}=*"
)
_DOB = re.compile(
    r"\b(?:dob|date of birth|born(?: on)?)\b\s*(?:is|=|:)?\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}",
    re.IGNORECASE,
)


def _placeholder(kind: str) -> str:
    return f"[REDACTED:{kind}]"


def _luhn(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def redact(text: str) -> tuple[str, Counter[str]]:
    """Return the redacted text and how many items of each kind were replaced."""
    counts: Counter[str] = Counter()

    def credential(match: re.Match[str]) -> str:
        counts["credential"] += 1
        return f"{match['label']}{match['sep']}{_placeholder('credential')}"

    def card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            counts["card_number"] += 1
            return _placeholder("card_number")
        return match.group()

    result = text
    result, n = _TOKEN.subn(_placeholder("token"), result)
    counts["token"] += n
    result = _CREDENTIAL.sub(credential, result)
    result, n = _DOB.subn(_placeholder("date_of_birth"), result)
    counts["date_of_birth"] += n
    result, n = _IBAN.subn(_placeholder("iban"), result)
    counts["iban"] += n
    result, n = _NI.subn(_placeholder("ni_number"), result)
    counts["ni_number"] += n
    result = _CARD.sub(card, result)
    result, n = _PHONE.subn(_placeholder("phone_number"), result)
    counts["phone_number"] += n
    return result, +counts


def redact_text(text: str) -> str:
    return redact(text)[0]


def redact_json(value: Any) -> Any:
    """Redact every string inside a JSON-like structure. Keys are left unchanged."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {key: redact_json(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact_json(item) for item in value]
    return value
