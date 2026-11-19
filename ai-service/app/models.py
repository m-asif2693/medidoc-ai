"""Domain models for structured lab-report extraction.

There are two layers on purpose:

* ``ExtractedLabReport`` is the contract with the LLM. Its JSON Schema is sent to
  the model as a Structured Outputs schema, so the *shape* is guaranteed by the API.
  The Pydantic validators below add the *semantic* rules a JSON Schema cannot express
  (real calendar dates, no future dates, numeric coercion, flag/range consistency).
  A validation failure triggers one retry with the errors fed back (see extraction.py).

* ``LabReport`` is what we persist and serve. It adds fields the LLM must never
  produce: LOINC codes (deterministic lookup) and a pseudonymous patient reference
  (HMAC computed locally, never by the model).

Schema-shaping rule: no ``default=`` and no ``Field`` constraints (min_length, etc.)
on the LLM-facing models. Strict mode requires every property to be present, and only
supports a subset of JSON Schema keywords, so constraints live in validators instead.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .loinc import lookup_loinc
from .ranges import parse_reference_range

Flag = Literal["H", "L", "normal"]

_FLAG_SYNONYMS: dict[str, str] = {
    "h": "H",
    "high": "H",
    "hi": "H",
    "l": "L",
    "low": "L",
    "lo": "L",
    "n": "normal",
    "normal": "normal",
    "": "normal",
}

# 13.5 / -2 / 1,200 / 1,200.5 -- deliberately does not accept "<0.5" or "1.2e3"
_NUMERIC = re.compile(r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
# "34,1": decimal comma (European notation, or OCR misreading the point on real scans).
# One or two digits after the comma, so "1,200" stays a thousands separator.
_DECIMAL_COMMA = re.compile(r"[-+]?\d+,\d{1,2}")


class ExtractedLabResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_name: str = Field(
        description="Test name as printed, without the value, e.g. 'Hemoglobin'."
    )
    value: float | str | None = Field(
        description=(
            "Result value. A JSON number when the result is numeric (e.g. 13.5); "
            "otherwise the text exactly as printed (e.g. 'Negative', '<0.5'). "
            "null if no value is printed."
        )
    )
    unit: str | None = Field(description="Unit as printed (e.g. 'g/dL'), or null.")
    reference_range: str | None = Field(
        description="Reference range as printed (e.g. '12.0-16.0', '<200'), or null."
    )
    flag: Flag = Field(
        description=(
            "'H' if the result is marked high or is above the reference range, "
            "'L' if marked low or below the range, otherwise 'normal'."
        )
    )

    @field_validator("test_name")
    @classmethod
    def _test_name_not_blank(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("test_name must not be empty")
        return v

    @field_validator("value")
    @classmethod
    def _coerce_numeric_string(cls, v: float | str | None) -> float | str | None:
        # Models sometimes quote numbers ("13.5"); store them as numbers so FHIR
        # can emit valueQuantity rather than valueString.
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return None
            if _NUMERIC.fullmatch(s):
                return float(s.replace(",", ""))
            if _DECIMAL_COMMA.fullmatch(s):
                return float(s.replace(",", "."))
            return s
        return v

    @field_validator("unit", "reference_range")
    @classmethod
    def _blank_to_none(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = " ".join(v.split())
        return v or None

    @field_validator("flag", mode="before")
    @classmethod
    def _normalise_flag(cls, v: object) -> object:
        # Strict mode already enforces the enum with OpenAI; this keeps the model
        # usable with providers that only support plain JSON mode.
        if isinstance(v, str):
            return _FLAG_SYNONYMS.get(v.strip().lower(), v)
        return v

    @model_validator(mode="after")
    def _flag_consistent_with_range(self) -> ExtractedLabResult:
        # Reject only *impossible* combinations (e.g. flagged High while below the
        # lower limit) -- the usual symptom of a column mix-up. "normal" outside the
        # range is allowed, because labs apply their own flagging rules.
        if isinstance(self.value, float):
            rng = parse_reference_range(self.reference_range)
            if rng is not None:
                actual = rng.classify(self.value)
                if (self.flag, actual) in {("H", "L"), ("L", "H")}:
                    raise ValueError(
                        f"flag '{self.flag}' contradicts value {self.value} with reference "
                        f"range '{self.reference_range}'; re-read this row"
                    )
        return self


class ExtractedLabReport(BaseModel):
    """What the LLM returns. Note: no patient identifiers and no LOINC codes."""

    model_config = ConfigDict(extra="forbid")

    report_date: date | None = Field(
        description=(
            "Specimen collection date (or report date if no collection date), "
            "formatted YYYY-MM-DD. null if absent."
        )
    )
    tests: list[ExtractedLabResult] = Field(
        description="Every laboratory test result in the document, in document order."
    )

    @field_validator("report_date")
    @classmethod
    def _not_in_future(cls, v: date | None) -> date | None:
        # One day of slack for timezone differences between lab and server.
        if v is not None and v > date.today() + timedelta(days=1):
            raise ValueError(
                f"report_date {v.isoformat()} is in the future; use the collection or "
                "report date printed on the document"
            )
        return v


class LabResult(ExtractedLabResult):
    loinc_code: str | None = Field(
        default=None, description="LOINC code from the local lookup table, if known."
    )


class LabReport(BaseModel):
    """Persisted/served representation of a document's structured data."""

    patient_ref: str | None = Field(
        default=None,
        description="Pseudonymous patient id (keyed HMAC of the MRN). Never a name or MRN.",
    )
    report_date: date | None = None
    tests: list[LabResult] = Field(default_factory=list)

    @classmethod
    def from_extraction(
        cls, extracted: ExtractedLabReport, *, patient_ref: str | None
    ) -> LabReport:
        tests = []
        for t in extracted.tests:
            loinc = lookup_loinc(t.test_name)
            tests.append(LabResult(**t.model_dump(), loinc_code=loinc.code if loinc else None))
        return cls(patient_ref=patient_ref, report_date=extracted.report_date, tests=tests)
