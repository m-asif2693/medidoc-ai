# MediDoc AI: a HIPAA-aware medical document assistant

> **Portfolio project. Synthetic data only.** Every document in `sample-data/` is fictional
> and stamped *SYNTHETIC — NOT REAL PATIENT DATA*. Never upload real patient information.

A clinician uploads a lab report or discharge summary (PDF or image). MediDoc OCRs it page by
page, uses an LLM with **Structured Outputs** to extract lab results into validated Pydantic
models, maps tests to **LOINC** codes, stores everything in **PostgreSQL + pgvector**, exports
results as **FHIR R4 Observations**, and answers natural-language questions with **hybrid
retrieval (vector + full-text, fused with RRF)** and **page-level, verified citations**.
The LLM runs on **Groq** (`openai/gpt-oss-120b`, via its OpenAI-compatible API; OpenAI and
Azure OpenAI are one setting away), and **embeddings are computed locally** (bge-small on
ONNX Runtime), so document text is never sent out to be indexed.

| Phase | Scope | Status |
|---|---|---|
| 1 | Core AI service: OCR, structured extraction, chunking, hybrid RAG, FHIR export, tests | ✅ |
| 2 | Synthetic sample PDFs + evaluation harness (hit rate, correctness, faithfulness) | ✅ |
| 3 | HIPAA-style safeguards: PHI redaction, audit logging, secrets | ✅ |
| 4 | Node/TypeScript gateway: JWT, RBAC, audit, rate limiting, SMART on FHIR OAuth2 | ✅ |
| 5 | Next.js dashboard | ✅ |
| 6 | Docker, GitHub Actions CI, Terraform (AWS) | ✅ |

### How each part maps to the role

| Skill | Where | Highlights |
|---|---|---|
| **LLM / RAG** | [`retrieval.py`](ai-service/app/retrieval.py), [`chat.py`](ai-service/app/chat.py), [`repository.py`](ai-service/app/repository.py) | Hybrid pgvector HNSW + Postgres FTS fused with RRF; grounded answers; citations verified against the source; "no citation, no answer" |
| **Structured outputs** | [`llm.py`](ai-service/app/llm.py), [`extraction.py`](ai-service/app/extraction.py), [`models.py`](ai-service/app/models.py) | Strict JSON Schema generated from Pydantic; semantic validators; one retry with the validation errors fed back |
| **Evaluation** | [`eval/`](ai-service/eval) | Golden set; retrieval hit@k/MRR scored separately from generation; LLM-as-judge correctness + claim-level faithfulness; abstention; CI gate |
| **OCR / document AI** | [`ocr/`](ai-service/app/ocr), [`chunking.py`](ai-service/app/chunking.py) | `OcrProvider` interface (Tesseract, Textract); page-preserving pipeline; table-aware chunking |
| **FastAPI / Python** | [`ai-service/app`](ai-service/app) | DI container, typed schemas, error mapping, threadpool for blocking work, a single transaction per ingest |
| **Node / TypeScript** | [`gateway/src`](gateway/src) | Express 5; JWT (jose); RBAC; zod validation; rate limits; streaming proxy |
| **Next.js** | [`web/`](web) | App Router dashboard: upload with progress, lab table, FHIR viewer, chat with citations, audit log |
| **OAuth 2.0** | [`gateway/src/smart.ts`](gateway/src/smart.ts) | SMART on FHIR authorization code + PKCE, single-use state, backend-for-frontend token handling |
| **FHIR / LOINC** | [`fhir.py`](ai-service/app/fhir.py), [`loinc.py`](ai-service/app/loinc.py) | R4 Bundle of Observations: LOINC coding, UCUM `valueQuantity`, referenceRange, interpretation; conditional creates to an EHR |
| **HIPAA** | [`phi.py`](ai-service/app/phi.py), [`audit.py`](ai-service/app/audit.py), [`identifiers.py`](ai-service/app/identifiers.py) | PHI redaction before the LLM and in logs; append-only, fail-closed audit trail; HMAC pseudonyms; secrets from env only |
| **Docker** | [`docker-compose.yml`](docker-compose.yml), `*/Dockerfile` | 4 services with health checks; non-root, multi-stage images; least-privilege env per service |
| **CI/CD** | [`.github/workflows`](.github/workflows) | ruff + pytest against a real pgvector service container; Node lint/typecheck/test/build; Terraform validate; image builds; manual eval workflow |
| **Terraform** | [`infra/terraform`](infra/terraform) | VPC with isolated data tier, encrypted RDS, KMS S3, ECS Fargate behind an ALB, Secrets Manager, CloudWatch |

