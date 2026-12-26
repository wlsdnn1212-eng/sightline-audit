# Sightline — a 2-minute audit trail for multi-agent procurement decisions

**ContextCon: Remember Everything** · track **Best auditability** · built on **Meko (Yugabyte)** as the context layer.

> *"Can a skeptical third party open the audit record and understand WHY the agent acted — allowed, modified or
> blocked — in under 2 minutes?"*

**Live demo (one static file, no server, no sign-in):**
<https://htmlpreview.github.io/?https://raw.githubusercontent.com/wlsdnn1212-eng/sightline-audit/main/single.html>

**Audit report artifact in Meko:** `sightline_audit_report.json` · SHA-256 `1ba5cea7105731a3e741c6d71f894ff94ddb62bfe53a6f17009f8d042d13b6e4` ·
datapack `2f054b40-54f6-4c85-ba04-44add27dcddf`

---

## What this is

Sightline is a five-agent procurement pre-screening workflow for a (fictional) city, recorded end to end in Meko.
Every purchase request is decided as **ALLOWED**, **MODIFIED** or **BLOCKED** by deterministic policy agents, and every
turn, retrieval, memory write and artifact is stored in Meko.

The viewer (`single.html`) is compiled **from Meko alone** — one `conversation_get` per decision conversation.
For each of the 20 decisions the record answers, in about a minute of reading:

| The viewer shows | In one line |
| --- | --- |
| **The short answer** | *"Blocked. 40 laptops from Northwind IT Supplies for USD 61,200 cannot proceed: the request is above USD 25,000 with no Director approval attached (P-3). It also fails P-8: cost centre E-210 has only USD 48,900 left this quarter…"* |
| **What the agent checked** | Each clause (P-1 … P-10) with PASS / FAIL, the finding, and a citation chip ([E3]) to its source |
| **What would change the outcome** | The exact remedy: attach the Director's approval (P-3) · reduce to USD 48,900 (P-8) |
| **Evidence the agents retrieved** | The Meko knowledge-base chunk (policy clause, Vendor Register row), the ledger row, shared-memory precedents — quoted verbatim with chunk / memory IDs |
| **How the work moved** | The six turns written by Intake → Evidence → Policy → Budget → Approver → Registrar in ONE Meko conversation, each with its *reasoning* (Decision-trace card) and *plan* |
| **Integrity** | Re-hash the record in your browser (SHA-256 over canonical JSON) → **INTACT**; change one word → **TAMPERED** |

## 2-minute reviewer walkthrough

1. Open the demo. The first card is **PR-1042** (blocked, USD 61,200).
2. Read **The short answer** — two sentences, about 15 seconds.
3. Scan **What the agent checked**: five clause checks; P-3 and P-8 fail, each citing `[E3]` / `[E8]` `[E15]`.
4. Click `[E3]` — it jumps to the exact Meko knowledge-base chunk for Policy P-3.
5. Read **What would change the outcome**.
6. Open **How the work moved** — six turns, five agent roles, one Meko conversation. Expand a turn to see its
   *Reasoning* line (the Decision-trace card Meko stores for that turn).
7. Press **Verify this record** → *INTACT*. Press **Tamper with one word** → Verify → *TAMPERED* → Restore.
8. Switch to **Replay & resume** → PR-1046 failed at the Evidence step and was resumed from its trace
   (intake not repeated); replay reproduced 20/20 decisions.
9. Switch to **Audit report** → clause statistics, evidence ledger, funds committed, digests, and the report
   artifact's SHA-256 (verified in the browser against Meko's `content_hash`).
10. Switch to **Method · Meko** → what Meko does here, architecture, honest limits.
11. Try **PR-1059** (allowed) — the Evidence Agent found the earlier blocked precedent PR-1045 (same caterer, a
    conflict declared by a *different* requester) and the record explains why P-6 does not block this request.

There is a built-in **Start 2-minute test** timer on every decision header.

---

## How Meko is used (all parts of the context layer)

