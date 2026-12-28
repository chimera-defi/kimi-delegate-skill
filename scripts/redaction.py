"""Redact likely secrets from provider output before display or persistence."""

from __future__ import annotations

import re

_TOKEN_VALUE = r"[A-Za-z0-9._~+/=-]{20,}"
_QUOTE = r"""["']?"""

_PATTERNS = [
    (rf"(?i)(bearer(?:\s*[:=]\s*|\s+(?![\s:=])){_QUOTE}){_TOKEN_VALUE}", r"\1<REDACTED>"),
    (
        rf"""(?i)(token["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(api[_\- ]?key(?:\s+provided)?\s*["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(session["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        r"""(?i)(signature["']?\s*[=:]\s*["']?)0x[a-f0-9]{20,}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(password["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(passwd["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(pwd["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
    (
        rf"""(?i)(secret["']?\s*[=:]\s*{_QUOTE}){_TOKEN_VALUE}""",
        r"\1<REDACTED>",
    ),
]


def redact_sensitive(text: str) -> str:
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = re.sub(pattern, replacement, text)
    return text