### Repository layout

```
ai-service/   FastAPI: OCR, extraction, chunking, hybrid RAG, FHIR, PHI redaction, audit; eval/ harness
gateway/      Node 20 + TS + Express: JWT auth, RBAC, audit, rate limiting, proxy, SMART on FHIR
web/          Next.js 16 dashboard (talks only to the gateway)
db/init.sql   schema: documents, chunks (HNSW + GIN), append-only audit_logs
infra/        Terraform for AWS (validated in CI, never applied)
sample-data/  3 synthetic multi-page reports + their generator
.github/      CI (all components) and the manual eval workflow
```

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
    ai --> llm[LLM: Groq gpt-oss-120b<br/>or OpenAI / Azure OpenAI]
    ai --> emb[Local embeddings<br/>bge-small ONNX, in-process]
    gw -. OAuth2 + PKCE .-> ehr[SMART on FHIR<br/>EHR sandbox]
```

### Ingestion: `POST /documents`

```mermaid
sequenceDiagram
    participant C as Client
    participant A as AI service
    participant O as OCR (Tesseract)
    participant L as LLM (Groq)
    participant D as Postgres
    C->>A: upload PDF/PNG/JPEG
    A->>A: size limit, magic-byte type check, sha256 dedupe
    A->>O: rasterise + OCR page by page (400 DPI)
    O-->>A: [(page 1, text), (page 2, text), ...]
    A->>A: PHI redaction; MRN -> HMAC pseudonym (local, never the LLM)<br/>page-aware chunking (~300 tokens, 50 overlap)
    par concurrently
        A->>A: embeddings: local bge-small ONNX (batched)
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

Requires Docker Desktop and a Groq API key (free at console.groq.com).

```bash
cp .env.example .env          # set GROQ_API_KEY and replace the placeholder secrets
docker compose up --build     # db, ai-service, gateway, web (all with health checks)
```

| URL | What |
|---|---|
| http://localhost:3000 | **Web dashboard.** Sign in as `clinician@medidoc.test` or `admin@medidoc.test` (passwords in `.env`) |
| http://localhost:4000 | Gateway API (JWT) |
| http://localhost:8000/docs | AI service Swagger. Click **Authorize** and paste `INTERNAL_API_TOKEN` from `.env` |

**Demo script**

1. Sign in as the clinician. On **Documents**, drag in `sample-data/sample-01-cbc-cmp.pdf`.
2. Open it. You'll see the lab results table (Hemoglobin 11.2 **L**, WBC 11.8 **H**…) with LOINC
   codes. Click **View FHIR JSON**.
3. Ask *"What was the hemoglobin value?"*. Expected: **11.2 g/dL, flagged low (reference
   12.0–16.0)**, citing `sample-01-cbc-cmp.pdf · p. 1`. Click the citation to see the
   verified quote.
4. Ask *"What was the vitamin D level?"*. Expected: *not found*, with no citations and no
   hallucination.
5. Sign in as the admin and open **Audit log**. You'll see every login, upload, view, FHIR
   export and question, plus the clinician's earlier denied attempts if you tried `/audit-logs`.

Directly against the AI service (bypassing the gateway):