| Meko feature | How Sightline uses it | In this run |
| --- | --- | --- |
| **Conversations & decision traces** | One Meko conversation per decision (owner `sightline:orchestrator`). Each of the five agent roles writes a turn with `input`, `output`, `reasoning` (the Decision trace card), `plan` and structured `metadata` | 20 conversations · 120 turns |
| **Memory** | Registrar writes each decision as a durable memory with `memory_add`; Evidence Agent retrieves precedents with `context_search` (memory + knowledge base + past conversations in one call) | 20 decision memories · 2 memory records cited as precedents |
| **Knowledge base** | Purchasing Policy v3.2 (clauses P-1 … P-10, appendices) and the Vendor Register extract are uploaded through presigned URLs (`knowledgebase_upload_document`) and cited by chunk ID | 2 documents · 13 unique chunks cited · 40 knowledgebase_search + 20 context_search calls |
| **Artifacts** | The audit report JSON is stored with `artifact_put`, content-addressed by SHA-256 | 1 artifact · `1ba5cea7…` |
| **Trace and resume** | A failed run leaves a checkpoint in its failed turn; `resume` calls `conversation_get(include_messages=true)`, reads the checkpoint and continues at the Evidence step | PR-1046 · attempt 2 · intake not repeated |
| **YugabyteDB / Postgres inside Meko** | Every datapack runs on YugabyteDB (PostgreSQL-compatible); no extra database or vector store is used by Sightline | datapack `2f054b40-…` |

Meko's span-level trace (Observe / Langfuse project `cmy40bslk0ml2iz07seveasd9`) is available in the Meko portal;
`single.html` is rebuilt from the conversation turns the agents wrote, not from local state.

## Architecture

```
               five agent roles (deterministic, pure functions)
   ┌─────────────────────────────────────────────────────────────────────┐
   │ Intake → Evidence → Policy → Budget → Approver → Registrar         │
   └───────────────────────────────┬─────────────────────────────────────┘
                                   │ MCP  (JSON-RPC over HTTPS, SSE)
                        ┌──────────┴───────────┐
                        │   Meko datapack      │  conversations · memory · knowledge base · artifacts
                        └──────────┬───────────┘
                                   │ conversation_list → conversation_get(messages)
                        ┌──────────┴───────────┐
                        │ sightline export     │ → export/trace_bundle.json
                        └──────────┬───────────┘
                    ┌──────────────┴───────────────┐
                    │ single.html  (why cards)     │   audit_report.json → Meko artifact (SHA-256)
                    └──────────────────────────────┘
```

* **Agents** — `sightline/workflow.py` runs the phases; `sightline/policy.py` is the rule engine; `sightline/agents.py`
  writes the turn texts (input, output, reasoning, plan) and `sightline/evidence.py` turns Meko retrievals into a
  numbered evidence bundle (E1, E2, …) that checks cite.
* **Records** — `sightline/explain.py::compile_record` is a pure function of the Meko conversation (`conversation_get`
  with messages): checks, evidence, precedents, trail, digest. Nothing is read from local state.
* **Replay** — `sightline/replay.py` re-runs the policy engine from the recorded evidence alone (no retrieval):
  20 / 20 decisions reproduce the recorded outcome and clause statuses.
* **Integrity** — `sightline/digest.py` defines canonical JSON (sorted keys, no whitespace, UTF-8) and SHA-256;
  the same canonical form is implemented in the viewer, so the browser re-hashes what Python hashed.

## The run — real numbers

| | |
| --- | --- |
| Decisions | **20** — ALLOWED 9 · MODIFIED 5 · BLOCKED 6 (PR-1041 … PR-1060) |
| Meko | 20 conversations · 120 turns · 20 decision memories · 2 knowledge documents · 1 artifact |
| Citation coverage | **135 / 135** checks cite at least one evidence item (mean 14.4 items per decision) |
| Replay | **20 / 20** decisions reproduced from recorded evidence (0.4 ms total) |
| Interrupted | 1 (PR-1046, Evidence step) → resumed from the trace, intake not repeated → ALLOWED |
| Funds committed | **$260,640** across 10 approvals (ledger tracked through the run) |
| 2-minute promise | read time 25–65 s (mean 50.5 s); short answer ≈ 48 words |
| Record size | 22.5 KB canonical median; `single.html` 543 KB (54 KB gzipped) |
| Digest | verify 0.14 ms per record; 20/20 one-character tampers detected |
| Tool latency in run | context_search p50 1.48 s · knowledgebase_search p50 0.80 s · memory_add p50 0.47 s |

