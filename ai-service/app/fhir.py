"""FHIR R4 export: LabReport -> Bundle (type "collection") of Observation resources.

Mapping per lab result:
  test_name/loinc_code -> Observation.code (LOINC coding when known, always `text`)
  value                -> valueQuantity (numeric, UCUM-coded unit when recognised)
                          | valueString (qualitative) | dataAbsentReason (missing)
  reference_range      -> referenceRange.low/high (parsed) + .text (as printed)
  flag                 -> interpretation (v3 ObservationInterpretation H / L / N)
  patient_ref          -> subject as a *logical* reference (identifier), since we only
                          hold a pseudonym -- no Patient resource and no PHI.
  report_date          -> effectiveDateTime

Resource ids are UUIDv5(document_id, index): exporting the same document twice yields
the same ids, which keeps downstream upserts idempotent.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from .loinc import LOINC_SYSTEM, loinc_by_code
from .models import LabReport, LabResult
from .ranges import parse_reference_range

UCUM_SYSTEM = "http://unitsofmeasure.org"
OBSERVATION_CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/observation-category"
INTERPRETATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
DATA_ABSENT_REASON_SYSTEM = "http://terminology.hl7.org/CodeSystem/data-absent-reason"
PATIENT_REF_SYSTEM = "urn:medidoc:patient-ref"
OBSERVATION_ID_SYSTEM = "urn:medidoc:observation"

_INTERPRETATION = {"H": ("H", "High"), "L": ("L", "Low"), "normal": ("N", "Normal")}

# Printed unit (lowercased, no spaces, micro sign -> "u") -> UCUM code.
_UCUM: dict[str, str] = {
    "g/dl": "g/dL",
    "g/l": "g/L",
    "mg/dl": "mg/dL",
    "mg/l": "mg/L",
    "ng/ml": "ng/mL",
    "ng/dl": "ng/dL",
    "pg/ml": "pg/mL",
    "mmol/l": "mmol/L",
    "umol/l": "umol/L",
    "meq/l": "meq/L",
    "u/l": "U/L",
    "iu/l": "[IU]/L",
    "%": "%",
    "fl": "fL",
    "pg": "pg",
    "x10^3/ul": "10*3/uL",
    "x10e3/ul": "10*3/uL",
    "10^3/ul": "10*3/uL",
    "10*3/ul": "10*3/uL",
    "k/ul": "10*3/uL",
    "thou/ul": "10*3/uL",
    "x10^6/ul": "10*6/uL",
    "x10e6/ul": "10*6/uL",
    "10^6/ul": "10*6/uL",
    "10*6/ul": "10*6/uL",
    "x10^9/l": "10*9/L",
    "10^9/l": "10*9/L",
    "miu/l": "m[IU]/L",
    "uiu/ml": "u[IU]/mL",
    "mu/l": "mU/L",
    "ml/min/1.73m2": "mL/min/{1.73_m2}",
    "ml/min/1.73m^2": "mL/min/{1.73_m2}",
}


# Counts like "x10^3/uL". Real OCR mangles the caret: x10*3, x10%3, x10*%3, and x1073
# (caret read as 7), so accept those spellings of a 10^3/10^6/10^9 power.
_POWER_OF_TEN = re.compile(r"x?10(?:\^|\*%|\*|%|7|e)?([369])/(ul|l)")


def to_ucum(unit: str | None) -> str | None:
    if not unit:
        return None
    key = unit.replace("\u00b5", "u").replace("\u03bc", "u").replace(" ", "").lower()
    if key in _UCUM:
        return _UCUM[key]
    if m := _POWER_OF_TEN.fullmatch(key):
        return f"10*{m.group(1)}/{'uL' if m.group(2) == 'ul' else 'L'}"
    return None


def lab_report_to_bundle(
    report: LabReport, *, document_id: UUID, timestamp: datetime | None = None
) -> dict[str, Any]:
    entries = []
    for index, result in enumerate(report.tests):
        observation_id = str(uuid.uuid5(document_id, f"observation/{index}"))
        entries.append(
            {
                "fullUrl": f"urn:uuid:{observation_id}",
                "resource": lab_result_to_observation(
                    result,
                    observation_id=observation_id,
                    business_id=f"{document_id}/{index}",
                    patient_ref=report.patient_ref,
                    effective=report.report_date,
                ),
            }
        )
    return {
        "resourceType": "Bundle",
        "id": str(uuid.uuid5(document_id, "bundle")),
        "type": "collection",
        "timestamp": (timestamp or datetime.now(UTC)).isoformat(timespec="seconds"),
        "entry": entries,
    }


def lab_result_to_observation(
    result: LabResult,
    *,
    observation_id: str,
    business_id: str,
    patient_ref: str | None,
    effective: date | None,
) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "resourceType": "Observation",
        "id": observation_id,
        "identifier": [{"system": OBSERVATION_ID_SYSTEM, "value": business_id}],
        "status": "final",
        "category": [
            {
                "coding": [
                    {
                        "system": OBSERVATION_CATEGORY_SYSTEM,
                        "code": "laboratory",
                        "display": "Laboratory",
                    }
                ]
            }
        ],
        "code": _code(result),
    }
    if patient_ref:
        observation["subject"] = {
            "identifier": {"system": PATIENT_REF_SYSTEM, "value": patient_ref}
        }
    if effective:
        observation["effectiveDateTime"] = effective.isoformat()
    observation.update(_value(result))
    if (reference_range := _reference_range(result)) is not None:
        observation["referenceRange"] = [reference_range]
    code, display = _INTERPRETATION[result.flag]
    observation["interpretation"] = [
        {"coding": [{"system": INTERPRETATION_SYSTEM, "code": code, "display": display}]}
    ]
    return observation


def _code(result: LabResult) -> dict[str, Any]:
    concept: dict[str, Any] = {}
    loinc = loinc_by_code(result.loinc_code) if result.loinc_code else None
    if loinc is not None:
        concept["coding"] = [{"system": LOINC_SYSTEM, "code": loinc.code, "display": loinc.display}]
    concept["text"] = result.test_name  # unknown tests are still exported, text-only
    return concept


def _quantity(value: float, unit: str | None) -> dict[str, Any]:
    quantity: dict[str, Any] = {"value": value}
    if unit:
        quantity["unit"] = unit  # human-readable, as printed
        if (ucum := to_ucum(unit)) is not None:
            quantity["system"] = UCUM_SYSTEM
            quantity["code"] = ucum
    return quantity


def _value(result: LabResult) -> dict[str, Any]:
    if isinstance(result.value, float):
        return {"valueQuantity": _quantity(result.value, result.unit)}
    if isinstance(result.value, str):
        return {"valueString": result.value}
    return {
        "dataAbsentReason": {
            "coding": [
                {"system": DATA_ABSENT_REASON_SYSTEM, "code": "unknown", "display": "Unknown"}
            ]
        }
    }


def _reference_range(result: LabResult) -> dict[str, Any] | None:
    if not result.reference_range:
        return None
    reference_range: dict[str, Any] = {}
    parsed = parse_reference_range(result.reference_range)
    if parsed is not None:
        if parsed.low is not None:
            reference_range["low"] = _quantity(parsed.low, result.unit)
        if parsed.high is not None:
            reference_range["high"] = _quantity(parsed.high, result.unit)
    reference_range["text"] = result.reference_range
    return reference_range