```bash
source .env   # or set INTERNAL_API_TOKEN by hand
curl -H "X-Internal-Token: $INTERNAL_API_TOKEN" -F "file=@sample-data/sample-01-cbc-cmp.pdf" http://localhost:8000/documents
curl -H "X-Internal-Token: $INTERNAL_API_TOKEN" -H "Content-Type: application/json" \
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

## Tests and verification

```bash
cd ai-service && pytest           # 171 unit tests (OpenAI mocked) + 8 integration tests if TEST_DATABASE_URL is set
cd gateway && npm test            # 41 tests (vitest + supertest)
cd web && npm run lint && npm run typecheck && npm run build
cd infra/terraform && terraform init -backend=false && terraform validate
```

| Layer | How it is verified |
|---|---|
| AI service logic | 171 unit tests: chunking, LOINC, FHIR, RRF, strict schemas, extraction retry, citation checks, PHI redaction, eval metrics |
| AI service + SQL | 8 integration tests on real PostgreSQL + pgvector: HNSW, FTS, RRF, transactions, audit trigger, internal token, no PHI to the LLM. CI runs them against `pgvector/pgvector:pg16`. |
| Gateway | 41 tests: auth (forged, expired and `alg:none` tokens), rate limits, RBAC matrix, streaming proxy, validation, CORS/helmet, PKCE RFC vector, the full SMART flow against a mocked EHR |
| Full stack | Built gateway → AI service → Postgres/pgvector, end to end: login, multipart upload, list, detail, FHIR, chat with page citation, RBAC denial, merged audit trail, CORS preflight, all web pages served |
| Infrastructure | `terraform fmt -check` + `validate` (0 errors, 0 warnings); compose and workflow YAML parsed |
| Docker stack | All 4 images built, all services healthy. Via the gateway: login, RBAC 403, a multipart upload that runs **real Tesseract OCR** and reaches the LLM provider, a failed upload still audited, the internal-token 401 |
| Real OCR accuracy | 35 ground-truth lab values across the 3 PDFs, measured inside the image (see below) |

**What real OCR taught us.** Running Tesseract on the synthetic PDFs, instead of trusting the
text layer, exposed failure modes that the unit tests (built on clean text) could not:

| Finding | Impact | Fix |
|---|---|---|
| Name OCR'd as `J ordan A. Sample` | 🔴 the capitalised-word regex redacted only `J`, so the rest of the name would have reached the LLM | Name values end at column gaps or the next label, not at a capitalisation change |
| E-mail OCR'd as `jordan.sample@ example.com` | 🔴 the strict e-mail regex missed it | Tolerate OCR spaces, plus label backstops for e-mail and phone |
| MRN OCR'd as `SY N-200871` (400 DPI) | 🔴 neither redacted nor pseudonymised | Identifier values allow OCR-split chunks; spaces removed before HMAC |
| `Creatinine 1.3` → `13` at 300 DPI | 🔴 a 10× value error that is consistent with its H flag, so validation can't catch it | Default **400 DPI**: 34/35 values exact vs 34/35 at 300, but the only miss left is benign |
| `34.1` → `34,1`; `4,0-11.0`; `A1c` → `Alc`; `x10^3` → `x10*3`, `x1073` | 🟠 wrong numbers or ranges, missing LOINC/UCUM codes | Decimal-comma handling, OCR-confusion aliases, power-of-ten unit normalisation |

Each of these is now a regression test built from the verbatim OCR output. After the fixes,
zero identifiers leak across all three documents, and all three MRNs are found. The lesson for
production: measure OCR against ground truth, and treat redaction as something to *test on
real OCR*, not on clean text.

**Still not verified:** real OpenAI calls (no API key on the build machine), i.e. extraction
quality and answer quality. With a key in `.env`, `docker compose up` plus `python -m
eval.run` covers that, and the `Eval` GitHub workflow does the same in CI.

## Evaluation

```bash
docker compose up -d          # the service under test
cd ai-service
python -m eval.run            # judge = gpt-oss-120b on Groq; GROQ_API_KEY is read from ../.env
python -m eval.run --fail-under 0.8   # CI-style gate on answer correctness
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

## API gateway (Node 20 + TypeScript + Express)

The only public entry point (`:4000`). The AI service is internal: it rejects any request
without the gateway's `X-Internal-Token`, which is what makes the forwarded identity
trustworthy. In AWS a security group also allows traffic only from the gateway.

```bash
cd gateway && npm install
npm run dev            # tsx watch, reads ../.env
npm test               # 41 tests (vitest + supertest), AI service and EHR mocked
npm run lint && npm run typecheck && npm run build
```

```bash
# log in as a seeded demo user (passwords come from .env)
TOKEN=$(curl -s localhost:4000/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"clinician@medidoc.test","password":"clinician-demo-pass"}' | jq -r .token)
curl -H "Authorization: Bearer $TOKEN" -F "file=@sample-data/sample-01-cbc-cmp.pdf" localhost:4000/documents
curl -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question":"What was the hemoglobin value?"}' localhost:4000/chat
```