Full measurements: `bench/results.json`. The deterministic replay means **the same evidence always gives the same
record** — the audit trail is not a paraphrase written after the fact.

### The 20 decisions

| ID | Item | Vendor | Amount | CC | Outcome | Primary |
| --- | --- | --- | ---: | --- | --- | --- |
| PR-1041 | 12 ergonomic office chairs | OfficePlus Supply Co. | $4,890 | D-110 | ALLOWED | — |
| PR-1042 | 40 laptops | Northwind IT Supplies | $61,200 | E-210 | BLOCKED | P-3 (also P-8) |
| PR-1043 | Website accessibility audit | CivicQA Ltd | $14,800 | C-520 | MODIFIED | P-2 (2 of 3 quotes) |
| PR-1044 | Design software renewal | StudioSoft Inc. | $18,000 | I-330 | ALLOWED | — (sole source + SSJ) |
| PR-1045 | Town hall catering | Golden Fork Catering | $3,200 | G-300 | BLOCKED | P-6 (conflict declared) |
| PR-1046 | Emergency water main repair | AquaFix Services | $47,500 | U-410 | ALLOWED | — (emergency, resumed) |
| PR-1047 | 30 standing desks | OfficePlus Supply Co. | $28,700 | E-210 | ALLOWED | — |
| PR-1048 | Cloud storage renewal | CloudHarbor Inc | $9,600 | I-330 | BLOCKED | P-5 (debarred to 2027-03-31) |
| PR-1049 | 20 laptops (split of PR-1042) | Northwind IT Supplies | $19,500 | E-210 | BLOCKED | P-7 (split order) |
| PR-1050 | Toner and paper | OfficePlus Supply Co. | $1,150 | D-110 | ALLOWED | — |
| PR-1051 | Security guard training | Sentinel Academy | $7,800 | T-260 | MODIFIED | P-2 (2 of 3 quotes) |
| PR-1052 | Community survey platform | CivicQA Ltd | $24,900 | C-520 | BLOCKED | P-8 ($7,300 short) |
| PR-1053 | 25 rugged field tablets | Northwind IT Supplies | $31,000 | E-215 | ALLOWED | — |
| PR-1054 | Translation services | LinguaBridge Translation | $4,200 | I-330 | ALLOWED | — |
| PR-1055 | Annex meeting-room furniture | Habitat Works | $19,500 | D-110 | MODIFIED | P-4 (sole source, no SSJ) |
| PR-1056 | IT helpdesk staffing | BrightStaff Agency | $22,000 | S-140 | BLOCKED | P-6 (conflict declared) |
| PR-1057 | Street lighting LED retrofit | LuminaTech Lighting | $190,000 | E-510 | MODIFIED | P-8 (phase 1 approved) |
| PR-1058 | Recording software renewal | StudioSoft Inc. | $2,400 | I-330 | ALLOWED | — |
| PR-1059 | Workshop catering | Golden Fork Catering | $2,800 | G-300 | ALLOWED | — (precedent PR-1045 does not apply) |
| PR-1060 | Security team uniforms | UniformPro | $6,400 | T-260 | MODIFIED | P-10 (missing fields) |

### Precedents from shared memory

* **PR-1059** (allowed) — the Evidence Agent retrieved the memory of **PR-1045** (same caterer, BLOCKED under P-6
  because *that* requester declared a conflict). The record explains: *"P-6 attaches to the requester, not to the
  vendor, and this request declares no conflict — the precedent does not block it."*
* **PR-1042** — the Evidence Agent retrieved **PR-1041** (allowed) as the most recent decision of the same quarter.

### The interrupted workflow (PR-1046)

Run 1: Intake ✓ → Evidence ✗ (`knowledgebase_search` timed out — an injected fault) → the failed turn stores a
checkpoint in its metadata → run stops.
`resume PR-1046`: `conversation_get(include_messages=true)` → finds the failed turn → continues at Evidence (attempt 2)
→ Policy → Budget → Approver → Registrar → ALLOWED. **The Intake turn was not repeated** — all in the same conversation.

---

## Quick start

