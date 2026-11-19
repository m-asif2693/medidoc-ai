# Synthetic sample data

**Everything here is fictional.** Every page is stamped *SYNTHETIC — NOT REAL PATIENT DATA*.
Names, MRNs (`SYN-…`), phone numbers (`555-01xx`, reserved for fiction) and e-mail domains
(`example.com` / `example.org`, reserved) are invented. Identifiers are included on purpose, to
exercise pseudonymisation and PHI redaction.

| File | Pages | Content |
|---|---|---|
| `sample-01-cbc-cmp.pdf` | 3 | CBC (p1), fasting metabolic panel (p2), comments (p3) |
| `sample-02-lipid-a1c-thyroid.pdf` | 2 | Lipid panel (p1), HbA1c / fasting glucose / thyroid (p2) |
| `sample-03-discharge-summary.pdf` | 3 | Diagnoses + hospital course (p1), admission/discharge labs (p2), medications + follow-up (p3) |

Regenerate (deterministic output):

```bash
python sample-data/generate_samples.py   # needs reportlab (ai-service/requirements-dev.txt)
```
