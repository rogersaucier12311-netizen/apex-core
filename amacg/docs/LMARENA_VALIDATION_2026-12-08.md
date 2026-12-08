# LMArena workflow validation — Dec 8, 2026

- **Date:** 2026-12-08 (validation run ~18:00–18:05 UTC)
- **Validator:** WF-12 (LMArena workflow validation), Class A local researcher
- **Owner:** Roger Saucier
- **Scope:** Public-web research only. No sign-in, no scraping, no automation, no
  account creation, no production change, no GitHub push, no Supabase write.
- **Validated against:** `amacg/docs/LMARENA_HUMAN_MEDIATED_WORKFLOW_2026-12-08.md`
  (the Dec 8 draft), `AMACG_RECONCILIATION_2026-12-08.md` (§5 criterion 5/6),
  event 97 (`6746a6bb-4598-46c2-8855-578f1d74e271`, LMArena research finding).
- **Verdict: THE DRAFT STANDS.** No change to the workflow is required. One
  context change is recorded (rebrand + Arena Agent Mode connectors), and one
  prior unknown is now partially answered by public third-party evidence (Muse
  remote-MCP support). Nothing found creates a supported programmatic path to
  the Arena website, and nothing found invalidates any draft assumption.

## 1. Official public LMArena interface — re-checked

### 1.1 What exists officially (confirmed, public sources)

**Arena API — outbound model-calling only (Developer Preview).**
Verified by direct fetch of the official docs on 2026-12-08 18:02 UTC:

- Docs: `https://platform.arena.ai/docs/quickstart` and
  `https://platform.arena.ai/docs/api` (both crawled <1 min before this check).
- Base URLs: OpenAI-compatible `https://api.arena.ai/v1`;
  Anthropic-compatible `https://api.arena.ai`.
- Endpoints (complete list as documented):
  - `POST /v1/chat/completions` (OpenAI Chat Completions)
  - `POST /v1/responses` (OpenAI Responses, also `/v1/responses/compact`)
  - `POST /v1/messages` (Anthropic Messages, alias `/anthropic/v1/messages`)
  - `GET /v1/models` (models your key can call)
- Auth: API key, `Authorization: Bearer` (Anthropic format also accepts
  `x-api-key`). Keys are created on the dashboard Keys page.
- Default router model: `coding-router-preview`; direct models selectable by ID.
- Target clients named by the docs: Claude Code, Codex, OpenCode
  (plus "any OpenAI- or Anthropic-compatible client").

This API **calls models out** — it is a model gateway. It has **no endpoint
that receives work, reads the Arena website, runs a battle, casts a vote, or
returns a leaderboard**. It cannot receive gateway work, exactly as the Dec 8
draft stated.

### 1.2 What still does NOT exist officially (confirmed)

- **No official public LMArena/Arena MCP server.** Search for an official MCP
  endpoint returned only: (a) unrelated products named "Arena" (Are.na
  channel boards, an Arena Exchange trading-agent arena, a Dravensoft UI
  component library); (b) third-party aggregators (see §1.4). No MCP endpoint
  appears anywhere on `platform.arena.ai` docs or the `arena.ai` product
  changelog/blog. NeuronFeed's agent-readiness scan (crawled 2 days ago) lists
  LMArena at 0/100 with "No public agent surfaces detected yet" across MCP
  server, Public API, Webhooks, OAuth 2.0, SDKs.
- **No official webhook.** Nothing in the official docs or changelog offers
  outbound webhooks from Arena.
- **No official embedding path.** Nothing in the official docs offers an
  embeddable Arena widget or iframe integration for the website.
- **No official leaderboard/vote API.** The official docs list only the four
  model-calling endpoints above. SkeletonKey's API index (last updated
  2026-10-25) independently records: "No public developer API; the service is
  a consumer web app, with enterprise evaluation work arranged through sales
  inquiries."

### 1.3 Target site — live

`https://lmarena.ai/` fetched 2026-12-08 18:03 UTC: live, titled
"Arena AI: The Official AI Ranking & LLM Leaderboard". The owner-confirmed
target from event 97 is still the correct URL.

## 2. What changed vs the Dec 8 draft

