from __future__ import annotations

import json
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from app.fhir import lab_report_to_bundle, to_ucum
from app.models import LabReport, LabResult
from app.ranges import parse_reference_range

DOC_ID = UUID("6f1c2d3e-4a5b-4c6d-8e7f-001122334455")


def _report(patient_ref: str | None = "pt_0123456789abcdef") -> LabReport:
    return LabReport(
        patient_ref=patient_ref,
        report_date=date(2025, 9, 15),
        tests=[
            LabResult(
                test_name="Hemoglobin",
                value=11.2,
                unit="g/dL",
                reference_range="12.0-16.0",
                flag="L",
                loinc_code="718-7",
            ),
            LabResult(
                test_name="Total Cholesterol",
                value=242,
                unit="mg/dL",
                reference_range="<200",
                flag="H",
                loinc_code="2093-3",
            ),
            LabResult(
                test_name="Urine Protein",
                value="Negative",
                unit=None,
                reference_range="Negative",
                flag="normal",
                loinc_code=None,
            ),
            LabResult(
                test_name="Platelets",
                value=None,
                unit="x10^3/uL",
                reference_range=None,
                flag="normal",
                loinc_code="777-3",
            ),
        ],
    )


def _bundle(report: LabReport | None = None) -> dict:
    return lab_report_to_bundle(
        report or _report(), document_id=DOC_ID, timestamp=datetime(2025, 9, 16, tzinfo=UTC)
    )


def _observations(bundle: dict) -> list[dict]:
    return [entry["resource"] for entry in bundle["entry"]]


def test_bundle_structure():
    bundle = _bundle()
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "collection"
    assert bundle["timestamp"] == "2025-09-16T00:00:00+00:00"
    assert len(bundle["entry"]) == 4
    for entry in bundle["entry"]:
        obs = entry["resource"]
        assert obs["resourceType"] == "Observation"
        assert obs["status"] == "final"
        assert entry["fullUrl"] == f"urn:uuid:{obs['id']}"
        assert obs["category"][0]["coding"][0]["code"] == "laboratory"
        assert obs["subject"] == {
            "identifier": {"system": "urn:medidoc:patient-ref", "value": "pt_0123456789abcdef"}
        }
        assert obs["effectiveDateTime"] == "2025-09-15"
    json.dumps(bundle)  # must be plain JSON


def test_numeric_result_with_loinc_ucum_range_and_interpretation():
    hemoglobin = _observations(_bundle())[0]
    assert hemoglobin["code"] == {
        "coding": [
            {
                "system": "http://loinc.org",
                "code": "718-7",
                "display": "Hemoglobin [Mass/volume] in Blood",
            }
        ],
        "text": "Hemoglobin",
    }
    assert hemoglobin["valueQuantity"] == {
        "value": 11.2,
        "unit": "g/dL",
        "system": "http://unitsofmeasure.org",
        "code": "g/dL",
    }
    reference_range = hemoglobin["referenceRange"][0]
    assert reference_range["low"]["value"] == 12.0
    assert reference_range["high"]["value"] == 16.0
    assert reference_range["text"] == "12.0-16.0"
    assert hemoglobin["interpretation"][0]["coding"][0] == {
        "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation",
        "code": "L",
        "display": "Low",
    }


def test_upper_bound_only_range():
    cholesterol = _observations(_bundle())[1]
    reference_range = cholesterol["referenceRange"][0]
    assert "low" not in reference_range
    assert reference_range["high"]["value"] == 200.0
    assert cholesterol["interpretation"][0]["coding"][0]["code"] == "H"


def test_qualitative_and_missing_values():
    _, _, protein, platelets = _observations(_bundle())
    assert protein["valueString"] == "Negative"
    assert "valueQuantity" not in protein
    assert protein["code"] == {"text": "Urine Protein"}  # no LOINC -> text only, not guessed
    assert protein["referenceRange"] == [{"text": "Negative"}]

    assert "valueQuantity" not in platelets
    assert platelets["dataAbsentReason"]["coding"][0]["code"] == "unknown"
    assert "referenceRange" not in platelets


def test_ids_are_deterministic_per_document():
    first, second = _bundle(), _bundle()
    assert [e["fullUrl"] for e in first["entry"]] == [e["fullUrl"] for e in second["entry"]]
    other = lab_report_to_bundle(_report(), document_id=UUID(int=1))
    assert first["entry"][0]["fullUrl"] != other["entry"][0]["fullUrl"]


def test_subject_omitted_without_patient_ref():
    for obs in _observations(_bundle(_report(patient_ref=None))):
        assert "subject" not in obs


@pytest.mark.parametrize(
    ("unit", "ucum"),
    [
        ("g/dL", "g/dL"),
        ("x10^3/uL", "10*3/uL"),
        ("K/uL", "10*3/uL"),
        ("\u00b5IU/mL", "u[IU]/mL"),
        ("mIU/L", "m[IU]/L"),
        ("mL/min/1.73m2", "mL/min/{1.73_m2}"),
        # caret mangled by real OCR
        ("x10*3/uL", "10*3/uL"),
        ("x10%3/uL", "10*3/uL"),
        ("x1073/uL", "10*3/uL"),
        ("x10*6/uL", "10*6/uL"),
        ("x10^9/L", "10*9/L"),
        ("x107/uL", None),
        ("furlongs", None),
        (None, None),
    ],
)
def test_to_ucum(unit, ucum):
    assert to_ucum(unit) == ucum


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("12.0-16.0", 12.0, 16.0),
        ("12.0 \u2013 16.0 g/dL", 12.0, 16.0),
        ("4.0 to 11.0", 4.0, 11.0),
        ("150,000-450,000", 150000.0, 450000.0),
        ("4,0-11.0", 4.0, 11.0),  # decimal comma (real OCR output)
        ("<200", None, 200.0),
        ("<= 5.6", None, 5.6),
        (">=40", 40.0, None),
        ("> 60", 60.0, None),
        ("-2 to 2", -2.0, 2.0),
    ],
)
def test_parse_reference_range(text, low, high):
    parsed = parse_reference_range(text)
    assert parsed is not None
    assert (parsed.low, parsed.high) == (low, high)


@pytest.mark.parametrize("text", ["Negative", "", None, "see note"])
def test_unparseable_reference_range(text):
    assert parse_reference_range(text) is None