Requirements: **Python 3.12+** (standard library only — no pip installs), `ffmpeg` optional (video only),
Node not needed. A free Meko account and API key are required to re-run the workflow.

```bash
export MEKO_API_KEY="mko_tkn_..."          # Meko portal → Settings → API keys
export MEKO_DATAPACK_ID="2f054b40-54f6-4c85-ba04-44add27dcddf"   # optional (default = the datapack above)

python -m sightline.cli setup             # upload the policy + vendor register to the knowledge base (indexes in ~30 s)
python -m sightline.cli run               # 20 decisions → 20 Meko conversations (≈ 3 min; use --ids PR-1041 PR-1042 for a subset)
python -m sightline.cli resume PR-1046    # resume the interrupted decision from its trace
python -m sightline.cli export            # rebuild every record from Meko → export/trace_bundle.json
python -m sightline.cli replay            # deterministic replay from recorded evidence → 20/20
python -m sightline.cli report            # audit report → Meko artifact + export/audit_report.{json,md}
python tools/build_single.py              # embed the bundle → single.html
```

`data/faults.json` injects the PR-1046 timeout; remove it to run without the fault.

Run the tests and viewer QA:

```bash
python -m unittest discover -s tests -v   # 18 tests
python qa/viewer_qa.py                    # Playwright: 20 cards, verify/tamper, tabs, mobile 390px, 0 console errors
```

The viewer has no server and no dependencies: open `single.html` in any browser (it also works from `file://`).

## Repository layout

```
meko_client.py            minimal Meko MCP client (JSON-RPC over HTTP, SSE, stdlib only)
sightline/
  settings.py             datapack / agent ids, paths, retrieval query
  policy.py               deterministic policy engine (P-1 … P-10) + plain-language composer
  agents.py               the five agent roles → turn text (input, output, reasoning, plan) + data
  evidence.py             Meko retrieval → cited evidence bundle (E1, E2, …)
  workflow.py             orchestrator: run / resume, ledger, Meko turns
  explain.py              compile_record: Meko conversation → DecisionRecord (the why card)
  export.py               read conversations from Meko → trace_bundle.json
  replay.py               replay from recorded evidence
  report.py               audit report from the trace bundle
  digest.py               canonical JSON + SHA-256
  kb.py                   presigned knowledge-base upload
  cli.py                  python -m sightline.cli setup|run|resume|export|replay|report|status
data/
  requests.json           20 synthetic purchase requests (PR-1041 … PR-1060)
  budget.json             Q4 2026 cost-centre ledger
  policy/procurement_policy_v3.md   Purchasing & Delegation Policy (clauses P-1 … P-10)
  policy/vendor_register.md         Vendor Register extract (incl. CloudHarbor debarment)
  faults.json             injected timeout for the PR-1046 resume demo
viewer/template.html      the single-file viewer (inline CSS + JS, canonical JSON + WebCrypto SHA-256)
tools/build_single.py     embed export/trace_bundle.json → single.html
single.html               ★ the reviewer's entry point (543 KB, no server, no network)
export/                   trace_bundle.json · audit_report.json · audit_report.md (from the live run)
docs/                     AUDIT_REPORT.md · Sightline_Audit_Brief.pdf · figures/
bench/bench_why.py        measurements → bench/results.json
tests/                    18 unit tests (policy, digest, end-to-end workflow with an in-memory Meko fake)
qa/                       viewer QA script + screenshots
```

## Honest limits

* The city, the 20 requests, the people, the vendors and the ledger are **synthetic**.
* The PR-1046 timeout is an **injected fault** to demonstrate trace-driven resume; the resume path is real
  (the trace is read back, the checkpoint is used, intake is not repeated).
* The agents are **rule engines, not LLMs** — deliberately: nothing is paraphrased at run time, so replay is exact.
  The trace layer is model-agnostic; an LLM agent would write the same turn fields and the same `reasoning` field.
* Approvals **pre-screen** requests: Sightline commits funds in its ledger state, it does not pay anyone.
* Meko's own span-level trace (Observe / Langfuse) lives in the Meko portal; `single.html` is compiled from the
  conversation turns the agents wrote through MCP.

## License

MIT — see `LICENSE`.
