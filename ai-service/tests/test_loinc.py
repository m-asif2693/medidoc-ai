from __future__ import annotations

import pytest

from app.loinc import LOINC_CODES, lookup_loinc
from app.models import ExtractedLabReport, ExtractedLabResult, LabReport


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("Hemoglobin", "718-7"),
        ("HGB", "718-7"),
        ("Hemoglobin (Hgb)", "718-7"),
        ("WBC", "6690-2"),
        ("White Blood Cell Count", "6690-2"),
        ("WBC (admission)", "6690-2"),
        ("Platelet Count", "777-3"),
        ("PLT", "777-3"),
        ("Glucose", "2345-7"),
        ("Glucose, Fasting", "1558-6"),
        ("Fasting Blood Glucose", "1558-6"),
        ("Hemoglobin A1c", "4548-4"),
        ("HbA1c", "4548-4"),
        ("Hemoglobin A1C (HbA1c)", "4548-4"),
        ("Hemoglobin Alc", "4548-4"),  # real Tesseract output for "A1c"
        ("Creatinine, Serum", "2160-0"),
        ("Sodium", "2951-2"),
        ("Potassium", "2823-3"),
        ("ALT (SGPT)", "1742-6"),
        ("AST", "1920-8"),
        ("Cholesterol, Total", "2093-3"),
        ("Total Cholesterol", "2093-3"),
        ("LDL Cholesterol (calc)", "13457-7"),
        ("HDL-C", "2085-9"),
        ("Triglycerides", "2571-8"),
        ("TSH", "3016-3"),
        ("Thyroid Stimulating Hormone", "3016-3"),
    ],
)
def test_common_tests_map_to_loinc(name, code):
    match = lookup_loinc(name)
    assert match is not None, name
    assert match.code == code


@pytest.mark.parametrize(
    "name",
    [
        "MCV",
        "RBC",
        "eGFR",
        "Free T4",
        "Glucose, Urine",  # different specimen -> different LOINC; must not map to serum
        "Non-HDL Cholesterol",
        "Mean Corpuscular Hemoglobin",  # contains "hemoglobin" but is a different test
        "",
    ],
)
def test_unknown_tests_are_not_guessed(name):
    assert lookup_loinc(name) is None


def test_hba1c_not_confused_with_hemoglobin():
    assert lookup_loinc("Hemoglobin A1c").code == "4548-4"
    assert lookup_loinc("Hemoglobin").code == "718-7"


def test_table_covers_required_tests():
    assert len(LOINC_CODES) >= 15


def test_extraction_is_enriched_with_loinc_and_pseudonym():
    extracted = ExtractedLabReport(
        report_date=None,
        tests=[
            ExtractedLabResult(
                test_name="Hemoglobin",
                value=11.2,
                unit="g/dL",
                reference_range="12.0-16.0",
                flag="L",
            ),
            ExtractedLabResult(
                test_name="MCV", value=84.2, unit="fL", reference_range="80-100", flag="normal"
            ),
        ],
    )
    report = LabReport.from_extraction(extracted, patient_ref="pt_0123456789abcdef")
    assert [t.loinc_code for t in report.tests] == ["718-7", None]
    assert report.patient_ref == "pt_0123456789abcdef"
