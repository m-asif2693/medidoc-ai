from __future__ import annotations

import io
import json
import logging

import pytest

from app.logging_config import JsonFormatter
from app.phi import PhiRedactingFilter, redact, redact_with_stats

# Mimics OCR output of the demographics block in sample-data/ (all synthetic).
DEMOGRAPHICS = """\
Patient Name: Jordan A. Sample DOB: 1984-03-12
Sex: F MRN: SYN-100234
Phone: (555) 010-2233 Email: jordan.sample@example.com
Ordering Provider: Dr. Casey Placeholder Specimen: Venous blood
Collected: 2025-09-15 07:45 Reported: 2025-09-16 10:12
Accession #: ACC-25-091501
SSN: 123-45-6789"""


def test_identifiers_redacted_labels_kept():
    out, counts = redact_with_stats(DEMOGRAPHICS)
    for secret in (
        "Jordan",
        "1984-03-12",
        "SYN-100234",
        "010-2233",
        "jordan.sample@example.com",
        "ACC-25-091501",
        "123-45-6789",
    ):
        assert secret not in out, secret
    assert "Patient Name: [NAME] DOB: [DOB]" in out  # name capture stops at the next label
    assert "MRN: [MRN]" in out
    assert "Phone: [PHONE] Email: [EMAIL]" in out
    assert "Accession #: [ID]" in out
    assert "SSN: [SSN]" in out
    # service dates and provider names are clinical context, not patient identifiers
    assert "Collected: 2025-09-15 07:45" in out
    assert "Dr. Casey Placeholder" in out
    assert counts == {"NAME": 1, "DOB": 1, "MRN": 1, "PHONE": 1, "EMAIL": 1, "ID": 1, "SSN": 1}


@pytest.mark.parametrize(
    "line",
    [
        "Hemoglobin 11.2 L g/dL 12.0-16.0",
        "Platelets 245 x10^3/uL 150-400",
        "Sodium 138 mmol/L 136-145",
        "eGFR 47 L mL/min/1.73m2 >=60",
        "Creatinine 1.42 H mg/dL 0.57-1.11",
        "WBC (2025-08-02) 15.6 H x10^3/uL 4.0-11.0",
        "Test Name: Hemoglobin",
        "Drug Name: Metformin 1000 mg",
        "The patient presented with fever and productive cough.",
    ],
)
def test_clinical_content_is_untouched(line):
    assert redact(line) == line


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Patient: JORDAN SAMPLE", "Patient: [NAME]"),
        ("Name: Riley B. Example", "Name: [NAME]"),
        ("Emergency Contact: Pat Sample (spouse)", "Emergency Contact: [NAME] (spouse)"),
        ("Date of Birth: 03/12/1984", "Date of Birth: [DOB]"),
        ("DOB 12 March 1984", "DOB [DOB]"),
        ("MRN SYN-100234", "MRN [MRN]"),
        ("Patient ID: 00451234", "Patient ID: [MRN]"),
        ("call 555-010-2233 or +1 555 010 2233", "call [PHONE] or [PHONE]"),
        ("contact riley.example@example.org", "contact [EMAIL]"),
        ("ssn 123-45-6789", "ssn [SSN]"),
    ],
)
def test_pattern_variants(text, expected):
    assert redact(text) == expected


# Verbatim Tesseract output of sample-data/sample-01-cbc-cmp.pdf, page 1 (run inside the
# Docker image). OCR split the name ("J ordan") and put a space after "@": both used to
# slip past capitalised-word / strict e-mail patterns.
REAL_OCR = "\n".join(
    [
        "Patient Name:           J ordan A. Sample                   DOB:                 "
        "1984-03-12",
        "Sex:                    F                                 MRN:               SYN-100234",
        "Phone:                   (555) 010-2233                     Email:               "
        "jordan.sample@ example.com",
        "Ordering Provider:     Dr. Casey Placeholder           Specimen:         Venous blood",
    ]
)


def test_real_ocr_output_is_fully_redacted():
    out, counts = redact_with_stats(REAL_OCR)
    for fragment in (
        "ordan",
        "Sample",
        "1984",
        "SYN-100234",
        "010-2233",
        "jordan.sample",
        "example.com",
    ):
        assert fragment not in out, fragment
    assert counts == {"NAME": 1, "DOB": 1, "MRN": 1, "PHONE": 1, "EMAIL": 1}
    assert "Dr. Casey Placeholder" in out  # provider names are not patient identifiers
    assert "Venous blood" in out


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # label backstops for values OCR garbled past the generic patterns
        ("Email: jordan©example.com", "Email: [EMAIL]"),
        ("Phone: (555) 01 0-2233", "Phone: [PHONE]"),
        ("Sex: M MRN: SY N-200871", "Sex: M MRN: [MRN]"),  # OCR split the MRN
        ("Patient:   j0rdan sample   MRN: [MRN]", "Patient:   [NAME]   MRN: [MRN]"),
    ],
)
def test_ocr_garbled_identifiers(text, expected):
    assert redact(text) == expected


def test_redaction_is_idempotent():
    once = redact(DEMOGRAPHICS)
    assert redact(once) == once


def test_log_filter_scrubs_message_extras_and_exceptions():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(PhiRedactingFilter())
    logger = logging.getLogger("tests.phi")
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.INFO)
    try:
        try:
            raise ValueError("bad row for Patient Name: Jordan Sample, MRN: SYN-100234")
        except ValueError:
            logger.exception(
                "upload failed for %s",
                "jordan.sample@example.com",
                extra={"note": "call (555) 010-2233", "ids": ["MRN: SYN-100235"]},
            )
    finally:
        logger.removeHandler(handler)

    output = stream.getvalue()
    for secret in ("Jordan", "SYN-10023", "jordan.sample@example.com", "010-2233"):
        assert secret not in output, secret
    payload = json.loads(output)
    assert payload["msg"] == "upload failed for [EMAIL]"
    assert payload["note"] == "call [PHONE]"
    assert payload["ids"] == ["MRN: [MRN]"]
    assert payload["exc_type"] == "ValueError"
    assert "Patient Name: [NAME], MRN: [MRN]" in payload["exc"]
