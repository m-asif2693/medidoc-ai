# MediDoc AI: a HIPAA-aware medical document assistant

> **Portfolio project. Synthetic data only.** Every document in `sample-data/` is fictional
> and stamped *SYNTHETIC — NOT REAL PATIENT DATA*. Never upload real patient information.

A clinician uploads a lab report or discharge summary (PDF or image). MediDoc OCRs it page by
page, uses an LLM with **Structured Outputs** to extract lab results into validated Pydantic
models, maps tests to **LOINC** codes, stores everything in **PostgreSQL + pgvector**, exports
results as **FHIR R4 Observations**, and answers natural-language questions with **hybrid
retrieval (vector + full-text, fused with RRF)** and **page-level, verified citations**.

| Phase | Scope | Status |
|---|---|---|
| 1 | Core AI service: OCR, structured extraction, chunking, hybrid RAG, FHIR export, tests | ✅ |
| 2 | Synthetic sample PDFs + evaluation harness (hit rate, correctness, faithfulness) | ✅ |
| 3 | HIPAA-style safeguards: PHI redaction, audit logging, secrets | ⏳ |
| 4 | Node/TypeScript gateway: JWT, RBAC, audit, rate limiting, SMART on FHIR OAuth2 | ⏳ |
| 5 | Next.js dashboard | ⏳ |
| 6 | Docker, GitHub Actions CI, Terraform (AWS) | ⏳ |

---

## Architecture

```mermaid
flowchart LR
    user([Clinician]) --> web[Next.js dashboard]
    web -->|HTTPS + JWT| gw[Node/TS gateway<br/>auth · RBAC · audit · rate limit]
    gw -->|internal HTTP| ai[FastAPI AI service]
    gw --> db[(PostgreSQL 16<br/>+ pgvector)]
    ai --> db
    ai --> ocr[OcrProvider<br/>Tesseract / Textract]
    ai --> llm[LLM provider<br/>OpenAI / Azure OpenAI]
    gw -. OAuth2 + PKCE .-> ehr[SMART on FHIR<br/>EHR sandbox]
```

### Ingestion: `POST /documents`

```mermaid
sequenceDiagram
    participant C as Client
    participant A as AI service
    participant O as OCR (Tesseract)
    participant L as OpenAI
    participant D as Postgres
    C->>A: upload PDF/PNG/JPEG
    A->>A: size limit, magic-byte type check, sha256 dedupe
    A->>O: rasterise + OCR page by page
    O-->>A: [(page 1, text), (page 2, text), ...]
    A->>A: page-aware chunking (~500 tokens, 50 overlap)<br/>MRN -> HMAC pseudonym (local, never the LLM)
    par concurrently
        A->>L: embeddings (batched)
    and
        A->>L: structured extraction (strict JSON Schema)
        A->>A: Pydantic validation, 1 retry with errors fed back
    end
    A->>A: LOINC lookup (deterministic table)
    A->>D: ONE transaction: document row + all chunks
    A-->>C: 201 document + extracted lab results
```

### Question answering: `POST /chat`

```mermaid
flowchart LR
    q[question] --> e[embed question]
    e --> v[pgvector HNSW<br/>cosine top-20]
    q --> f[Postgres full-text<br/>OR query, top-20]
    v --> r[Reciprocal Rank Fusion]
    f --> r
    r --> top[top 6 chunks]
    top --> g[LLM answers ONLY from numbered sources<br/>structured: found, answer, citations+quotes]
    g --> c[verify citations:<br/>source exists, quote appears verbatim]
    c --> out[answer + citations<br/>document, filename, page, snippet]
```

## Quickstart (Docker)

Requires Docker Desktop and an OpenAI API key.

```bash
cp .env.example .env          # then set OPENAI_API_KEY, POSTGRES_PASSWORD, PSEUDONYM_SECRET
docker compose up --build     # Postgres 16 + pgvector, and the AI service (with Tesseract/poppler)
```

Open **http://localhost:8000/docs** (Swagger UI):

1. `POST /documents`: upload `sample-data/sample-01-cbc-cmp.pdf`. The response contains the
   extracted lab results with LOINC codes.
2. `POST /chat` with `{"question": "What was the hemoglobin value?"}`. Expected: *11.2 g/dL,
   flagged low (reference 12.0-16.0)*, with a citation to `sample-01-cbc-cmp.pdf`, page 1.
3. `GET /documents/{id}/fhir`: the same results as a FHIR R4 Bundle of Observations.

Or with curl:

```bash
curl -F "file=@sample-data/sample-01-cbc-cmp.pdf" http://localhost:8000/documents
curl -H "Content-Type: application/json" \
     -d '{"question": "What was the hemoglobin value?"}' http://localhost:8000/chat
```

`db/init.sql` runs only when the database volume is first created. After schema changes, run
`docker compose down -v`.

