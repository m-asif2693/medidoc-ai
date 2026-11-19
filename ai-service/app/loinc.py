"""Deterministic LOINC lookup for common lab tests.

The LLM is never asked for LOINC codes: models confidently invent plausible-looking
codes. Codes come from this curated table instead, and unknown tests stay `None`
rather than being guessed.

Production: replace with the lab's own compendium mapping (labs usually send LOINC
in their HL7v2/FHIR feeds) or a terminology server (e.g. the full LOINC table,
UMLS, Ontoserver).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LOINC_SYSTEM = "http://loinc.org"


@dataclass(frozen=True)
class LoincCode:
    code: str
    display: str  # LOINC long common name
    ucum_unit: str  # canonical UCUM unit for this measurement


# canonical key -> code
LOINC_CODES: dict[str, LoincCode] = {
    "hemoglobin": LoincCode("718-7", "Hemoglobin [Mass/volume] in Blood", "g/dL"),
    "wbc": LoincCode("6690-2", "Leukocytes [#/volume] in Blood by Automated count", "10*3/uL"),
    "platelets": LoincCode("777-3", "Platelets [#/volume] in Blood by Automated count", "10*3/uL"),
    "glucose": LoincCode("2345-7", "Glucose [Mass/volume] in Serum or Plasma", "mg/dL"),
    # Fasting glucose has its own code; keeping it separate shows why exact
    # matching matters more than fuzzy matching here.
    "fasting glucose": LoincCode(
        "1558-6", "Fasting glucose [Mass/volume] in Serum or Plasma", "mg/dL"
    ),
    "hba1c": LoincCode("4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood", "%"),
    "creatinine": LoincCode("2160-0", "Creatinine [Mass/volume] in Serum or Plasma", "mg/dL"),
    "sodium": LoincCode("2951-2", "Sodium [Moles/volume] in Serum or Plasma", "mmol/L"),
    "potassium": LoincCode("2823-3", "Potassium [Moles/volume] in Serum or Plasma", "mmol/L"),
    "alt": LoincCode(
        "1742-6",
        "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
        "U/L",
    ),
    "ast": LoincCode(
        "1920-8",
        "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
        "U/L",
    ),
    "cholesterol": LoincCode("2093-3", "Cholesterol [Mass/volume] in Serum or Plasma", "mg/dL"),
    # Routine lipid panels report a calculated (Friedewald/Martin) LDL.
    "ldl": LoincCode(
        "13457-7",
        "Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation",
        "mg/dL",
    ),
    "hdl": LoincCode("2085-9", "Cholesterol in HDL [Mass/volume] in Serum or Plasma", "mg/dL"),
    "triglycerides": LoincCode("2571-8", "Triglyceride [Mass/volume] in Serum or Plasma", "mg/dL"),
    "tsh": LoincCode("3016-3", "Thyrotropin [Units/volume] in Serum or Plasma", "m[IU]/L"),
}

# Aliases are written in normalised form (see _normalise): lowercase, single spaces,
# punctuation replaced by spaces.
_ALIASES: dict[str, tuple[str, ...]] = {
    "hemoglobin": ("hemoglobin", "haemoglobin", "hgb", "hb"),
    "wbc": (
        "wbc",
        "white blood cell",
        "white blood cells",
        "white blood cell count",
        "white cell count",
        "leukocytes",
        "leukocyte count",
    ),
    "platelets": ("platelets", "platelet", "platelet count", "plt"),
    "glucose": ("glucose", "blood glucose", "glucose random", "random glucose"),
    "fasting glucose": (
        "fasting glucose",
        "glucose fasting",
        "fasting blood glucose",
        "fbg",
        "fasting plasma glucose",
        "fpg",
    ),
    "hba1c": (
        "hba1c",
        "hb a1c",
        "a1c",
        "hemoglobin a1c",
        "haemoglobin a1c",
        "glycated hemoglobin",
        "glycosylated hemoglobin",
        # Tesseract reads "A1c" as "Alc" (1 -> l) on real scans
        "hemoglobin alc",
        "haemoglobin alc",
        "hbalc",
        "hb alc",
    ),
    "creatinine": ("creatinine", "creat", "cr"),
    "sodium": ("sodium", "na"),
    "potassium": ("potassium", "k"),
    "alt": ("alt", "sgpt", "alanine aminotransferase", "alanine transaminase"),
    "ast": ("ast", "sgot", "aspartate aminotransferase", "aspartate transaminase"),
    "cholesterol": ("cholesterol", "total cholesterol", "chol"),
    "ldl": (
        "ldl",
        "ldl c",
        "ldl cholesterol",
        "ldl calculated",
        "ldl cholesterol calculated",
        "ldl cholesterol calc",
        "ldl calc",
        "low density lipoprotein",
    ),
    "hdl": ("hdl", "hdl c", "hdl cholesterol", "high density lipoprotein"),
    "triglycerides": ("triglycerides", "triglyceride", "trig", "tg"),
    "tsh": ("tsh", "thyrotropin", "thyroid stimulating hormone"),
}

_ALIAS_INDEX: dict[str, str] = {
    alias: key for key, aliases in _ALIASES.items() for alias in aliases
}

# Words that qualify a test without changing which test it is
# ("Sodium, Serum", "Total Cholesterol", "Platelet Count").
# Deliberately excludes specimen words like "urine": "Glucose, Urine" must NOT map
# to serum glucose.
_QUALIFIERS = frozenset(
    {"serum", "plasma", "level", "levels", "test", "result", "count", "total", "s", "p"}
)

_PARENS = re.compile(r"\(([^)]*)\)")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _normalise(name: str) -> str:
    return " ".join(_NON_ALNUM.sub(" ", name.lower()).split())


def _strip_qualifiers(name: str) -> str:
    return " ".join(w for w in name.split() if w not in _QUALIFIERS)


def _candidates(test_name: str) -> list[str]:
    """Normalised spellings to try, most specific first.

    "Hemoglobin A1c (HbA1c)" -> "hemoglobin a1c hba1c", "hemoglobin a1c", "hba1c", ...
    """
    variants = [test_name, _PARENS.sub(" ", test_name), *_PARENS.findall(test_name)]
    out: list[str] = []
    for variant in variants:
        norm = _normalise(variant)
        for candidate in (norm, _strip_qualifiers(norm)):
            if candidate and candidate not in out:
                out.append(candidate)
    return out


def lookup_loinc(test_name: str) -> LoincCode | None:
    """Exact (normalised) alias match only; never fuzzy. Unknown -> None."""
    for candidate in _candidates(test_name):
        key = _ALIAS_INDEX.get(candidate)
        if key is not None:
            return LOINC_CODES[key]
    return None


_LOINC_BY_CODE = {c.code: c for c in LOINC_CODES.values()}


def loinc_by_code(code: str) -> LoincCode | None:
    return _LOINC_BY_CODE.get(code)
