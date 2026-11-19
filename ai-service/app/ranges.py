"""Parsing of printed lab reference ranges ("12.0-16.0", "<200", ">=40")."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = r"[-+]?\d+(?:\.\d+)?"
# hyphen, en dash, em dash, or the word "to"
_SEP = r"(?:-|\u2013|\u2014|\bto\b)"

_BETWEEN = re.compile(rf"({_NUM})\s*{_SEP}\s*({_NUM})", re.IGNORECASE)
_UPPER_ONLY = re.compile(rf"(?:<=?|\u2264|less than|up to)\s*({_NUM})", re.IGNORECASE)
_LOWER_ONLY = re.compile(rf"(?:>=?|\u2265|greater than)\s*({_NUM})", re.IGNORECASE)
# "150,000" -> "150000" (thousands separators only, not decimal commas)
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
# "4,0" -> "4.0": a comma followed by 1-2 digits is a decimal mark (European notation,
# or OCR misreading the point, as seen on real scans: "4,0-11.0").
_DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d{1,2}\b)")


@dataclass(frozen=True)
class ReferenceRange:
    low: float | None
    high: float | None

    def classify(self, value: float) -> str:
        """Return 'L', 'H' or 'normal' for a numeric value against this range."""
        if self.low is not None and value < self.low:
            return "L"
        if self.high is not None and value > self.high:
            return "H"
        return "normal"


def parse_reference_range(text: str | None) -> ReferenceRange | None:
    """Best-effort parse. Returns None when the range is not numeric (e.g. "Negative")."""
    if not text:
        return None
    s = _DECIMAL_COMMA.sub(".", _THOUSANDS.sub("", text))
    if m := _BETWEEN.search(s):
        low, high = float(m.group(1)), float(m.group(2))
        if low <= high:
            return ReferenceRange(low=low, high=high)
    if m := _UPPER_ONLY.search(s):
        return ReferenceRange(low=None, high=float(m.group(1)))
    if m := _LOWER_ONLY.search(s):
        return ReferenceRange(low=float(m.group(1)), high=None)
    return None