### Running the AI service on the host (hot reload)

```bash
docker compose up -d db
cd ai-service
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # Windows: .venv\Scripts\
uvicorn app.main:app --reload --port 8000
```

Needs `tesseract` and `poppler` installed locally (on Windows, set `TESSERACT_CMD` /
`POPPLER_PATH` in `.env`). The Docker image already contains both.

## AI service API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/documents` | Multipart upload (PDF/PNG/JPEG): OCR, extract, index. `201` new, `200` duplicate |
| `GET` | `/documents` | List documents (no text) |
| `GET` | `/documents/{id}` | Detail incl. extracted `LabReport` JSON |
| `GET` | `/documents/{id}/fhir` | FHIR R4 `Bundle` (`application/fhir+json`) |
| `DELETE` | `/documents/{id}` | Delete document and its chunks (cascade) |
| `POST` | `/chat` | `{question, document_ids?}` → `{answer, found, citations[]}` |
| `GET` | `/health` | Liveness + database check |

Example `/chat` response:

```json
{
  "answer": "Hemoglobin was 11.2 g/dL, flagged low (reference range 12.0-16.0 g/dL).",
  "found": true,
  "citations": [
    {
      "document_id": "1f7c…",
      "filename": "sample-01-cbc-cmp.pdf",
      "page": 1,
      "snippet": "Hemoglobin 11.2 L g/dL 12.0-16.0",
      "quote_verified": true
    }
  ]
}
```

## Tests

```bash
cd ai-service
pytest                  # 133 unit tests, OpenAI mocked, no network or DB needed
ruff check . && ruff format --check .
TEST_DATABASE_URL=postgresql://medidoc:<pw>@localhost:5433/medidoc pytest -m integration
```

* **Unit:** chunker, LOINC mapping, FHIR conversion, reference-range parsing, RRF, strict-schema
  generation, extraction retry loop (mocked OpenAI), citation verification (mocked OpenAI),
  eval metrics and a full eval run against a mocked service.
* **Integration:** the real HTTP API and SQL against Postgres + pgvector, with fake OCR and a
  deterministic fake LLM (bag-of-words embeddings). Covers upload → dedupe → list → FHIR → chat
  with the correct page citation → delete, document-scoped retrieval, and the append-only
  audit-log trigger.

## Evaluation

```bash
docker compose up -d          # the service under test
cd ai-service
python -m eval.run            # judge = gpt-4o-mini; OPENAI_API_KEY is read from ../.env
python -m eval.run --judge-model gpt-4o --fail-under 0.8   # stronger judge + CI-style gate
python -m eval.run --no-judge # retrieval/citation metrics only
python -m eval.run --scope all  # search across all documents instead of one (harder)
```

The harness uploads the three synthetic PDFs (an idempotent sha256 dedupe), asks the 17
questions in [`eval/golden_set.json`](ai-service/eval/golden_set.json) (15 answerable,
covering every page of all three documents, plus 2 unanswerable), then prints a summary table
and a per-question table and writes a JSON report to `eval/results/`.

Retrieval and generation are scored **separately**, so a bad number points at the stage to fix:

| Metric | Measures | How |
|---|---|---|
| Retrieval hit@1 / @3 / @6, MRR | Is the page holding the answer among the chunks the model saw, and how high? | Deterministic: rank of the expected (document, page) in the fused context (`/chat` with `include_context=true`) |
| Citation page hit rate | Did the answer cite the right page? | Deterministic |
| Answer correctness | Does the answer state the reference's key facts (value, unit, flag)? | LLM-as-judge, binary verdict with the rationale written first. Unanswerable questions are scored deterministically (must decline) |
| Faithfulness | Is every claim in the answer supported by the retrieved context? | LLM-as-judge at claim level: supported claims / all claims |
| Abstention accuracy | On unanswerable questions, does it say "not found"? | Deterministic |
| Latency mean / p95 | End-to-end `/chat` time | Deterministic |

Faithfulness and correctness are different failure modes. An answer can be faithful but wrong
(it quoted the wrong row), or correct but unfaithful (right by luck or from prior knowledge,
without support in the retrieved context).

## Design decisions and trade-offs

### pgvector instead of Pinecone

* **One database, one transaction.** A document, its chunks and their embeddings commit
  atomically, so there are no orphaned vectors or dual-write consistency bugs.
* **Hybrid search for free.** Full-text search (`tsvector` + GIN) sits next to the vectors, so
  hybrid retrieval is just two SQL queries with the same filters and joins.
* **Compliance surface.** PHI stays in a single datastore that is easy to encrypt (RDS + KMS),
  back up, audit and keep under a BAA. A separate SaaS vector DB is another vendor holding
  PHI-derived data.
