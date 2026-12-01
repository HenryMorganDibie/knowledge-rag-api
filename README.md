# Probative

**The provenance layer for AI answers.** Probative ingests, indexes, retrieves, reconciles and verifies knowledge from
many kinds of source (uploaded documents, structured records pushed from systems of record, live web pages fetched and
snapshotted on demand, and connected systems such as SharePoint or Confluence) while preserving where every passage came
from. Answers carry a verified citation on every sentence and a signed receipt that pins the exact source revisions used;
when two sources disagree, a fixed precedence decides and the receipt records why; when a source changes, the answers it
broke are flagged.

Built for regulated organisations first (fintechs, insurers, payment institutions), and the same engine serves law firms
(matter-scoped knowledge, iManage and NetDocuments), schools (handbooks, accreditation evidence, Canvas) and any team
putting AI answers in front of customers or agents.

---

## Why it is different

| | Typical RAG API | Probative |
|---|---|---|
| Citations | A list of sources at the end | A citation after every sentence, each one **verified** against its source; unsupported sentences are removed |
| When evidence is missing | Answers anyway | **Abstains**, and receipts the abstention |
| Audit trail | Logs, maybe | **Ed25519-signed receipt** per answer: query and answer hashes, verdicts, caller, ACL groups, and the content hash of every cited passage, verifiable offline |
| Documents change | Old answers silently go out of date | **Drift detection** per passage: only answers whose cited passage changed are marked stale, with a signed webhook |
| Where knowledge comes from | Files you upload | **Any source**: documents, structured records (field-level citations), live web pages, connectors; each registered with authority, jurisdiction and licence |
| Sources disagree | Both get cited | **Reconciliation** by precedence (supersedes, authority, effective date, recency); the losing passage is set aside and the rule is signed into the receipt |
| Conflicting policies | Invisible | **Contradiction detection** across documents (numbers, deadlines, negation) |
| Agents | Raw API keys | **MCP server**; agents act with end-user tokens and see only what that user may see |
| Independent proof | None | Receipts batched into Merkle roots and **anchored on Solana** |
| Selling knowledge | Not possible | **x402 paid endpoints**: agents buy single verified answers in USDC, charged only when an answer is given |

## Product surfaces

| Surface | For | Where |
|---|---|---|
| **Console** | Compliance teams: ask, upload and revise documents, audit receipts, act on drift, manage connectors, webhooks, keys, team and billing | web app, sign in by email link or with a workspace key |
| **API** | Your systems: support tools, intranets, GRC platforms | `/v1/*`, Swagger at `/docs` |
| **MCP** | AI agents acting for a specific employee | `POST /mcp` |
| **SDKs** | Developers (Python, TypeScript), including offline receipt verification | `sdk/` |
| **Sandbox** | Prospects: try Probative on fictional sample libraries, no account needed | web app (Sandbox section), `/sandbox/*` |

| | URL |
|---|---|
| Web app (landing, console and sandbox) | https://probative.vercel.app |
| API, Swagger UI, ReDoc | https://probative-api.vercel.app · `/docs` · `/redoc` |

Anyone can create a workspace from the website (**Start free**): an emailed link creates the workspace on the free
Developer plan and shows its first API key once. People sign in to the console by email link; servers and agents use
API keys (`prb_...`) or short-lived user tokens. The platform operator can also create workspaces with
`POST /v1/admin/tenants`. In the sandbox, ask *"How quickly do we acknowledge a
complaint?"*, open **Verification & receipt**, then **Simulate a policy change** to watch the receipt go stale.

![Probative landing page: the provenance layer for AI answers](docs/images/probative-landing-hero.png)

![Multi-source provenance and reconciliation](docs/images/probative-landing-sources.png)

![The product: claim verification, signed receipts, drift detection, contradiction scans](docs/images/probative-landing-features.png)