| Method | Path | Permission | Notes |
|---|---|---|---|
| `POST` | `/auth/login` | public | scrypt verification, 1 h HS256 JWT, 10 attempts / 15 min / IP |
| `GET` | `/auth/me` | any user | user + permission list (the UI uses it to show/hide features) |
| `POST` | `/documents` | `documents:upload` | multipart **streamed** to the AI service (never buffered/parsed), size limit |
| `GET` | `/documents`, `/documents/:id`, `/documents/:id/fhir` | `documents:read` | zod-validated params |
| `DELETE` | `/documents/:id` | `documents:delete` (admin) | |
| `POST` | `/chat` | `chat:query` | strict zod body; 20 / min / user; `include_context` needs `chat:debug` (admin) |
| `GET` | `/audit-logs` | `audit:read` (admin) | filter by user/action/time, paged; reading it is itself audited |
| `GET` | `/fhir/launch` | `ehr:connect` | SMART on FHIR authorization URL (PKCE) |
| `GET` | `/fhir/callback` | public (bound by `state`) | code → token exchange, server-side session |
| `GET` / `DELETE` | `/fhir/session` | `ehr:connect` | EHR connection status / disconnect |
| `GET` | `/fhir/patient` | `ehr:connect` | read the in-context Patient from the EHR |
| `POST` | `/fhir/observations` | `ehr:connect` | write a document's lab results to the EHR |
| `GET` | `/health` | public | gateway + AI service reachability |

**RBAC.** Roles map to permissions in [`src/rbac.ts`](gateway/src/rbac.ts), and routes only
ever require *permissions*. Clinicians can upload, view, chat and connect to the EHR. Admins
can do all of that, plus delete documents, read audit logs, and see raw retrieved context.

**Request pipeline.** The middleware order *is* the security model
([`src/app.ts`](gateway/src/app.ts)):

1. Request id and access log (path only, never bodies or queries)
2. `helmet` security headers, then a CORS allowlist (`WEB_ORIGIN`)
3. Global rate limit, then a 100 kB JSON body limit
4. Public routes
5. JWT verification. The algorithm, issuer, audience and expiry are pinned, so `alg:none`
   and foreign tokens are rejected, and claims are re-validated with zod.
6. Per-route permission check and zod validation
7. The handler

**Audit, divided by who can see what.** The AI service audits data access with its outcome:
uploads, views, FHIR export, chat. The gateway audits what only it sees: logins (success and
failure), rejected tokens, RBAC denials (403), rate-limit hits (429), audit-log reads, and EHR
actions. Both write to the same append-only table, with no duplicate rows. The admin view
shows the merged trail.

### SMART on FHIR (OAuth 2.0 authorization code + PKCE)

```mermaid
sequenceDiagram
    participant B as Browser (clinician)
    participant G as Gateway
    participant E as EHR auth server (launch.smarthealthit.org)
    participant F as EHR FHIR R4 API
    participant A as AI service
    B->>G: GET /fhir/launch (JWT)
    G->>F: GET /.well-known/smart-configuration
    G->>G: PKCE verifier + S256 challenge, random single-use state (10 min)
    G-->>B: { authorizeUrl }
    B->>E: authorize?response_type=code&client_id&redirect_uri&scope&state&aud&code_challenge
    E-->>B: login + patient picker, then 302 /fhir/callback?code&state
    B->>G: GET /fhir/callback?code&state
    G->>G: consume state (ties callback to the launching user)
    G->>E: POST token: code + code_verifier
    E-->>G: access_token + patient context
    G-->>B: 303 to the app (token stays server-side)
    B->>G: GET /fhir/patient (JWT)
    G->>F: GET Patient/{id} (Bearer EHR token)
    B->>G: POST /fhir/observations {document_id} (JWT)
    G->>A: GET /documents/{id}/fhir (our Bundle)
    G->>F: POST transaction Bundle: Observations re-targeted at Patient/{id},<br/>conditional create (ifNoneExist on our identifier) for idempotency
```

* **PKCE** (RFC 7636) protects a public client with no secret: an intercepted code is useless
  without the verifier. The implementation is checked against the RFC's test vector.
* **`state`** is random and single-use with a 10-minute TTL. It defends against CSRF and code
  injection, and binds the browser callback to the user who started the launch.
