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

_ID_PATTERNS = (
    re.compile(
        r"\b(?:MRN|Medical\s+Record\s+(?:Number|No\.?|#))\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,19})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bPatient\s+(?:ID|Identifier|No\.?|Number)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,19})",
        re.IGNORECASE,
    ),
)


def find_patient_identifier(text: str) -> str | None:
    """Return the first MRN / patient id found in the document text, if any."""
    for pattern in _ID_PATTERNS:
        if m := pattern.search(text):
            return m.group(1).upper()
    return None


def pseudonymize(identifier: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"), identifier.strip().upper().encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"pt_{digest[:16]}"