![The console's drift view after a policy revision invalidated an earlier answer](docs/images/probative-console-drift.png)

![A verified answer, its signed receipt, and the drift simulation](docs/images/probative-receipt-drift.png)

---

## Architecture

```
  Sources                     Ingestion                         Storage (PostgreSQL + pgvector)
  SharePoint, Confluence,     parse PDF/DOCX/MD/HTML            tenants, api_keys
  Drive, Box, Notion,   ───▶  (headings, tables, pages)   ───▶  document_sources / revisions / chunks
  Canvas, iManage,            fingerprint, chunk, embed         answer_receipts + receipt_citations
  NetDocuments, Federal       atomic publish + passage diff     drift_events, webhook outbox
  Register, RSS, uploads      ──▶ drift hook (same txn)         row-level security on every tenant table
                                                                          │
  Answers                                                                 ▼
  retrieve (vector + full text, RRF, ACL, tenant) ─▶ answer (OpenAI | Anthropic | extractive)
  ─▶ verify each claim ─▶ strict/annotate policy ─▶ signed receipt ─▶ Merkle batch ─▶ Solana memo

  Surfaces: REST /v1 · MCP /mcp · Python and TypeScript SDKs · webhooks · x402 /v1/paid
```

## Quickstart

```bash
git clone https://github.com/HenryMorganDibie/knowledge-rag-api.git && cd knowledge-rag-api
cp .env.example .env            # set SECRET_KEY and SERVICE_API_KEY
docker-compose up db -d         # PostgreSQL 16 + pgvector
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
EMBEDDING_PROVIDER=local LLM_PROVIDER=extractive RERANKER_ENABLED=false uvicorn api.main:app --reload
```

`EMBEDDING_PROVIDER=local LLM_PROVIDER=extractive` runs fully offline with no API keys. Use `openai` or `anthropic` for
neural embeddings and generated answers.

```bash
# 1. Onboard a tenant (platform key). The response contains its first prb_ API key, shown once.
curl -s -X POST localhost:8000/v1/admin/tenants -H "X-API-Key: $SERVICE_API_KEY" \
  -H 'Content-Type: application/json' -d '{"slug": "kestrel", "name": "Kestrel Payments"}'

# 2. Upload a policy (PDF, DOCX, HTML, Markdown or text). Re-uploading it creates a new revision.
curl -s -X POST localhost:8000/v1/documents/upload -H "X-API-Key: $PROBATIVE_KEY" \
  -F file=@aml-policy.pdf -F acl_groups=compliance-team

# 3. Ask. The response carries the verified answer, per-claim verdicts and a signed receipt.
curl -s -X POST localhost:8000/v1/ask -H "X-API-Key: $PROBATIVE_KEY" -H 'Content-Type: application/json' \
  -d '{"query": "When must a suspicious activity report be filed?", "acl_groups": ["compliance-team"]}'
```

```python
from probative import Probative, verify_receipt_offline     # sdk/python
w = Probative("http://localhost:8000", api_key=PROBATIVE_KEY)
answer = w.ask("When must a suspicious activity report be filed?", acl_groups=["compliance-team"])
assert verify_receipt_offline(answer["receipt"], w.public_keys())   # no server trust required
```

---

## API

Full contracts at `/docs`. Authentication: `X-API-Key: prb_...` or `Authorization: Bearer <key or user token>`.

| Area | Endpoints | Scope |
|---|---|---|
| Answers | `POST /v1/ask`, `POST /v1/retrieve` (filters: `sources`, `as_of`; ask also `reconcile`, `refresh_live`) | query |
| Sources and provenance | `POST/GET /v1/sources`, `GET/PATCH /v1/sources/{key}`, `GET /v1/sources/{key}/documents`, `POST /v1/sources/{key}/records`, `POST /v1/sources/{key}/refresh`, `GET /v1/receipts/{id}/lineage`, `GET /v1/evidence/{chunk_id}` | ingest / receipts / query |
| Accounts and team | public: `POST /v1/signup`, `POST /v1/auth/magic-link`, `POST /v1/auth/verify`; `GET /v1/auth/session`, `POST /v1/auth/switch`, `GET /v1/members`, `POST /v1/members/invite`, `PATCH/DELETE /v1/members/{user_id}` | members |
| Billing | public: `GET /v1/plans`, `POST /v1/billing/webhook` (Stripe-signed); `GET /v1/billing`, `POST /v1/billing/checkout`, `POST /v1/billing/portal` | billing |
| Documents | `POST /v1/documents` (JSON), `POST /v1/documents/upload`, `GET /v1/documents[/{id}]`, `DELETE /v1/documents/{id}` | ingest |
| Receipts | `GET /v1/receipts[/{id}]`, `POST /v1/receipts/verify`, `GET /v1/receipts/{id}/anchor`, `GET /v1/receipts/public-keys` (public) | receipts / query |
| Drift and analysis | `GET /v1/drift/events[/{id}]`, `POST /v1/drift/events/{id}/acknowledge`, `GET /v1/drift/report`, `POST /v1/analysis/contradictions`, `GET /v1/analysis/gaps` | drift |
| Webhooks | `POST/GET /v1/webhooks`, `DELETE /v1/webhooks/{id}`, `POST /v1/webhooks/{id}/test`, `GET /v1/webhooks/{id}/deliveries` | webhooks |
| Connectors | `GET /v1/connectors/types`, `POST/GET /v1/connectors`, `POST /v1/connectors/{id}/test`, `POST /v1/connectors/{id}/sync` | connectors / ingest |
| Identity | `GET/POST /v1/keys`, `DELETE /v1/keys/{id}`, `POST /v1/auth/user-tokens` | keys / query |
| Paid knowledge | `POST/GET /v1/listings`, `GET /v1/payments`; public: `GET /v1/paid`, `POST /v1/paid/{slug}/ask` | billing |
| Agents | `POST /mcp` (Model Context Protocol, Streamable HTTP) | query, drift |
| Platform | `POST /v1/admin/tenants`, `PATCH /v1/admin/tenants/{id}` (plan), `POST /v1/admin/tenants/{id}/keys`, `POST /v1/admin/scheduler/tick` | platform key |
| Public | `/sandbox/*`, `/health/*`, `GET /v1/anchors[/{id}]` | none |
| Workspace | `GET /v1/me` (who am I: workspace, credential kind, scopes) | query |

Pre-v1 paths (`/retrieve`, `/ask`, `/ingest/*`, `/feedback`, `/debug/trace`) still work; the platform key maps to the default tenant.

### Sources, provenance and reconciliation

Knowledge does not have to start as a customer-uploaded file. Register a **source** (`POST /v1/sources`) with a `kind`
(`documents`, `records`, `web`, `connector`), an `authority` from 0 to 100 (unattributed content counts as 50), and
optionally a jurisdiction, publisher and licence. Then:

- **Documents** are attributed with `source` on `POST /v1/documents` or the upload form, and may carry `effective_from`,
  `effective_to` and `supersedes` (external IDs they replace).
- **Structured records** go to `POST /v1/sources/{key}/records`: up to 500 rows per call, each with an `id` and scalar
  `fields`. Each record becomes a citable document; citations report the `matched_fields` that support the claim.
  `mode: "replace"` withdraws records missing from the batch (and makes answers that cited them stale).
- **Live web sources** list `config.urls`. Pages are fetched through the outbound guard (public hosts only, optional
  `allowed_hosts`), snapshotted as revisions with the HTTP ETag or Last-Modified as `upstream_version`, and refreshed by
  `POST /v1/sources/{key}/refresh` or, with `config.live: true`, before a question when the snapshot is older than
  `ttl_seconds` (bounded by `LIVE_REFRESH_BUDGET_SECONDS`; on timeout the last snapshot is used and the response says so).

Every revision carries a **provenance envelope** (method, retrieved_at, upstream URL and version, raw SHA-256,
transforms) and every passage a **locator** (page, section, record fields or URL). Retrieval excludes documents outside
their effective window at `as_of` (default now), which makes point-in-time questions possible.

Before an answer is written, **reconciliation** looks for conflicting statements among the retrieved passages and
applies, in order: an explicit `supersedes` link, higher authority, later effective date, then recency (only when the
retrievals are at least a day apart). Documents superseded by an in-effect document are set aside even without a detected
conflict. `reconcile: "auto"` (default) removes the losing passages, `"report"` keeps everything and reports, `"off"`
skips it. Ties are reported as unresolved rather than guessed. Receipts (payload `probative.receipt.v2`) sign each
citation's source, authority, method, retrieval time and locator, the `as_of` instant, and a text-free digest of the
reconciliation. `GET /v1/receipts/{id}/lineage` walks every citation back through revision and document to the
registered source.

### Verified answers

Every sentence must carry a `[n]` citation. Each claim is checked against the passage it cites:

- **lexical** (deterministic): content-word coverage of the best-matching cited sentence, plus hard checks that every
  number in the claim appears in the source and that negation agrees;
- **llm**: entailment judgement by the configured model, with the deterministic number check applied on top, so a model
  can never approve a claim whose number is not in the source.

`verification: "strict"` (default) removes unsupported or uncited claims and abstains if none survive. `"annotate"` keeps
and labels them for review workflows.

### Receipts

```json
{"v": "probative.receipt.v1", "receipt_id": "rcpt_...", "tenant_id": "...", "issued_at": "2026-11-30T12:00:00.000Z",
 "query_sha256": "...", "answer_sha256": "...",
 "verification": {"status": "verified", "mode": "strict", "verifier": "lexical", "claims_total": 2, "claims_supported": 2},
 "model": "anthropic:claude-sonnet-5-5",
 "principal": {"kind": "user_token", "subject_ref": "<pseudonymous>", "acl_groups": ["compliance-team"]},
 "citations": [{"index": 1, "external_id": "aml-policy", "revision_id": "...", "revision_number": 3,
                "chunk_id": "...", "content_hash": "<sha256 of the passage>"}]}
```

Signed with Ed25519 over canonical JSON (sorted keys, `(",", ":")` separators, UTF-8). Each receipt stores a snapshot
of every cited passage, so an auditor sees what the source said at answer time. Query and answer text are stored only when
the tenant opts in (`retain_content`); otherwise receipts hold hashes. Key rotation: `RECEIPT_PREVIOUS_PUBLIC_KEYS`.

**Anchoring.** The scheduler batches unanchored receipts into a Merkle tree (RFC 6962 domain separation) and writes
`probative:v1:<root>:<count>` to Solana in an SPL Memo transaction. `GET /v1/receipts/{id}/anchor` returns the proof; the SDKs
verify it offline.

### Drift and webhooks

The pipeline compares passage content hashes between the outgoing and incoming revision inside the publish transaction.
Receipts whose cited passage disappeared become `stale`; editing an uncited section does not. Documents deleted at the
source are withdrawn on the next sync and invalidate every receipt that cited them. Events go to webhooks through a
transactional outbox:

```
Probative-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
```

Events: `drift.detected`, `document.revised`, `document.withdrawn`, `ping`. Verify with `probative.verify_webhook(...)`
(Python) or `verifyWebhook(...)` (TypeScript).

### Agents (MCP)

`POST /mcp` speaks MCP over Streamable HTTP. Tools: `ask_with_receipt`, `search_knowledge`, `get_receipt`,
`check_receipt_currency`, `list_drift_events`, `find_contradictions`, filtered by the credential's scopes. Give agents an
end-user token (`POST /v1/auth/user-tokens`) so they inherit exactly that person's access. Example client configuration:

```json
{"mcpServers": {"probative": {"type": "http", "url": "https://api.example.com/mcp",
                            "headers": {"Authorization": "Bearer <user token>"}}}}
```

### Paid knowledge (x402)

A publisher lists a collection with a USDC price and payout address. An agent calling `POST /v1/paid/{slug}/ask` gets
`402 Payment Required` with x402 payment requirements, pays, and retries with `X-PAYMENT`. Probative verifies the payment
with the configured facilitator, answers, settles, and returns the answer, its signed receipt and `X-PAYMENT-RESPONSE`.
No settlement, no answer; abstentions are never charged. Probative holds no keys or funds.

---

## Connectors

| Connector | Category | Auth | Status |
|---|---|---|---|
| SharePoint (Microsoft Graph) | file storage | app registration | carried over from v1, tested against documented responses; ACL fetch fails closed |
| Document360 | knowledge base | API token | carried over from v1, tested against documented responses |
| Confluence Cloud | knowledge base | email + API token | tested against documented responses |
| Notion | knowledge base | integration token | tested against documented responses |
| Google Drive | file storage | service account (JWT grant) | tested against documented responses |
| Box | file storage | client credentials grant | tested against documented responses |
| Canvas LMS | education | access token | tested against documented responses |
| US Federal Register | regulatory | none (public API) | tested against documented responses |
| RSS / Atom | regulatory | none | tested; DTDs refused |
| iManage Work | legal | OAuth password grant | **preview**: validate in a customer sandbox |
| NetDocuments | legal | OAuth client credentials | **preview**: validate in a customer sandbox |

Credentials are encrypted at rest (Fernet) and never returned. Tenant-supplied hosts must be public HTTPS; every request
and redirect hop is re-checked against private, loopback and link-local ranges.

## Security model

- **Tenant isolation**: every query filters on `tenant_id`, and Postgres row-level security enforces the same boundary
  (tested by querying as the app role with no `WHERE` clause and seeing zero rows). Connect as a non-superuser role.
- **Access control** fails closed: anonymous callers see public documents only; user tokens carry signed groups that
  request bodies cannot widen; server keys may assert groups for users they have authenticated.
- **Keys**: `prb_` keys stored as SHA-256 hashes, scoped, revocable; keys cannot mint keys with scopes they lack.
- **Secrets**: `SECRET_KEY` derives user-token and default receipt keys; in production a default secret is refused for
  user tokens and never used to derive a receipt key.
- **SSRF**: webhook and connector URLs are restricted to public HTTPS hosts; redirects are not followed for webhooks.
- **Abuse limits**: per-credential and per-IP rate limits, body size and time limits, opaque 500s with request IDs.
- **Privacy**: request logs carry method, path, status and latency only; receipts keep hashes unless content retention is on.

## Quality

`python -m evals.run demo` (offline, against the sandbox libraries) or `python -m evals.run live --url ... --key ...` with your own golden set.
Current results on the bundled corpus (24 questions, including unanswerable and ACL-protected ones):

| recall@5 | MRR | answer accuracy | citation precision | correct abstention | false abstention |
|---|---|---|---|---|---|
| 1.00 | 0.94 | 1.00 | 0.95 | 1.00 | 0.00 |

A unit test fails the build if these regress.

## Configuration

See `.env.example`. The most important settings:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL with pgvector (asyncpg URL), as a non-superuser role |
| `SECRET_KEY`, `RECEIPT_SIGNING_KEY` | Token and receipt keys (set both in production; the receipt key is a base64 32-byte seed) |
| `SERVICE_API_KEY` | Platform admin key |
| `EMBEDDING_PROVIDER`, `LLM_PROVIDER` | `openai`/`gemini`/`local`; `gemini`/`groq`/`openai`/`anthropic`/`extractive` |
| `GEMINI_MODEL` | `auto` (default) picks the newest stable Flash model from Google's live list, then Flash-Lite; or pin a model name |
| `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_FALLBACK_MODELS` | Groq models (default `openai/gpt-oss-120b`, then `qwen/qwen3.8-27b`, `openai/gpt-oss-20b`) |
| `LLM_FALLBACK_PROVIDERS` | Providers tried when the primary fails, e.g. `groq`; extractive answers remain the last resort |
| `VERIFIER`, `VERIFICATION_MODE` | `auto`/`lexical`/`llm`; `strict`/`annotate` |
| `SCHEDULER_ENABLED` or cron on `POST /v1/admin/scheduler/tick` | Connector syncs, webhook retries, anchoring |
| `ANCHORING_ENABLED`, `SOLANA_RPC_URL`, `SOLANA_NETWORK`, `SOLANA_ANCHOR_KEYPAIR` | On-chain anchoring |
| `X402_FACILITATOR_URL`, `X402_FEE_PAYER` | Paid knowledge endpoints |
| `SECRETS_ENCRYPTION_KEY` | Fernet key for stored credentials (defaults to one derived from `SECRET_KEY`) |
| `APP_URL`, `EMAIL_PROVIDER`, `SENDBYTE_API_KEY` or `RESEND_API_KEY`, `EMAIL_FROM`, `SIGNUP_ENABLED` | Self-serve sign-up and email sign-in links via SendByte or Resend (`EMAIL_FROM` must be on a verified sending domain; without a provider key, sign-up returns 503 in production and in development the link is returned as `dev_link`) |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_STARTER_OVERAGE`, `STRIPE_PRICE_PRO`, `STRIPE_PRICE_PRO_OVERAGE`, `STRIPE_METER_EVENT_NAME` | Plans and billing (see below) |
| `BILLING_ENFORCE_LIMITS` | Enforce plan allowances and limits (default on) |

## Plans and billing

| Plan | Price | Verified answers | Beyond the allowance | Limits |
|---|---|---|---|---|
| Developer | Free | 1,000 / month | paused (HTTP 402) | 1 connector, 3 members, no webhooks |
| Starter | $29 / month | 5,000 / month | $0.008 per answer | 3 connectors, 5 members, webhooks |
| Pro | $99 / month | 25,000 / month | $0.005 per answer | 10 connectors, 20 members, anchoring |
| Enterprise | custom | contract | contract | private deployment, set with `PATCH /v1/admin/tenants/{id}` |

Only verified answers are billed; abstentions, retrieval, ingestion and receipt verification are free. Each verified
answer writes a usage event keyed by its receipt ID, and paying workspaces report it to Stripe as a billing meter event
with that receipt ID as the idempotency `identifier` (inline after the answer, and retried by the scheduler).

Stripe setup, once: create a billing meter named `probative_verified_answers` (sum of `value`, customer mapped from
`stripe_customer_id`); for each paid plan create a recurring flat price and a metered price on that meter with graduated
tiers (Starter: first 5,000 at $0, then $0.008; Pro: first 25,000 at $0, then $0.005); add a webhook endpoint at
`https://<api>/v1/billing/webhook` for `checkout.session.completed`, `customer.subscription.created`,
`customer.subscription.updated`, `customer.subscription.deleted` and `invoice.payment_failed`; enable the customer
portal. Then set the `STRIPE_*` variables.

## Production deployment

| Piece | Where | Notes |
|---|---|---|
| API | Vercel project `knowledge-rag-api` (Python, `iad1`), served at `probative-api.vercel.app` | Deploys from `master` |
| Web app | Vercel project `probative` (Vite, Tailwind, Framer Motion) | `VITE_API_BASE_URL` points at the API |
| Database | Supabase project `warrant` (`us-east-1`) | Session pooler (`aws-2-us-east-1.pooler.supabase.com:5432`), role `warrant_app` (no superuser, no RLS bypass), tables in the private schema `warrant` (not exposed by Supabase's REST API) |
| Models | Gemini (`GEMINI_MODEL` with fallbacks), `gemini-embedding-001` at 1536 dimensions | Falls back to extractive answers if Gemini is unavailable |
| Scheduler | Vercel Cron, daily `GET /v1/admin/scheduler/tick` with `CRON_SECRET` | Connector syncs, webhook retries, anchoring |

Secrets (`SECRET_KEY`, `RECEIPT_SIGNING_KEY`, `SERVICE_API_KEY`, `CRON_SECRET`, `GEMINI_API_KEY`, `DATABASE_URL`) are
encrypted Vercel environment variables. Do not change `SECRET_KEY` once workspaces exist: stored connector credentials and
webhook secrets are encrypted with a key derived from it. To rotate the receipt key, publish the old public key in
`RECEIPT_PREVIOUS_PUBLIC_KEYS` first. `POST /v1/admin/migrate` (platform key) applies schema upgrades explicitly.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                                         # unit tests, no services needed
TEST_DATABASE_URL=postgresql+asyncpg://postgres:pw@localhost:5432/warrant_test pytest tests/integration
cd sdk/typescript && npm test                                  # TypeScript SDK
cd web && npm ci && npm run lint && npm run typecheck && npm run build   # VITE_API_BASE_URL=<api url>
```

The integration suite rebuilds the schema per test and runs the app as an ordinary role, so row-level security is exercised.
Cross-language tests prove both SDKs canonicalise and verify receipts byte for byte like the server.

## What is verified against real systems, and what is not yet

- Verified locally: PostgreSQL 16 + pgvector (tenancy, RLS, receipts, drift, connectors lifecycle, anchoring and payment
  flows), the Solana transaction wire format (against the reference `solders` implementation), MCP protocol handling, SDKs.
- Verified against mocks only: third-party connector APIs, the Solana RPC (devnet submission not yet exercised from CI),
  the x402 facilitator, OpenAI and Anthropic calls. iManage and NetDocuments are marked preview for this reason.
- Not built yet: usage metering and billing for the Probative API itself, SSO/SAML for an admin console, per-document
  permission sync beyond SharePoint groups, OCR for scanned PDFs.

## Project layout

```
api/            FastAPI app, middleware, routes (v1/, mcp.py, sandbox in demo.py, legacy)
core/           config, database (RLS), models, auth, secretbox, netguard, text utilities
ingestion/      parsers, chunker, embedder, pipeline, sync runner, connectors/
retrieval/      hybrid retriever (vector + full text, RRF, ACL, tenant)
orchestrator/   answer engine and extractive composer
verification/   claim verifier
receipts/       signing, Merkle trees, receipt service
drift/          drift detection hook, webhook outbox and delivery
analysis/       contradictions, coverage gaps
anchoring/      Solana memo client and anchoring service
payments/       x402
providers/      LLM and embedding providers
scheduler.py    syncs, webhook retries, anchoring
sdk/            Python and TypeScript SDKs
evals/          evaluation harness and golden sets
demo/           sandbox engine and fictional sample libraries
web/            web app: console and sandbox (Vite + React)
```

## License

MIT