* **Backend-for-frontend.** The EHR access token never reaches the browser.
* **Re-targeting.** Our exports reference only the *pseudonymous* `patient_ref`. Only at
  write time, with the EHR's own patient context, do Observations get
  `subject: Patient/{id}`. Conditional creates make re-exports idempotent.
* **Status:** implemented and covered end to end (launch → callback → session → Patient read
  → Observation write) against a mocked EHR. It has **not** been exercised against the live
  sandbox in this repo's tests, since that needs an interactive browser login. Production
  would add refresh tokens, `id_token` validation (JWKS), and a shared session store (Redis)
  for multiple gateway tasks.

To try it against the sandbox: log in as the clinician, call `GET /fhir/launch`, open the
returned URL, pick a patient, and you land back on the app. Then call `GET /fhir/patient` and
`POST /fhir/observations`.

## Web dashboard (Next.js 16 App Router + TypeScript + Tailwind 4)

```bash
cd web && npm install
npm run dev            # http://localhost:3000, expects the gateway on :4000
npm run lint && npm run typecheck && npm run build
```

The browser talks **only to the gateway** (`NEXT_PUBLIC_GATEWAY_URL`, default
`http://localhost:4000`). It never contacts the AI service, the database or the EHR directly.

| Page | What it shows |
|---|---|
| `/login` | Sign in with a seeded demo account |
| `/documents` | Drag-and-drop upload with a real progress bar (XHR upload events), then a *processing* state while OCR and extraction run. Also the document list with extraction status. |
| `/documents/[id]` | Metadata (including the pseudonymous `patient_ref`) and the lab-results table: **H/L flags highlighted** (row tint plus badge), LOINC codes linked to loinc.org. **View FHIR JSON** opens a dialog with copy and download. A chat panel is scoped to the document. |
| `/chat` | Questions across all documents or a selected subset. **Clickable citations** show filename and page, expand to the supporting snippet (with a "verified" mark when the quote was found verbatim), and link to the document. |
| `/admin/audit` | Admin-only audit table: filter by user/action, paging, outcome badges (401/403 in red) |
| `/ehr` | SMART on FHIR: connect to the sandbox, view the in-context patient, write a document's lab results back as Observations |

Notes:

* **Authorization is the gateway's job.** Navigation hides features the user lacks permission
  for (from `/auth/me`), but that is UX only.
* **Token storage trade-off.** The JWT lives in `sessionStorage` (cleared when the tab closes)
  with a 1-hour expiry, and a 401 signs the user out. An httpOnly cookie would keep the token
  away from XSS, but needs same-site deployment plus CSRF protection. That is the production
  choice behind a single domain.
* **Accessibility.** Labelled inputs, visible focus rings, `aria-live` chat, progressbar roles,
  and high-contrast colour coding. Flags are also shown as text (High/Low), not colour alone.
* Security headers are set in `next.config.ts`, `poweredByHeader` is off, and a persistent
  *synthetic data only* banner is shown.
* **What was verified.** `next build`, typecheck and lint pass. An end-to-end run served every
  page from the standalone server and checked the gateway's CORS preflight for the browser's
  upload and chat calls. The UI was not exercised in a real browser in this environment.

## HIPAA-style safeguards

> "HIPAA-aware", not "HIPAA-compliant". Compliance is organisational (BAAs, risk analysis,
> policies, workforce training). What a codebase can do is implement the technical
> safeguards and make the compliant deployment straightforward. That is the goal here.

