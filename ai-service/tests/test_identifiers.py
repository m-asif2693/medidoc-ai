from __future__ import annotations

import pytest

from app.identifiers import find_patient_identifier, pseudonymize
from app.ingestion import safe_filename
from app.ocr import sniff_media_type


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Name: Jordan Sample\nMRN: SYN-100234\nDOB: 1984-03-12", "SYN-100234"),
        ("Medical Record Number # syn-777", "SYN-777"),
        ("Patient ID: 00451234", "00451234"),
        ("No identifiers here", None),
        # real OCR split the MRN; the pseudonym must still match the unsplit form
        ("Sex:   M      MRN:     SY N-200871", "SYN-200871"),
        # ...but a following word without digits is not absorbed
        ("MRN: SYN-100234 Phone: (555) 010-2233", "SYN-100234"),
    ],
)
def test_find_patient_identifier(text, expected):
    assert find_patient_identifier(text) == expected


def test_pseudonym_is_stable_keyed_and_opaque():
    secret = "unit-test-secret-0123456789"
    a = pseudonymize("SYN-100234", secret)
    assert a == pseudonymize(" syn-100234 ", secret)  # normalised
    assert a != pseudonymize("SYN-100235", secret)
    assert a != pseudonymize("SYN-100234", "a-different-secret-key")  # keyed
    assert a.startswith("pt_") and "100234" not in a


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (b"%PDF-1.7 ...", "application/pdf"),
        (b"\x89PNG\r\n\x1a\n....", "image/png"),
        (b"\xff\xd8\xff\xe0....", "image/jpeg"),
        (b"MZ\x90\x00 windows exe", None),
        (b"", None),
    ],
)
def test_media_type_from_magic_bytes(data, media_type):
    assert sniff_media_type(data) == media_type


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("C:\\Users\\x\\Desktop\\report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        (None, "upload"),
        ("", "upload"),
    ],
)
def test_safe_filename(name, expected):
    assert safe_filename(name) == expected
