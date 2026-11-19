"""Generate synthetic, multi-page lab report PDFs for demos and evaluation.

ALL DATA IS FICTIONAL. Names, MRNs, phone numbers (555-01xx is reserved for
fiction) and e-mail domains (example.com/.org are reserved) are invented. Every page
carries a "SYNTHETIC - NOT REAL PATIENT DATA" banner.

The identifiers are present on purpose: they exercise the MRN pseudonymisation and
PHI redaction paths.

    python sample-data/generate_samples.py          # writes PDFs next to this script
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

rl_config.invariant = 1  # deterministic output (no random IDs/timestamps in the PDF)

OUT_DIR = Path(__file__).resolve().parent
EM_DASH = chr(0x2014)
BANNER = f"SYNTHETIC {EM_DASH} NOT REAL PATIENT DATA"

STYLES = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=STYLES["Heading1"], fontSize=15, spaceAfter=6)
H2 = ParagraphStyle("H2", parent=STYLES["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=6)
BODY = ParagraphStyle("Body", parent=STYLES["BodyText"], fontSize=10, leading=14)

# (test, result, flag, units, reference range)
Row = tuple[str, str, str, str, str]


@dataclass
class Patient:
    name: str
    dob: str
    sex: str
    mrn: str
    phone: str
    email: str


@dataclass
class Report:
    filename: str
    institution: str
    title: str
    patient: Patient
    header_fields: list[tuple[str, str]]
    pages: list[list] = field(default_factory=list)  # flowables per page


def _demographics(patient: Patient, extra: list[tuple[str, str]]) -> Table:
    fields = [
        ("Patient Name:", patient.name),
        ("DOB:", patient.dob),
        ("Sex:", patient.sex),
        ("MRN:", patient.mrn),
        ("Phone:", patient.phone),
        ("Email:", patient.email),
        *extra,
    ]
    # two key/value pairs per row
    rows = []
    for i in range(0, len(fields), 2):
        pair = fields[i : i + 2]
        row = [cell for kv in pair for cell in kv]
        rows.append(row + [""] * (4 - len(row)))
    table = Table(rows, colWidths=[1.45 * inch, 2.0 * inch, 1.2 * inch, 2.15 * inch])
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 9.5),
                ("FONT", (0, 0), (0, -1), "Helvetica-Bold", 9.5),
                ("FONT", (2, 0), (2, -1), "Helvetica-Bold", 9.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
            ]
        )
    )
    return table


def _results_table(rows: list[Row]) -> Table:
    data = [["Test", "Result", "Flag", "Units", "Reference Range"], *rows]
    table = Table(
        data,
        colWidths=[2.3 * inch, 0.9 * inch, 0.55 * inch, 1.35 * inch, 1.5 * inch],
        repeatRows=1,
    )
    style = [
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 10),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 10),
        ("LINEBELOW", (0, 0), (-1, 0), 1, colors.black),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]
    for i, row in enumerate(rows, start=1):
        if row[2] in {"H", "L"}:  # abnormal results in bold, as many lab reports do
            style.append(("FONT", (0, i), (-1, i), "Helvetica-Bold", 10))
    table.setStyle(TableStyle(style))
    return table


def _section(title: str, rows: list[Row]) -> KeepTogether:
    return KeepTogether([Paragraph(title, H2), _results_table(rows)])


def _paragraphs(*texts: str) -> list[Paragraph]:
    return [Paragraph(t, BODY) for t in texts]


def _build(report: Report) -> Path:
    path = OUT_DIR / report.filename

    def decorate(canvas, doc) -> None:  # runs on every page
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#8B0000"))
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawCentredString(LETTER[0] / 2, LETTER[1] - 0.5 * inch, BANNER)
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(0.75 * inch, 0.5 * inch, f"{report.institution} (fictional)")
        canvas.drawRightString(LETTER[0] - 0.75 * inch, 0.5 * inch, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(path),
        pagesize=LETTER,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.85 * inch,
        bottomMargin=0.8 * inch,
        title=f"{report.title} (synthetic)",
        author="MediDoc synthetic data generator",
    )
    story: list = [
        Paragraph(report.institution, H1),
        Paragraph(report.title, H2),
        _demographics(report.patient, report.header_fields),
        Spacer(1, 10),
    ]
    for i, page in enumerate(report.pages):
        if i:
            story.append(PageBreak())
        story.extend(page)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return path


def report_cbc_cmp() -> Report:
    """3 pages: CBC (p1), metabolic panel (p2), comments (p3)."""
    patient = Patient(
        name="Jordan A. Sample",
        dob="1984-03-12",
        sex="F",
        mrn="SYN-100234",
        phone="(555) 010-2233",
        email="jordan.sample@example.com",
    )
    return Report(
        filename="sample-01-cbc-cmp.pdf",
        institution="Lakeside Reference Laboratory",
        title="Laboratory Report: CBC and Comprehensive Metabolic Panel",
        patient=patient,
        header_fields=[
            ("Ordering Provider:", "Dr. Casey Placeholder"),
            ("Specimen:", "Venous blood"),
            ("Collected:", "2025-09-15 07:45"),
            ("Reported:", "2025-09-16 10:12"),
        ],
        pages=[
            [
                _section(
                    "COMPLETE BLOOD COUNT (CBC)",
                    [
                        ("WBC", "11.8", "H", "x10^3/uL", "4.0-11.0"),
                        ("RBC", "4.05", "L", "x10^6/uL", "4.20-5.40"),
                        ("Hemoglobin", "11.2", "L", "g/dL", "12.0-16.0"),
                        ("Hematocrit", "34.1", "L", "%", "36.0-46.0"),
                        ("MCV", "84.2", "", "fL", "80.0-100.0"),
                        ("Platelets", "245", "", "x10^3/uL", "150-400"),
                    ],
                ),
            ],
            [
                _section(
                    "COMPREHENSIVE METABOLIC PANEL (CMP) - FASTING",
                    [
                        ("Glucose", "128", "H", "mg/dL", "70-99"),
                        ("BUN", "22", "", "mg/dL", "6-24"),
                        ("Creatinine", "1.42", "H", "mg/dL", "0.57-1.11"),
                        ("eGFR", "47", "L", "mL/min/1.73m2", ">=60"),
                        ("Sodium", "138", "", "mmol/L", "136-145"),
                        ("Potassium", "5.4", "H", "mmol/L", "3.5-5.1"),
                        ("Chloride", "101", "", "mmol/L", "98-107"),
                        ("ALT", "52", "H", "U/L", "7-35"),
                        ("AST", "30", "", "U/L", "10-40"),
                    ],
                ),
            ],
            [
                Paragraph("COMMENTS AND INTERPRETATION", H2),
                *_paragraphs(
                    "Specimen showed slight hemolysis. Potassium may be falsely elevated. "
                    "Recommend repeat basic metabolic panel in 1 week.",
                    "Mild normocytic anemia pattern. Correlate clinically and consider iron "
                    "studies.",
                    "Creatinine is elevated with a reduced eGFR. Avoid nephrotoxic medications "
                    "until repeat testing is complete.",
                    "Fasting status: 10 hours (patient reported). Critical values: none.",
                    "Electronically verified by Taylor Q. Technologist, MLS (fictional), "
                    "on 2025-09-16.",
                ),
            ],
        ],
    )


def report_lipid_a1c_thyroid() -> Report:
    """2 pages: lipid panel (p1), diabetes + thyroid (p2)."""
    patient = Patient(
        name="Riley B. Example",
        dob="1971-11-02",
        sex="M",
        mrn="SYN-200871",
        phone="(555) 010-4471",
        email="riley.example@example.org",
    )
    return Report(
        filename="sample-02-lipid-a1c-thyroid.pdf",
        institution="Lakeside Reference Laboratory",
        title="Laboratory Report: Lipid Panel, Hemoglobin A1c and Thyroid",
        patient=patient,
        header_fields=[
            ("Ordering Provider:", "Dr. Morgan Placeholder"),
            ("Specimen:", "Venous blood, fasting 12 h"),
            ("Collected:", "2025-10-03 08:10"),
            ("Reported:", "2025-10-03 16:40"),
        ],
        pages=[
            [
                _section(
                    "LIPID PANEL (FASTING)",
                    [
                        ("Total Cholesterol", "242", "H", "mg/dL", "<200"),
                        ("Triglycerides", "210", "H", "mg/dL", "<150"),
                        ("HDL Cholesterol", "38", "L", "mg/dL", ">=40"),
                        ("LDL Cholesterol (calc)", "162", "H", "mg/dL", "<100"),
                        ("Non-HDL Cholesterol", "204", "H", "mg/dL", "<130"),
                    ],
                ),
                Spacer(1, 8),
                *_paragraphs(
                    "Cardiovascular risk note: LDL targets depend on overall cardiovascular "
                    "risk. Discuss lipid-lowering therapy with the treating clinician."
                ),
            ],
            [
                _section(
                    "DIABETES AND THYROID",
                    [
                        ("Hemoglobin A1c", "7.4", "H", "%", "4.0-5.6"),
                        ("Glucose, Fasting", "142", "H", "mg/dL", "70-99"),
                        ("TSH", "2.15", "", "mIU/L", "0.45-4.50"),
                        ("Free T4", "1.2", "", "ng/dL", "0.8-1.8"),
                    ],
                ),
                Spacer(1, 8),
                *_paragraphs(
                    "Interpretation: an HbA1c of 6.5% or higher is consistent with diabetes "
                    "mellitus (ADA criteria). Thyroid function is within normal limits."
                ),
            ],
        ],
    )


def report_discharge_summary() -> Report:
    """3 pages: diagnoses + hospital course (p1), labs (p2), meds + follow-up (p3)."""
    patient = Patient(
        name="Morgan C. Testcase",
        dob="1958-06-25",
        sex="M",
        mrn="SYN-300552",
        phone="(555) 010-7719",
        email="morgan.testcase@example.com",
    )
    return Report(
        filename="sample-03-discharge-summary.pdf",
        institution="Lakeside General Hospital",
        title="Discharge Summary",
        patient=patient,
        header_fields=[
            ("Attending:", "Dr. Avery Placeholder"),
            ("Admitted:", "2025-08-02"),
            ("Discharged:", "2025-08-06"),
            ("Disposition:", "Home"),
        ],
        pages=[
            [
                Paragraph("DIAGNOSES", H2),
                *_paragraphs(
                    "Principal diagnosis: Community-acquired pneumonia, right lower lobe.",
                    "Secondary diagnoses: Type 2 diabetes mellitus; essential hypertension.",
                    "Allergies: Sulfa drugs (rash).",
                ),
                Paragraph("HOSPITAL COURSE", H2),
                *_paragraphs(
                    "The patient presented to the emergency department with three days of "
                    "fever, productive cough and pleuritic chest pain. Chest X-ray showed right "
                    "lower lobe consolidation. Blood cultures were negative.",
                    "The patient was treated with intravenous ceftriaxone and azithromycin and "
                    "improved steadily. Fever resolved on hospital day 2, and antibiotics were "
                    "switched to oral amoxicillin-clavulanate on hospital day 3. Supplemental "
                    "oxygen was weaned to room air by day 3.",
                    "Blood glucose was managed with basal-bolus insulin while inpatient; the "
                    "home metformin was resumed at discharge.",
                ),
            ],
            [
                Paragraph("LABORATORY RESULTS", H2),
                _section(
                    "Admission labs (2025-08-02)",
                    [
                        ("WBC", "15.6", "H", "x10^3/uL", "4.0-11.0"),
                        ("Hemoglobin", "12.9", "", "g/dL", "12.0-16.0"),
                        ("Creatinine", "1.3", "H", "mg/dL", "0.6-1.2"),
                        ("Sodium", "133", "L", "mmol/L", "136-145"),
                        ("C-Reactive Protein", "148", "H", "mg/L", "<10"),
                        ("Procalcitonin", "0.9", "H", "ng/mL", "<0.5"),
                    ],
                ),
                _section(
                    "Discharge labs (2025-08-06)",
                    [
                        ("WBC", "8.9", "", "x10^3/uL", "4.0-11.0"),
                        ("Hemoglobin", "12.5", "", "g/dL", "12.0-16.0"),
                        ("Creatinine", "1.0", "", "mg/dL", "0.6-1.2"),
                        ("Sodium", "138", "", "mmol/L", "136-145"),
                        ("C-Reactive Protein", "22", "H", "mg/L", "<10"),
                    ],
                ),
            ],
            [
                Paragraph("DISCHARGE MEDICATIONS", H2),
                *_paragraphs(
                    "1. Amoxicillin-clavulanate 875/125 mg by mouth twice daily for 3 more days "
                    "(to complete 7 days of antibiotics).",
                    "2. Metformin 1000 mg by mouth twice daily (home dose resumed).",
                    "3. Lisinopril 10 mg by mouth once daily.",
                    "4. Acetaminophen 650 mg by mouth every 6 hours as needed for fever.",
                ),
                Paragraph("FOLLOW-UP", H2),
                *_paragraphs(
                    "Primary care follow-up within 7 days of discharge.",
                    "Repeat chest X-ray in 6 weeks to confirm resolution of the consolidation.",
                    "Return to the emergency department for fever above 38.5 C, shortness of "
                    "breath or chest pain.",
                ),
                Paragraph("CONDITION AT DISCHARGE", H2),
                *_paragraphs("Stable, ambulatory, on room air."),
            ],
        ],
    )


def main() -> None:
    for factory in (report_cbc_cmp, report_lipid_a1c_thyroid, report_discharge_summary):
        print(f"wrote {_build(factory()).relative_to(OUT_DIR.parent)}")


if __name__ == "__main__":
    main()