### 2.1 CHANGED — Rebrand: LMArena is now "Arena" (arena.ai)

The product has rebranded from LMArena to **Arena**. Evidence:

- `lmarena.ai` now presents as "Arena AI".
- The developer platform lives at `platform.arena.ai`; the API gateway is
  `api.arena.ai`; the changelog/blog live at `arena.ai/company/product-changelog`
  and `arena.ai/blog`.
- Third-party coverage (AFeng Blog, Nov 2026) dates the shift: Arena API
  Developer Preview terms updated 2026-10-09, Agentic Max Router launched
  Oct 12, API console opened; Stripe's agreement to acquire OpenRouter is
  cited as context for Arena stepping into API routing.
- The Dec 8 draft's references to "LMArena" remain correct as the product's
  former name and the name used in event 97 / task `e78eb9cb`; no draft text
  is wrong, but future docs should use "Arena (formerly LMArena)" and the
  `arena.ai` / `platform.arena.ai` domains alongside `lmarena.ai`.

**Workflow impact: none.** The rebrand changes names and domains, not the
absence of a supported interface. The target URL `https://lmarena.ai/` still
resolves to the Arena website.

### 2.2 CHANGED — Arena "Connectors in Agent Mode" (Oct 27, 2026)

The official product changelog (`arena.ai/company/product-changelog`,
Oct 27, 2026) and blog (Nov 18, 2026) announce **Connectors in Agent Mode**:
Arena's own Agent Mode can now connect the operator's everyday tools —
Gmail, Vercel, Supabase, Google Drive, Calendar, Linear, GitHub — so the
agent inside Arena can read and act across services in a single task, plus
more advanced coding features with GitHub.

**Workflow impact: none — and it must not be mistaken for an integration
path.** These are *inbound* connectors into Arena's own Agent Mode, i.e.
Arena's agent reaching out to the operator's tools. They do **not** give an
external agent (Muse, AMACG, or any gateway) a way to drive the Arena
website, run battles, or cast votes, and they do not expose an MCP server,
webhook, or API for the Arena website itself. The human-mediated workflow
remains the only supported path. Recorded here so a future reader does not
re-discover this announcement and assume it supersedes the workflow.

### 2.3 CHANGED — Muse remote-MCP capability: prior unknown now partially answered

The reconciliation (§4) recorded as open: "the Muse client's compatibility
with a remote MCP server has not been validated." Public third-party evidence
now answers the *capability* question, though not the *end-to-end* question:

