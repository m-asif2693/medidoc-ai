"""PHI redaction (regex-based, conservative).

Used in two places:
1. Logging: a filter on the log handler scrubs every record (message, `extra` fields,
   exception text), as defence in depth on top of "never log document text".
2. LLM minimisation: document text is redacted *before* it is embedded or sent to the
   chat/extraction model, and so are user questions. Lab values, units, ranges and
   service dates are kept (they are the clinical content). Direct identifiers are not
   needed to answer clinical questions, so they never leave our infrastructure.

Covered: names after labels ("Patient Name: ..."), dates of birth, phone numbers,
e-mail addresses, MRN / patient / account / accession numbers, and SSN-like numbers.

Limits (documented in README): regexes miss unlabelled names in free text ("Mr. Smith
was seen..."). Production would add an NER-based de-identifier (e.g. AWS Comprehend
Medical DetectPHI, Microsoft Presidio) and treat these patterns as a backstop.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable

from .identifiers import ID_VALUE

# ---------------------------------------------------------------------------
# Patterns. Order matters: specific, labelled patterns run before generic ones.
# ---------------------------------------------------------------------------

# Real OCR output inserts spaces around "@" ("jordan.sample@ example.com"), so allow one.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+[ \t]?@[ \t]?[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Label backstop for addresses OCR garbled beyond recognition ("jordan©example.com").
_EMAIL_LABELLED = re.compile(r"(?i:\bE-?mail(?:\s+address)?\s*:[ \t]*)([^\s\[][^\s]*)")

_SSN_LABELLED = re.compile(
    r"(?i:\b(?:SSN|Social\s+Security(?:\s+(?:No\.?|Number|#))?)\s*[:#]?\s*)"
    r"(\d{3}-?\d{2}-?\d{4})\b"
)
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")

_DATE = (
    r"(?:\d{4}-\d{1,2}-\d{1,2}"  # 1984-03-12
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"  # 03/12/1984, 3-12-84
    r"|[A-Z][a-z]{2,8}\.?\s+\d{1,2},?\s+\d{4}"  # March 12, 1984
    r"|\d{1,2}\s+[A-Z][a-z]{2,8}\.?\s+\d{4})"  # 12 March 1984
)
_DOB = re.compile(rf"(?i:\b(?:DOB|D\.O\.B\.?|Date\s+of\s+Birth|Birth\s*Date)\s*[:#]?\s*)({_DATE})")

_MRN = re.compile(
    r"(?i:\b(?:MRN|Medical\s+Record\s+(?:Number|No\.?|#)|Patient\s+(?:ID|Identifier|No\.?|Number))"
    rf"\s*[:#]?\s*)({ID_VALUE})\b",
    re.IGNORECASE,
)
_OTHER_ID = re.compile(
    r"(?i:\b(?:Account|Acct|Accession|Member|Policy|Insurance\s+ID)\s*(?:No\.?|Number|#|ID)?"
    r"\s*[:#]\s*)([A-Z0-9][A-Z0-9-]{3,19})\b",
    re.IGNORECASE,
)

_PHONE = re.compile(
    r"(?<![\w-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?![\w-])"
)
# Label backstop for numbers OCR split oddly ("(555) 01 0-2233").
_PHONE_LABELLED = re.compile(
    r"(?i:\b(?:Phone|Tel(?:ephone)?|Mobile|Cell|Fax)\s*(?:No\.?|#)?\s*:[ \t]*)"
    r"([+(\d][\d ()+.\-]{5,}\d)"
)

# Name after a label. Real OCR splits and mangles names ("J ordan A. Sample", "j0rdan"),
# so the value is not required to be capitalised words: it is any run of name-ish
# characters (digits included: OCR swaps o/0, l/1), ending at a column gap (2+ spaces,
# from preserve_interword_spaces), the next "Label:", any other character, or the end
# of the line.
_NAME = re.compile(
    r"(?i:\b(?:Patient(?:\s+Name)?|Pt\.?\s+Name|"
    # bare "Name:" -- but not "Test Name:", "Drug Name:" etc. (fixed-width lookbehinds)
    r"(?<!test )(?<!drug )(?<!file )(?<!product )(?<!facility )(?<!specimen )"
    r"(?<!medication )Name|"
    r"Emergency\s+Contact|Next\s+of\s+Kin|Guarantor|Spouse|Mother|Father|Guardian)"
    r"\s*:[ \t]*)"
    r"([A-Za-z0-9][A-Za-z0-9.'\- \t]*?)"
    r"(?=[ \t]{2,}|[ \t]+[A-Za-z]+[ \t]*:|[ \t]*[^A-Za-z0-9.'\- \t]|[ \t]*$)",
    re.MULTILINE,
)


def _keep_label(placeholder: str) -> Callable[[re.Match[str]], str]:
    """Replace only the captured value (group 1), keeping the label for context."""

    def repl(m: re.Match[str]) -> str:
        start, end = m.span(1)
        return m.group(0)[: start - m.start()] + placeholder + m.group(0)[end - m.start() :]

    return repl


_RULES: tuple[tuple[str, re.Pattern[str], Callable[[re.Match[str]], str] | str], ...] = (
    ("EMAIL", _EMAIL, "[EMAIL]"),
    ("EMAIL", _EMAIL_LABELLED, _keep_label("[EMAIL]")),
    ("SSN", _SSN_LABELLED, _keep_label("[SSN]")),
    ("SSN", _SSN, "[SSN]"),
    ("DOB", _DOB, _keep_label("[DOB]")),
    ("MRN", _MRN, _keep_label("[MRN]")),
    ("ID", _OTHER_ID, _keep_label("[ID]")),
    ("PHONE", _PHONE, "[PHONE]"),
    ("PHONE", _PHONE_LABELLED, _keep_label("[PHONE]")),
    ("NAME", _NAME, _keep_label("[NAME]")),
)


def redact_with_stats(text: str) -> tuple[str, Counter[str]]:
    """Return (redacted_text, counts by PHI type). Counts are safe to log."""
    counts: Counter[str] = Counter()
    for kind, pattern, replacement in _RULES:
        text, n = pattern.subn(replacement, text)
        if n:
            counts[kind] += n
    return text, counts


def redact(text: str) -> str:
    return redact_with_stats(text)[0]


# ---------------------------------------------------------------------------
# Logging integration
# ---------------------------------------------------------------------------

_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class PhiRedactingFilter(logging.Filter):
    """Scrubs PHI from every record passing through the handler it is attached to."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        for key, value in list(vars(record).items()):
            if key in _STANDARD_ATTRS or key.startswith("_"):
                continue
            if isinstance(value, str):
                setattr(record, key, redact(value))
            elif isinstance(value, list | tuple):
                setattr(record, key, [redact(v) if isinstance(v, str) else v for v in value])
        if record.exc_info:
            # Exception messages can carry data (e.g. validation errors echo inputs).
            exc_type = record.exc_info[0]
            record.exc_type = exc_type.__name__ if exc_type else None
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True