| Safeguard | Where | What it does |
|---|---|---|
| **PHI redaction for the LLM** (minimum necessary, §164.502(b)) | `app/phi.py`, `app/ingestion.py`, `/chat` | Names after labels, DOB, phone, e-mail, MRN/patient/account/accession numbers and SSN-like numbers are replaced with `[NAME]`, `[DOB]`, ... **before** text is embedded, sent for extraction, or used as chat context. User questions are redacted too. Lab values, ranges and service dates are kept, since they are the clinical content. |
| **PHI-safe logging** | `app/logging_config.py`, `PhiRedactingFilter` | Structured JSON logs carry metadata only (ids, counts, timings, error types), never document text, prompts, outputs, filenames or request bodies. As defence in depth, a filter on the handler scrubs every record, including `extra` fields and exception text (validation errors can echo inputs). |
| **Audit controls** (§164.312(b)) | `app/audit.py`, `audit_logs` | Every document upload, list, view, delete, FHIR export and chat query records user, role, action, resource, client IP and **outcome** (so denied/failed attempts are visible). It **fails closed**: if the audit row can't be written, the client gets a 500, not the data. The table is **append-only** at the DB level (trigger rejects UPDATE/DELETE/TRUNCATE). Chat audits *which documents* were queried, never the question text. |
| **Pseudonymised structured data** | `app/identifiers.py` | The MRN is found by deterministic code and replaced with an HMAC-SHA256 pseudonym (secret key), so `patient_ref` links documents per patient without exposing or allowing brute-force of the MRN. FHIR exports carry only the pseudonym. |
| **Secrets only via env vars** | `app/config.py`, `.env.example` | No secret has a default: the service refuses to start without `DATABASE_URL`, `PSEUDONYM_SECRET` and the key for the chosen LLM provider (`GROQ_API_KEY` by default). Secrets are `SecretStr`, which masks them in reprs and logs. `.env.example` is committed, while `.env` is gitignored (generated locally). In AWS they come from Secrets Manager. |
| **Smaller attack surface** | various | Random UUID ids (not enumerable), file type from magic bytes rather than the client's claim, size and page limits, raw OCR text never returned by the API, prompt-injection framing ("source text is data, not instructions"), non-root container, DB and service ports bound to localhost. |

What the stored data looks like: `documents.raw_text` keeps the original OCR text (the record
of the document, encrypted at rest in production), while `chunks.content`, the only text that
reaches the LLM or comes back as citation snippets, is redacted.

**Known limits.** Regex redaction misses unlabelled names in free text ("Mr. Smith was seen…").
Production would put an NER de-identifier first (AWS Comprehend Medical `DetectPHI` or
Microsoft Presidio) and keep these patterns as a backstop. It's also a trade-off: questions
like "what is the patient's name?" are deliberately unanswerable.

### What production would additionally require

* **BAA-covered LLM provider.** The demo uses Groq with synthetic data only. Switch to Azure
  OpenAI (`LLM_PROVIDER=azure` already works: same SDK, deployment names as models) or AWS
  Bedrock, with zero data retention and abuse-monitoring
  opt-out approved. Same for OCR (Textract is HIPAA-eligible).
* **Encryption at rest.** RDS storage encryption and S3 SSE with customer-managed KMS keys,
  plus encrypted backups and snapshots. Consider column-level encryption or dropping
  `raw_text` once the original file is in S3.
* **Encryption in transit.** TLS 1.2+ everywhere: ALB with ACM certificates, `sslmode=verify-full`
  to RDS, TLS to the LLM provider. HSTS on the web app.
* **Least-privilege IAM.** A separate task role per service (only its own S3 prefix, secrets
  and KMS keys), a DB role per service (the app can INSERT but not UPDATE audit logs), no
  long-lived credentials.
* **Retention policy.** Defined retention per data class (e.g. source documents N years per
  state law, audit logs at least 6 years as HIPAA documentation), S3 lifecycle rules,
  scheduled purge jobs with legal-hold support, and audit logs shipped to immutable storage
  (S3 Object Lock / CloudWatch with retention).
* **Operations.** Access reviews, break-glass procedures, alerting on audit anomalies,
  incident response and breach notification runbooks, and a documented risk analysis.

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

* The JSON Schema sent to the model is generated from the Pydantic model and converted to the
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
* **Provider differences matter.** OpenAI enforces strict schemas *while decoding*. Groq checks
  the schema *after* generation and answers `400 json_validate_failed` with the failed output
  attached. The service treats that exactly like a Pydantic failure: it feeds the output and
  the reason back, then retries (`app/llm.py: schema_rejection`).

### LLM provider: Groq, chosen by measurement

The LLM is reached through the OpenAI SDK, so Groq, OpenAI and Azure OpenAI differ only in
configuration (`LLM_PROVIDER`, plus the base URL and key). The Groq model was chosen by running
the real extraction and chat code on real OCR output from the three sample PDFs:

| Model (Groq) | Lab values extracted (35 ground truth) | Chat (hemoglobin / vitamin D / antibiotics) |
|---|---|---|
| `openai/gpt-oss-20b` | 15/35: 2 of 3 documents rejected as off-schema JSON | correct |
| **`openai/gpt-oss-120b`** | **35/35** exact, dates and flags correct | correct, verified citations, abstains on vitamin D |