* **Trade-off:** past tens of millions of vectors, or under heavy filtered-ANN load, a dedicated
  engine (Pinecone, or OpenSearch k-NN) scales more easily. pgvector's HNSW index is the right
  choice at this scale. The code enables iterative index scans (`hnsw.iterative_scan`,
  pgvector ≥ 0.8) so that filtering by document can't starve results.

### Hybrid retrieval + Reciprocal Rank Fusion

Embeddings handle paraphrase well ("blood sugar" ≈ "glucose") but are weak on exact tokens such
as `HbA1c`, `eGFR`, MRN-like codes and numbers. Keyword search has the opposite strengths, so
the service runs both and fuses the result lists with RRF: `score = Σ 1/(k + rank)`, `k = 60`.

* Cosine similarity and `ts_rank` are on different, uncalibrated scales, so a weighted sum of
  scores would be arbitrary. RRF uses only ranks: nothing to tune, and results that rank well in
  both lists rise to the top.
* `plainto_tsquery` ANDs every word, so a natural-language question matches almost nothing.
  The query is rewritten to OR semantics (`&` → `|`), and `ts_rank_cd` still rewards chunks
  that match more of the terms.

### Chunking strategy

* **Never crosses a page.** Every chunk maps to exactly one page, which is what makes
  page-level citations exact.
* **Packs whole lines instead of raw token windows.** Lab reports are tables, and a fixed
  window can cut `Hemoglobin 11.2 L` away from `g/dL 12.0-16.0`. Lines are packed greedily up
  to ~500 tokens, and only a single line longer than the budget gets hard-split.
* **Overlap of ~50 tokens, as whole trailing lines.** Context that straddles a chunk boundary
  (e.g. a table header) stays retrievable.
* **Real token counts.** Tokens are counted with `tiktoken` `cl100k_base`, the embedding
  model's own tokenizer. Tests inject a word tokenizer so the arithmetic in assertions is
  obvious.

### Structured outputs + validation retry

* The JSON Schema sent to OpenAI is generated from the Pydantic model and converted to the
  strict dialect (`app/llm.py`). The API then guarantees the *shape*: types, enums, and
  required fields.
* Shape is not meaning. Pydantic validators enforce what a schema can't express: a real
  calendar date that isn't in the future, numeric strings coerced to numbers, and flags that
  don't contradict the reference range (e.g. "H" with a value below the lower limit).
* On a validation error the service retries **once**, sending back the model's previous answer
  plus the exact validation errors. A second failure doesn't block ingestion: the document is
  still indexed for chat, and `extraction_error` records why, so nothing fails silently.
* **The LLM never produces identifiers or codes.** LOINC codes come from a curated lookup
  table, because LLMs invent plausible-looking codes, and unknown tests stay `null`. The patient
  reference is an HMAC-SHA256 pseudonym of the MRN, computed locally with a secret key.

### OCR provider abstraction

Everything downstream depends only on `OcrProvider.extract_pages(bytes, media_type) ->
[OcrPage(page, text)]`. `TesseractOcrProvider` is the local default (poppler renders one page
at a time to bound memory; `--psm 6` keeps table rows on one line). `TextractOcrProvider`
shows the AWS swap (`OCR_PROVIDER=textract`). Azure Document Intelligence or a "use the PDF
text layer, OCR only scanned pages" strategy would plug in the same way.

### LLM-as-judge: useful, with known limitations

Judges are models too: they can be lenient, favour longer answers, miss small numeric errors
(11.2 vs 12.1), and shift with the judge model and prompt wording. They also cost money and
add nondeterminism to CI. The harness mitigates this:

* Everything that *can* be checked deterministically is (page hits, ranks, abstention), and
  the judge only gets what genuinely needs language understanding.
* Binary verdicts instead of 1-10 scores, temperature 0, and structured output with the
  rationale generated *before* the verdict.
* Faithfulness is judged per atomic claim, not as one holistic score.
* The judge model is configurable, and it should be stronger than the model under test
  (`--judge-model gpt-4o`).
* 17 questions are enough to catch regressions, not to make statistically strong claims.
  Production would grow the set from real (de-identified) clinician questions, calibrate the
  judge against human labels, track trends over time, and gate deploys on them (`--fail-under`).

### Grounded answers with verified citations

The chat model must return `{found, answer, citations: [{source, quote}]}`. Citations to source
numbers that were never provided are dropped. Each quote is checked to appear verbatim in the
cited chunk (`quote_verified`). If no valid citation survives, the service answers "not found"
rather than return an unsupported answer: **no citation, no answer.**

## What I'd do for production

*(Expanded in later phases.)* BAA-covered LLM endpoint (Azure OpenAI / AWS Bedrock), async
ingestion via a queue (S3 → SQS → worker) instead of synchronous OCR in the request, schema
migrations (Alembic), a terminology service for LOINC, US Core profile validation of FHIR
output, and continuous evaluation in CI.
