"""Patient identifier handling: find the MRN locally, store only a keyed pseudonym.

Why not let the LLM extract the patient id? (1) Identifiers should be handled by
deterministic code, not a probabilistic model. (2) It lets us redact identifiers from
everything we send to the LLM. (3) HMAC-SHA256 with a secret key gives a stable
pseudonym: the same MRN always maps to the same `patient_ref`, so documents can be
linked per patient, but the MRN cannot be recovered (or brute-forced from the small
MRN space) without the key, unlike a plain unsalted hash.
"""

from __future__ import annotations

import hashlib
import hmac
import re

# An identifier value. Real OCR sometimes splits it with a space ("SY N-200871"), so a
# single space is allowed before a further chunk, but only if that chunk contains a
# digit or hyphen. That keeps a following word ("... SYN-100234 Phone:") out of it.
# Also used by phi.py, so redaction and pseudonymisation agree on what the ID is.
ID_VALUE = r"[A-Z0-9][A-Z0-9-]*(?: (?=[A-Z]*[0-9-])[A-Z0-9-]+)*"

_ID_PATTERNS = (
    re.compile(
        rf"\b(?:MRN|Medical\s+Record\s+(?:Number|No\.?|#))\s*[:#]?\s*({ID_VALUE})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bPatient\s+(?:ID|Identifier|No\.?|Number)\s*[:#]?\s*({ID_VALUE})",
        re.IGNORECASE,
    ),
)


def find_patient_identifier(text: str) -> str | None:
    """Return the first MRN / patient id found in the document text, if any.

    OCR spaces are removed, so "SY N-200871" and "SYN-200871" give the same pseudonym.
    """
    for pattern in _ID_PATTERNS:
        if m := pattern.search(text):
            identifier = m.group(1).replace(" ", "").upper()
            if len(identifier) >= 4:
                return identifier
    return None


def pseudonymize(identifier: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"), identifier.strip().upper().encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"pt_{digest[:16]}"