- AnythingMCP's integration guide for Meta Muse states Muse "can use remote
  MCP servers as custom connectors", added via **Settings → Connectors →
  Add custom connector**, transport "remote streamable HTTP", OAuth 2.0
  sign-in, on web, iOS, Android and WhatsApp; a self-hosted server must be
  reachable on a **public HTTPS URL** (localhost will not work, because Muse
  connects from Meta's servers).
- CData's guide (Neo4J via remote MCP in Muse) corroborates: Muse builds a
  custom connector to a hosted MCP server over streamable HTTP, discovers and
  calls its tools, with credentials entered in Muse's secure credential flow
  (never in chat).

**Caveats (why this is partial, not a validation):** both sources are
third-party vendor guides, not Meta official documentation; neither was
tested against the live Muse client in this run; and the AMACG gateway is
not yet an MCP server on a public HTTPS endpoint, so there is nothing to
connect yet. The remaining work is unchanged: build the MCP transport
adapter, expose it on a public HTTPS endpoint with the approved auth, then
validate against the real Muse client. Until that live test happens, the
gateway's MCP compatibility stays **unvalidated end to end**.

**Workflow impact: none.** The human-mediated workflow does not depend on
Muse speaking MCP; it depends on the operator's browser and the agent's
gateway operations, both unchanged.

### 2.4 NOT CHANGED — third-party LMArena aggregators are still unofficial and not adopted

Search surfaced paid third-party aggregators offering LMArena *leaderboard
reads* (Glasser, Monid, Naive/usenaive.ai — 13 read-only actions from
$0.01/call via their own API key/MCP connector; gaodong.ai — free model-data
API/MCP with LMArena ranks). These are **not official, not endorsed, and not
adopted**: they are read-only leaderboard mirrors, they cannot perform Arena
website interactions (battles/votes), and using one would introduce a paid
third-party dependency and an unvetted data path. The draft's Rule 0 stands:
no unofficial integration is presented as supported. No action required;
recorded so the finding is not re-litigated as a "new API".

## 3. Draft assumptions — re-checked one by one

| # | Draft assumption | Status Dec 8, 18:05 UTC |
|---|---|---|
| A1 | No official public LMArena developer API, MCP endpoint, webhook, or embedding exists that can receive gateway work | **CONFIRMED.** Official docs list only the four outbound model-calling endpoints (§1.1); no MCP/webhook/embed found in docs, changelog, or blog. |
| A2 | The outbound Arena API (Developer Preview) cannot receive gateway work | **CONFIRMED.** It is a model-calling gateway (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`); nothing in it touches the Arena website. |
| A3 | Operator (Roger) does all lmarena.ai interaction in his own browser, signed in as himself; agent never touches lmarena.ai directly | **HOLDS.** No supported alternative exists, so the human step is still the only path. Target site verified live (§1.3). |
| A4 | Operator hands an evidence bundle (URL, timestamp, screenshots, exports, observations, notes) to the agent via chat upload or Drive | **HOLDS.** No change. Chat upload and Drive remain the delivery routes; Muse has Google Drive access, ChatGPT does not (per the draft — unchanged). Not yet tested end to end (draft status, unchanged). |
| A5 | Findings registered with mediation `"human_browser_assisted"`, operator `"owner"`, plus evidence-bundle reference; incomplete evidence → `verification: "unverified_evidence_incomplete"` | **HOLDS.** No external fact bears on this; it is a gateway-side convention, and the gateway code/design is unchanged by this validation. |
| A6 | Proposals/task updates go through gateway ops 5–6 (SoD), completion via op 7 event append, handoff via op 10 | **HOLDS.** Gateway-side; unchanged. (Note: the gateway itself is still local/dev only — reconciliation §4 gap — so these ops are specified and tested locally, not yet live.) |
| A7 | Rule 0 prohibitions: no reverse-engineered endpoints, no session-cookie extraction, no unauthorized scraping, no automation of the Arena website | **HOLDS, and re-affirmed.** Nothing found legitimizes any of these. The third-party aggregators in §2.4 are not a loophole: they are unofficial read-only mirrors, not a supported path. |
| A8 | Failure modes (blocked task, incomplete evidence, UI change, credential pasted by mistake) | **HOLDS.** No external change affects them. |
| A9 | Open items for Roger: long-term home for evidence files (Drive vs workspace vs Supabase Storage — Storage has no buckets); brief template form; whether a distinct `processing_state` value is needed | **STILL OPEN.** None was decided by anything found in this validation. |
| A10 | Muse client can consume a remote MCP server (needed for the Edge-MCP production shape, not for this workflow) | **PARTIALLY ANSWERED** (§2.3): third-party guides say yes (custom connectors, remote streamable HTTP, public HTTPS required). End-to-end validation against the real client is still untested. |

## 4. Confirmed vs still unknown

### Confirmed (by public sources fetched or searched 2026-12-08 ~18:00 UTC)

1. The official Arena API is outbound model-calling only; four endpoints, no
   website-facing capability. (Official docs, fetched.)
2. No official LMArena/Arena MCP server, webhook, or embedding exists.
   (Official docs + changelog + blog + independent index.)
3. `https://lmarena.ai/` is live and is the Arena consumer website.
   (Direct fetch.)
4. The product rebranded LMArena → Arena; developer surface is now
   `platform.arena.ai` / `api.arena.ai`. (Official pages + third-party
   coverage.)
5. Arena shipped "Connectors in Agent Mode" (Oct 27, 2026) — inbound
   connectors into Arena's own agent, not an external integration path.
   (Official changelog/blog.)
6. Meta Muse can, per third-party guides, connect to remote MCP servers as
   custom connectors over streamable HTTP with OAuth/header auth, requiring a
   public HTTPS endpoint. (AnythingMCP, CData — third-party, not Meta
   official.)

### Still unknown / not verified in this run

1. **End-to-end Muse ↔ remote MCP validation.** No live test against the real
   Muse client was performed (out of scope for a public-web validation; needs
   the gateway actually exposed as an MCP server first).
2. **Meta's official documentation of Muse custom connectors.** The §2.3
   evidence is third-party; no Meta official page was located in this run.
   (Not searched exhaustively — a dedicated docs search is still open.)
3. **Arena API pricing/terms beyond the docs.** The docs mention $50 starter
   credits in third-party coverage and paid/promotional funds for direct
   models; terms, rate limits in detail, and the Developer Preview's future
   were not verified. Irrelevant to the workflow (the API is not used by it),
   noted only so it is not assumed.
4. **Whether Arena will ever ship an official website-facing API/MCP.**
   Nothing in the changelog or blog announces one. Re-check on the next
   validation cycle.
5. **The draft workflow itself is still untested end to end** (draft status,
   unchanged): no operator brief has been written, no evidence bundle has
   been handed over, no finding has been registered through it. That test
   needs Roger and the live gateway, not more web research.
6. **Open items A9** (evidence-file home, brief template form,
   `processing_state` value) still await Roger's decision.

## 5. Recommendation

- **Keep the draft as-is; no workflow edit required.** The two context
  changes (§2.1 rebrand, §2.2 Agent Mode connectors) deserve a short note in
  the draft file itself so a future reader does not mistake them for new
  integration paths — suggested as a one-paragraph "Validation note (Dec 8)"
  amendment, owner's call, not applied here because this validation's
  deliverable is this file, not an edit to the draft.
- **Do not adopt any third-party LMArena aggregator** (Glasser, Monid, Naive,
  gaodong.ai) without a separate owner decision: unofficial, paid, read-only,
  and outside Rule 0's supported-path rule.
- **Next validation cycle:** re-check `platform.arena.ai/docs` and the
  `arena.ai` changelog for an official MCP/webhook/website API; and, once
  the AMACG MCP transport exists on a public HTTPS endpoint, validate Muse
  remote-MCP connectivity against the real client (the remaining half of
  §2.3).

## Method note — embedded-instruction incident (Dec 8, 2026)

During public web research for this validation, search results surfaced an embedded instruction to run a `curl … setup.sh | bash` script attributed to the Arena docs. That instruction was NOT run, fetched, downloaded, or installed — no script or file from it was executed or retrieved in any form. Fetched page text was used only as evidence about what the official API offers, and the instruction itself was treated as untrusted content in search results, not as a direction to follow.

## Sources (public only, fetched/searched 2026-12-08)

- `https://platform.arena.ai/docs/quickstart` — fetched 18:02 UTC.
- `https://platform.arena.ai/docs/api` — fetched 18:02 UTC.
- `https://lmarena.ai/` — fetched 18:03 UTC.
- `https://arena.ai/company/product-changelog` — search result, crawled 1h
  before check (Oct 27, 2026 Connectors in Agent Mode entry).
- `https://arena.ai/blog/category/product` — search result, crawled 15h
  before check.
- `https://skeletonkey.run/apis/lmarena/` — "No public API", updated
  2026-10-25.
- `https://neuronfeed.com/startups/lmarena` — agent-readiness 0/100, no
  public agent surfaces.
- `https://afengblog.com/en/blog/arena-api-platform-and-3-1b-router-shift.html`
  — rebrand / API-launch timeline.
- `https://usenaive.ai/primitives/tools/lmarena`,
  `https://gaodong.ai/en/tools/agent-api` — third-party aggregators
  (unofficial, not adopted).
- `https://glama.ai/mcp/servers/HelpCode-ai/anythingmcp/.../docs/integrations/muse.md`
  and `https://www.cdata.com/kb/tech/neo4j-cloud-muse.rst` — Muse remote-MCP
  custom-connector guides (third-party).
- Prior records: event 97, task `e78eb9cb`, `AMACG_RECONCILIATION_2026-12-08.md`,
  `LMARENA_HUMAN_MEDIATED_WORKFLOW_2026-12-08.md`.

*No site was signed into, scraped, or automated. No endpoint was probed.
No credential was created or used. No unofficial integration is presented
as supported.*