Groq offers no embeddings API, which led to a better design: **embeddings run locally**
(`BAAI/bge-small-en-v1.5`, int8 ONNX, 384 dims, baked into the image). Document text is never
sent anywhere to be indexed, there is no per-call cost or rate limit, and the query side adds
BGE's retrieval instruction. Chunks are capped at ~300 tokens to stay under the model's
512-WordPiece window. `EMBEDDING_PROVIDER=openai` switches to `text-embedding-3-small` with
`dimensions=384` (Matryoshka), so the same `vector(384)` column works. The service also checks
at startup that the column size matches the model.

For the demo, Groq is used with **synthetic data only**. Real PHI needs a provider under a BAA
(Azure OpenAI works today via `LLM_PROVIDER=azure`).

### OCR provider abstraction

Everything downstream depends only on `OcrProvider.extract_pages(bytes, media_type) ->
[OcrPage(page, text)]`. `TesseractOcrProvider` is the local default. Poppler renders one page
at a time to bound memory, `--psm 6` keeps table rows on one line, and 400 DPI was chosen by
measurement (see *What real OCR taught us*). `TextractOcrProvider`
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

## DevOps

* **Docker.** One Dockerfile per service: multi-stage, non-root, dependency layers cached. The
  AI service image bundles Tesseract, poppler and the tokenizer, so it needs no internet at
  runtime. Next.js uses standalone output. `docker-compose.yml` runs all four services with
  health checks and `depends_on: service_healthy`. Each container gets **only its own
  secrets** (the gateway never sees the LLM API key), and ports are bound to 127.0.0.1.
* **CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)), on every push and PR:
  * ruff, plus pytest including the integration suite against a real `pgvector/pgvector:pg16`
    service container
  * gateway lint, typecheck, test and build
  * web lint, typecheck and build
  * `terraform fmt -check` and `validate`
  * `docker compose config` and a build of all images.

  [`eval.yml`](.github/workflows/eval.yml) runs the golden-set eval against the real stack on
  demand, and fails below a correctness threshold.
* **Terraform** ([`infra/terraform`](infra/terraform/README.md)): VPC with public, app and
  isolated data tiers, RDS PostgreSQL 16 (encrypted, private, TLS enforced, Multi-AZ), S3 (KMS,
  public access blocked, versioning, TLS-only, retention lifecycle), ECS Fargate behind an ALB
  (TLS 1.3 policy), Secrets Manager, CloudWatch Logs (KMS), KMS, IAM per task, VPC flow logs.
  Validated, never applied.

## What I'd do for production

**AI quality and safety**
* A BAA-covered model endpoint (Azure OpenAI is already supported via `LLM_PROVIDER=azure`;
  Bedrock as an alternative).
* An NER-based de-identifier (Comprehend Medical / Presidio) in front of the regex backstop.
* Grow the golden set from real de-identified questions, calibrate the LLM judge against
  clinician labels, and gate deploys on eval trends.
* A reranker (a cross-encoder) after RRF, and a "use the PDF text layer, OCR only scanned
  pages" path.
* Prompt-injection red-teaming of uploaded documents.

**Architecture**
* Asynchronous ingestion: S3 upload → SQS → OCR/extraction workers, with a status endpoint and
  idempotent retries, instead of OCR inside the request.
* Original files in S3 by key.
* Schema migrations (Alembic) instead of `init.sql`.
* A terminology service (full LOINC/UCUM) instead of the curated table.
* US Core profile validation of FHIR output (HAPI validator).

**Security and compliance**
* An identity provider with MFA and SSO (Cognito, Entra ID or Okta) instead of local users, and
  httpOnly session cookies behind a single domain.
* Per-patient access control (e.g. care-team relationships) on top of RBAC.
* WAF; CloudTrail plus audit logs shipped to immutable storage (S3 Object Lock).
* SMART refresh tokens and `id_token` validation, with a Redis session store.
* Penetration testing, a formal HIPAA risk analysis, and BAAs with every vendor touching PHI.

**Operations**
* OpenTelemetry tracing across web → gateway → AI service (request ids already propagate), plus
  SLO dashboards and alerting.
* Blue/green deploys from CI with image signing.
* Upgrade Node 20 (EOL since April 2026; used here as specified) to the current LTS.
