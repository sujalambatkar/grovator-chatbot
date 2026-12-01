"""Rule-based PII detection and redaction (0 LLM tokens), used by the input and output guardrails."""
import re

_HARD: dict[str, re.Pattern] = {
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "aadhaar": re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
    "phone": re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)|\+\d{1,3}[\s-]?\d[\d\s-]{7,}\d"),
    "jwt": re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"),
    "api_key": re.compile(r"\b(?:gsk|sk|pk|ghp|xox[a-z])[-_][A-Za-z0-9_-]{16,}"),
    # "pin" is also a hardware word ("the SDA pin is GPIO21"): as a credential it is only a PIN/OTP when a code (3-8 digits) follows.
    "credential": re.compile(r"\b(?:(?:password|passcode|passwd|secret|token)\b\s*(?:is|was|=|:)\s*\S+|(?:pin|otp)\b\s*(?:is|was|=|:)\s*\d{3,8}\b)", re.I),
}


def detect_pii(text: str) -> list[str]:
    return [name for name, rx in _HARD.items() if rx.search(text)]


def redact(text: str) -> str:
    for name, rx in _HARD.items():
        text = rx.sub(f"[{name.upper()}]", text)
    return text
