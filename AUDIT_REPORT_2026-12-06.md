# APEX-CORE AUDIT — 2026-12-06

**Scope:** the `apex-core` repository at `8577271` (16 subprojects, 96 non-test Python
modules, 35,547 Python LOC, 20 Markdown files) cross-referenced against the corpus
recovered from Dropbox, Google Drive, Gmail, and Notion.

**Method:** every claim below was executed or read in this session. Where a claim is an
inference from reading (not a run), it says so. Corrections to earlier assumptions are
marked **CORRECTED** — there are eight, and they matter more than the new findings. The
original brief named a set of defects that do not exist in this tree; the real defect set
is different and, in two places, worse.

**Canonical domain note:** `acls/registry.py` documents the canonical ladder with levels
1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000 and **"no levels between 6 and 12"** (Roger's
Oct 15 ruling). The TRILADDERAL specification (Level 19 = T.W.I.S.T.O.R., 31 = Fractal
Sphere, 50 = Nested F.L.O.W.E.R.) is therefore *inside the ruled set*, but the registry
has no steps for 19/31/50 and the ACLS README says so explicitly. That contradiction is
a founder decision, not an engineering one — it is listed in §5, not fixed here.

**Artifacts:** the 17 source files used here are staged at `artifacts/source-inventory/`
(2.0 MB, git-ignored via `artifacts/`). A test extraction over that directory produces
82 atoms; see §3.1.

---

## 1. P0 — SECURITY

### 1.1 The encryption key is optional and the system runs without it
**Evidence:** `shed-bridge/firmware/config.py:64` ships `LORA_KEY = None`
("Set to None to run unencrypted (testing only — not recommended)").
`shed-bridge/firmware/main.py:51` validates the key **only when it is not None**:

```python
if config.LORA_KEY is not None and len(config.LORA_KEY) != 16:
    _fail("LORA_KEY must be exactly 16 bytes (AES-128) or None")
```

`bridge_logic.py:127` then branches `if self.lora_key is not None:` and sends the frame in
plaintext otherwise. `tests/test_bridge_logic.py::TestEncryptedBridge` covers the
*encrypted* path; nothing fails when the key is absent.

**Why it is P0:** the README advertises "LoRa encrypted backchannel: AES-128" as shipped
behaviour. With the file as checked in, a fresh flash produces an unencrypted 1–5 km radio
link that still prints `encrypted=False` and passes every test. This is the same defect
class the module claims to have fixed ("claimed HMAC-SHA256 authentication which it did not
implement", README:136) — the claim is now conditional instead of false.

**Fix (one line, one test):** make `LORA_KEY = None` fatal in `main.py` unless
`config.ALLOW_PLAINTEXT` is explicitly set, and add a test asserting the process refuses
to start with the shipped config. Do not add the key to the repo; generate it per device
(`os.urandom(16)`), as `config.py` already instructs.

**Source:** repo, no corpus counterpart.

### 1.2 The house-side UDP host records unauthenticated packets
**Evidence:** `shed-bridge/host/bridge_host.py:50` binds `0.0.0.0:49152`, and lines 62–79
accept any datagram, `json.loads` it, and append it to `bridge_log.jsonl` with
`"device_id": "bridge-host"` and a fake `timestamp`. There is no source filter, no HMAC,
no sequence check. The LoRa leg is authenticated end-to-end between bridge nodes
(§1.1), but this hop is not.

**Impact:** anyone on the LAN can inject records into the operational log that later reads
as device telemetry. The module's own docstring argues it is "a plain UDP endpoint, not a
command relay" — true, and still exploitable for log poisoning, which matters because the
log is the evidence base for §4.3.

**Fix:** bind to the bridge's address only (it is already known — `bridge_addr` is a
required argument), and drop datagrams from any other `addr`. Add a per-boot shared secret
if the log is ever used for decisions.

### 1.3 Transport security is specified but has no target in the repo
The Deebo master bible contains a security mandate the repo does not implement anywhere.
Verbatim (decoded from `Building the Deebo Cluster Master Bible.pdf.zst×5`):

> "Strict Security Mandate: The llama.cpp RPC protocol operates entirely in plaintext and
> lacks cryptographic authentication headers. If exposed to the open internet, it allows
> arbitrary remote code execution via tensor manipulation. The daemons must be physically
> isolated within a trusted internal VLAN. Host-level firewalls (such as ufw or iptables)
> must be configured to default-deny all traffic on the RPC port (default 50052) and
> exclusively whitelist the IP address of the Master Node."

That is correct and should be adopted as written. There is nothing in `apex-core` that
starts, configures, or firewalls an `rpc-server`, so this is a **policy to record, not a
bug to fix**. Recommended home: a new `SECURITY.md` at repo root, since there is no
`.github/` and no policy file today.

### 1.4 Binaries are fetched and executed without verification
`artifacts/source-inventory/agios_master.py:118-127` loads *any* `.py` file from a
modules directory and executes it (`spec.loader.exec_module`), and `update_module()`
writes new code to disk from a string. There is no signature, hash, or allowlist. The
Deebo bible's firmware-authentication section makes the same point about hardware
("USB enclosures routinely obscure the NVMe controller's identity… prevents diagnostic
software from authenticating the cryptographic signatures embedded in the drive's
firmware"). The repo should not hot-load code it cannot verify.

**Fix:** if `agios_master.py` is ever promoted, require a SHA-256 manifest entry before
`load_module_from_file`, and refuse unsigned modules. This mirrors what `handoff-core`
already tries to do (§3.5) — and fails at, which is itself a lesson.

---

## 2. P0 — THE SYSTEM'S TWO ROUTERS DISAGREE, AND THE WRONG ONE HAS THE LEDGER

This is the most consequential finding in the audit and it corrects the earlier reading of
the repo.

### 2.1 Two routers, two semantics
| | `xovei-router/xovei_scoring.py` | `handoff-core/agios/xovei.py` |
|---|---|---|
| Size | 400+ lines, 18 buckets, documented | 19 lines |
| Thresholds | `0.65` route / `0.45` review | none — score ranking only |
| Hard gates | availability, policy, dependency, **negative margin**, **risk>0.8 → QUARANTINE** | availability, policy |
| Output | `ROUTE_PROPOSAL / REVIEW / ABSTAIN / QUARANTINE` + reasons | `ROUTE_PROPOSAL` or `ABSTAIN` |
| Tests | 30, passing | 18, passing |
| Who writes the ledger | nothing | `agios/routing.py` → `ROUTING_DECISION` events |

`handoff-core/agios/routing.py` imports `from .xovei import route` and records **its**
output as the canonical decision. So the 19-line scorer is what the hash-chained event
ledger, and therefore the calibrator, actually sees.

### 2.2 The 19-line router ignores four hard gates
Measured against the frozen golden set (`calibration/golden/golden_routing.json`, 25
cases) using `handoff-core/agios/xovei.route`:

```
failures: 7 / 14 candidate cases
safety-critical failures: 2 / 3
```

| case | expected | handoff-core got |
|---|---|---|
| `high-risk-quarantine` (risk 0.95) | QUARANTINE | **ROUTE_PROPOSAL** |
| `deps-not-ready` | ABSTAIN | **ROUTE_PROPOSAL** |
| `negative-margin` | ABSTAIN | **ROUTE_PROPOSAL** |
| `mid-candidate` | REVIEW | ROUTE_PROPOSAL |
| `weak-candidate` | ABSTAIN | ROUTE_PROPOSAL |
| `edge-review-045` | REVIEW | ROUTE_PROPOSAL |
| `just-below-review` | ABSTAIN | ROUTE_PROPOSAL |

The canonical scorer scores **14/14** on the same cases (verified:
`PYTHONPATH=.:xovei-router`, `xovei_scoring.score`). So the regression is not in the
golden set, the thresholds, or the weights — it is the second implementation.

Note the shape of the failure: `handoff-core/agios/xovei.Candidate` has no
`dependencies_ready` and no `margin` field at all, and no risk ceiling. The safety gates
were not dropped by a bad edit; they were never modelled. The module's own tests pass
because they only exercise the fields it has.

**Fix, in order:**
1. Delete the duplicate. `handoff-core/agios/xovei.py` should be a thin adapter:
   `Candidate` → `xovei_scoring.RouteCandidate`, `route()` → `xovei_scoring.score()` per
   candidate, keeping the `{decision, candidate, score, eligible}` shape `routing.py`
   expects. `dependencies_ready` must default to `False` (fail-closed) exactly as the
   canonical `from_handoff_candidate` already does.
2. Add `calibration/golden/golden_routing.json` as a *test* for `handoff-core`, not only
   for `calibration`. Today nothing in `handoff-core/tests/` knows the golden set exists.
3. Re-run `calibration` (74 tests, 86 s) and confirm no regression.

Until step 1 lands, treat every `ROUTING_DECISION` event in the ledger as advisory only,
and do not let the calibrator learn weights from them.

### 2.3 A smaller, separate divergence
`agios/routing.py:67-72` builds the recorded payload with `decision["decision"]` and
`decision.get("candidate")`. If step 1 is implemented as written above, `route()` must
keep returning a top-level `"decision"` key; `xovei_scoring.score()` returns a
per-candidate record and `route_atom()` returns a different shape again. The adapter is
the right place to normalise — do not edit `xovei_scoring.py`.

---

## 3. CORRECTNESS

### 3.1 The extractor under-reports failures — 4 of 17 files disappear quietly
**Run:** `python3 -m extractor extract artifacts/source-inventory --out … --checkpoint …`

```
total 17  ok 13  partial 0  failed 4  skipped 0  atoms 82
FAILED  Building the Deebo Cluster Master Bible.pdf.zst×5   unsupported_extension: .zst
FAILED  COPILOT 365 MASTER BIBLE —.pdf.zst×6                unsupported_extension: .zst
FAILED  THE MASTER BIBLE INTEGRATED….pdf.zst×6              unsupported_extension: .zst
FAILED  TRILADDERAL SYSTEM ARCHITECTURE….pdf.zst×6          unsupported_extension: .zst
```

`extract_text` raises `ExtractionFailure("unsupported_extension: …")`
(`extractor/extractor.py:454`) and `collect_paths` (`:623-634`) walks the directory with
`rglob("*")`, so every stray file becomes a *failure*, not a *skip*. The run reports
`failed=4`, which implies corruption. The files are fine — they are compressed containers.

This is the C-709 class in reverse. C-709 was "skipped files reported as deleted" and is
fixed in `safe-run/engines/intake/source_change_detector.py:110-121`. Here the same
distinction is missing one layer down: **an unsupported extension is not an extraction
failure, and a PDF whose last suffix is `.zst` is not an unsupported format — it is an
undecoded archive.** The correct status is `skipped`, with a note naming the container,
exactly as C-709 taught.

**Fix:** add `"skipped"` to the report (alongside `files_skipped_unchanged`) and route
`unsupported_extension` there; separately, either teach the extractor to peel `.zst`
(6 layers, loop until `data[:4] == b"%PDF"`; `zstandard` is the only non-stdlib need) or
record the container explicitly and let a later stage expand it. Until then, any
extraction over the real corpus silently loses the four most important documents in it.

**Also:** `TEXT_EXTENSIONS` (`extractor/extractor.py:151-168`) has no `.pdf/.docx/.odt`,
while `safe-run`'s `ALLOWED_EXTENSIONS` (`source_change_detector.py:29-34`) has all
three. Two intake paths disagree on what a source is. Pick one list; the extractor is the
one that can actually read them.

### 3.2 Near-duplicate ingestion across the intake gate (RC-2's second act)
`extractor` is content-addressed (`atom_<sha256(canonical_text)[:16]`) and dedups across
runs through `seen_ids` in the checkpoint — that part works, and
`test_legacy_rsos_minting_doubles` reproduces the original 42,704 = 2 × 21,350 + 4
doubling to prove it. But `dual-db/dual_db.py:518,573` mints ledger events as
`"evt_" + uuid.uuid4().hex`, and `one-store/one_store.py` inherits the same pattern.
Atoms are idempotent; events are not. `handoff-core` gets this right
(`events.idempotency_key` UNIQUE, hash-chained).

**Impact:** re-ingesting a source into `dual-db`/`one-store` produces fresh event rows for
identical facts. The atom store stays clean, the ledger does not — and the ledger is what
the audit trail is for.

**Fix:** derive the event id from `sha256(canonical_json(payload) + previous_hash)` or add
an `idempotency_key` column, mirroring `handoff-core/agios/db.py`.

### 3.3 `safe-run` and `one-store` test suites are red and cannot be run by a reviewer
```
safe-run    Ran 17 tests — FAILED (errors=5)
one-store   Ran 27 tests — FAILED (errors=6)
```
Every error is `FileNotFoundError` under `/home/user/workspace/...`
(`agios-drive-inventory/work/dbx-b002/rsos_103818/package_20260521_103818/…` and
`goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/atoms.jsonl`). These are
fixtures from the author's machine, not in the repo.

**Impact:** of 17 suites, 15 are green (`acls` 35, `calibration` 74, `dual-db` 48,
`extractor` 36, `graph-engine` 20, `handoff-core` 18, `observability` 8, `resilience` 26,
`router-cascade` 22, `rre` 79, `shed-bridge` 81, `simulation` 42, `triladderal` 42,
`xovei-router` 30, plus `safe-run`'s 12 non-error tests). The two red suites are red for a
reason no reviewer can reproduce.

**Fix:** commit a fixture generator, or mark the tests `skipUnless(os.environ.get(...))`
with the path documented. A test that fails on every machine teaches reviewers to ignore
the suite.

### 3.4 `handoff-core/SHA256SUMS.json` is internally wrong in two ways
```
README.md      expected df2ff456…  actual 91a4985b…   (mismatch)
tests/__pycache__/test_core.cpython-313.pyc           (missing)
```
Neither file was edited in the working tree — the mismatch is in the committed tree
(`git show HEAD:handoff-core/README.md | sha256sum` reproduces `91a4985b…`), so the
manifest was generated before the README's last edit and never regenerated.

The `.pyc` entry is worse: a `__pycache__` **bytecode** file was hashed into the manifest.
`.gitignore` excludes `__pycache__/`, so the entry can never verify on a clean checkout,
and a stale `.pyc` on the author's machine once "proved" the manifest right. There is no
script in the repo that regenerates or checks `SHA256SUMS.json` — `grep -rn SHA256SUMS`
finds no consumer.

**Fix:** regenerate from tracked files only (exclude `__pycache__`), commit a
`handoff-core/scripts/check_sums.py`, and run it in a test. A manifest nothing checks is
not a control; it is a claim.

### 3.5 `listener.py` is a stub that prints success
`artifacts/source-inventory/listener.py` (778 B, recovered from Dropbox root):
`WATCH_DIR = r'C:\AGIOS\Ingest'`, `while True:` → `listdir` → `print("Processing...")`
→ `# Logic to move to canonical library goes here` → `sleep(5)`. It is not in the repo,
so this is a **do-not-import** finding: there is nothing to fix, and the correct action is
to keep it out. If ingestion is ever written, `extractor` + `handoff-core.add-source`
already do the work, and `safe-run`'s C-709 fix shows the standard the watcher must meet.

### 3.6 `handoff-core` is pinned to the wrong scorer and has no test that notices
Restating §2.2 in CI terms: `handoff-core/tests/test_routing.py` has 10 tests and none of
them assert a hard-gate outcome other than availability/policy. Add the golden set. One
test would have caught a 2/3 safety-critical failure rate.

---

## 4. REVENUE

### 4.1 The ledger of what was actually attempted is nearly empty
- Gmail, `in:sent Apex Strategies` → **4 messages**, all 2026-02-16, all to
  `apexoverlord147@gmail.com` (the owner's own second account), subjects
  "EXECUTION ROADMAP — All 24 Streams", "R&D IMPLEMENTATION GUIDE — Revenue Streams
  17–24", "24-HOUR EXECUTION GUIDE", "ACTIVATION STATUS REPORT".
- Gmail, `q=AGIOS` → 2 Devpost hackathon mails. `q=rhizome/enrollment` → 0.
- Gmail, hackathon/devpost query → 201 results, all Devpost marketing ("YouCam API Skin
  AI & eCommerce VTO Hackathon" — a participant, no placement evidence) and one
  Cerebral Valley notification. No contract, no invoice, no payment, no award.
- Notion "Business / Opportunity" data source → real channel rows (SAM.gov, GSA Forecast,
  Maine APEX Accelerator, SBA SUBNet, U. Maine System, NASPO 2026-2033, Acxentra LLC
  PIQ 15JPSS25P00000310, Erie/Hyland, K-BID, Petra, Perfection Global). **These are
  research rows, not revenue.**
- Google Drive → 4 `Seller_Growth_*` files (9 KB, 5.5 KB, 4.9 KB, 7.8 KB, dated
  2026-10-03), **no commerce config anywhere**.

The "17–24 revenue streams" documents were *sent by the owner to the owner*. There is no
counterparty in any source. Any claim that a revenue pipeline exists is unsupported by
the corpus.

### 4.2 `gig_hunter_find.py` is the one artifact worth promoting
`14TBWxfgAPv_4j5_p6WqsAiSPGnbsy7-s` (8,769 B, Drive). Genuinely good:
- stdlib only (`urllib`, `json`, `argparse`) — runs identically in Termux and on the Lenovo;
- **exact** skill-name matching, fixing v0.1's substring blow-up ("PHP" → CakePHP → 704 projects);
- FX normalisation to USD before scoring, fixing v0.1's ranking of INR budgets as dollars;
- a transparent additive score (2/skill match + budget/100 cap 3 − bids/50 cap 3 + recency
  + keywords), printed alongside every number;
- `--quick` for a one-minute phone run; 3 s politeness delay;
- output to `runs/<stamp>-find.json`, so runs are comparable.

Defects are minor: `runs/` has no retention policy; `FX_TO_USD` is a hardcoded snapshot
dated Nov 2026 and must be refreshed; there is no `--dry-run` (it always hits the network);
`score()` recomputes `budget_max_usd` that `main()` already computed.

**Recommendation:** promote it as `revenue/gig_hunter/` with stdlib `unittest` covering
`to_usd`, `resolve_skill_ids` exact-match, and `score`, with network calls injected. It is
the only code in the entire corpus that is both real and revenue-facing.

### 4.3 `setup_auto_gig_hunter.py` should not be promoted
`1FFl5n6G2r6fPJJAASHPJ9yNfyoNefxPp` (34,952 B, ~700 generated lines). Real defects:
`FIVERR_ENABLED / UPWORK_ENABLED / FREELANCER_ENABLED = False` while the code still
attempts scraping; nitter/Playwright scraping (dead infrastructure + ToS breach);
`AUTO_DELIVER` and `MANUAL_APPROVAL` both set; proposal generation that auto-DMs clients.
Keep two things only: the `gigs` / `logs` SQLite schema and the keyword heuristic.
Auto-DM is a hard no — it is the same "asserted, not evidenced" pattern as §5.3.

### 4.4 Three revenue legs to de-scope in writing
From the `AGIOS/AUM Master System Export` (`1fVi6i_sSEsLNEOYfjjrZSdMtyZG_uUKI3Y22gjM6COc`):
DeFi flash loans via Furucombo/Aave, forex carry at **500:1 leverage**, and cross-border
gift-card arbitrage via Paxful. None is an engineering target; two are regulated and one
is a loss mechanism. Put the ruling in `BUILD_STATE.md` under "Current rules" next to
"Do not commit secrets" so it stops resurfacing as work.

---

## 5. ARCHITECTURE & CORPUS PARITY

### 5.1 Three topologies, no canonical table
| Topology | Source | Shape | Repo status |
|---|---|---|---|
| **TRILADDERAL** | `TRILADDERAL SYSTEM ARCHITECTURE…pdf.zst×6` | VIVO router; Topology ladder L3→L1000; Algorithm ladder `U^x`; Acronym ladder | `acls/` implements the level registry; **zero** hits for TWISTOR / FLOWER / PHIVECTOR / VIVO |
| **Deebo** | `Building the Deebo Cluster Master Bible.pdf.zst×5` | 4 tiers: master DAG node, llama.cpp RPC workers, Termux/PRoot Ollama edge, RP2040 telemetry; `MASTER CONTINUITY v14.3` | nothing; §1.3 is the only actionable part |
| **Ghost Protocol** | `THE MASTER BIBLE INTEGRATED MASTER BUILD.pdf.zst×6` | Dell 3080 disposable worker, phone as control node, 4 external drives | nothing |

`acls/registry.py` is the *only* piece of the Triladderal spec that reached code, and it
is good work: it records `STATUS_OWNER_CONFIRMED / ATTESTED / UNRESOLVED /
FOUNDER_REQUIRED` and refuses to invent levels. It registers ANAHATA (12) and SAHASRARA
(1000) with `expansion=None` because the corpus gives no expansion. That discipline is
the model for everything else here.

**Action:** one `docs/CANONICAL_TOPOLOGY.md` with a single table, and a line in each
module pointing at it. Do not implement any of the three topologies in this pass.

### 5.2 The white papers are windows into dead infrastructure, not specs to build
All eight extracted (RRE.pdf "46 files" listing matched exactly):

| WP | Title | Chars | What it actually is |
|---|---|---|---|
| 1 | Self-Validation Engine | 18,719 | criteria/validation/report skeleton, "95% accuracy" |
| 2 | Provenance Engine | 11,076 | version tracking + SHA-256, "99.999% integrity" |
| 3 | Mathematics Engine | 13,097 | 6 modules: calculus, topology, game theory, stochastic, tensor, Bayesian |
| 4 | Data Integration Engine | 11,720 | financial/weather/market/social/sensor feeds, "5 sources" |
| 5 | Future Technology Scanner | 11,229 | 5 domains, maturity stages, weekly refresh |
| 6 | Social Media Integration Engine | 28,968 | 6 platforms → signal → trading/investment/risk triggers |
| 7 | Universal Variable Discovery | 20,495 | 6 variable types, pattern detection |
| 8 | Phase Execution Engine | 22,722 | orchestrates the 8 phases, "98% success, 3–4 min" |

Every one carries a performance table marked "✓" against itself with no source. WP-3's
"92% accuracy" and WP-2's "99.999% integrity" are self-assertions; do not propagate them
as facts. `rre/README.md` already refuses to name the white papers because the corpus only
said "8 white papers" — that was correct at the time and is now **superseded**: the titles
and outlines are recovered, so `rre/phases.py:150-160` can carry them with a note that the
*papers* are recovered even though their *contents* are marketing.

WP-7 is the spec behind `rre/phases.py`'s `VECTORS V1–V45` and matches on type: the
registry already keeps 45 unnumbered slots because no numbered inventory exists. WP-7
adds six variable types, not numbers — cite it as justification and add nothing.

**Do not build WP-6's trigger layer.** Its output is trading/investment/risk triggers
fired by social sentiment at 85% claimed accuracy. Wiring that to a ledger whose router
currently routes 0.95-risk candidates to `ROUTE_PROPOSAL` (§2.2) is how a system loses
money with confidence. Fix §2 first.

### 5.3 The "wipe" is asserted, not evidenced
Ghost Protocol §IX "Step 1: Data Sanitization (5 minutes)" contains a BTRFS snapshot and
two `fusermount -u` calls. Step 3 is "delete all partitions, install fresh Windows, hard
shutdown at the country screen. Buyer sees virgin OOBE." The doctrine's claim is "Zero
forensic residue."

A partition delete writes no overwrite. On SSD, TRIM may eventually erase the cells; on
the mechanical drives in the same manifest it does not. There is no `nvme sanitize`, no
ATA Secure Erase, no `blkdiscard`, no verification read. If any resale happens under this
doctrine, the sanitization step must be replaced with a real erase plus a verification
pass, and the claim softened until it is measured. Treat the doctrine's "zero residue" as
false until proven per device.

### 5.4 A fourth revenue-adjacent asset that contradicts §4.1
`CONTINUITY_MANIFEST.txt` (Drive `1Hh5QO2qjnRRY0NhBLngs3RZBT2AGXELp` and 3 byte-identical
copies; Dropbox `/CONTINUITY_MANIFEST.txt`, 74,976 B) is a seven-stage pipeline
HYDRA → ORACLE → NEXUS → SENTINEL → FORGE → STRIKE → VAULT with three branches
(physical / service / hybrid), a real inventory ("New 3DS XL Majora's Mask", "$549, net
$455"; "Wii RVL-001, $119.99, net $66.09"), platform fees with sources, and STR
thresholds. It is the most concrete commercial document in the corpus.

Two of its code samples do not run: `classify_asset()` references `desc_lower` before
definition in the `physical_markers` list; `HYBRA-MULTI` is a typo for `HYDRA-MULTI`.
More importantly, it is a *manifest*, not a system, and no stage of it is in
`apex-core`. Its value is as the incentive design for `nexus`/`vault` if those are ever
built — and as proof that the resale plan has real numbers behind it, which §4.1's email
record does not show.

### 5.5 What the repo does *not* contain (checked, zero hits)
TWISTOR, FLOWER, PHIVECTOR, VIVO, HYDRA, ORACLE, STRIKE, VAULT (as module names),
`acse`, `synth_doc`, `stability_weave`, `causal_inversion`, Master Governance Algebra,
Pillars P1–P7, decision-router equations (DCS, M*, SCV, RPV, ACE, CI_95, MRS, AAS),
"semantic negation", "falsification", orchestration of game/information/category theory.
The `ACSE / AVG-C / HYO` candidates are already listed as "report-only, not
owner-confirmed" in `acls/README.md:214` — that is the right handling; extend it, do not
implement it.

---

## 6. CORRECTIONS TO THE EARLIER BRIEF

These supersede prior statements. All eight were checked in this session.

1. **"Plaintext `/sdcard` keys" — does not exist.** `grep -rn "/sdcard\|/storage/emulated"`
   over the repo and every recovered source returns **0 hits**. The real key-hygiene
   finding is §1.1 (`LORA_KEY = None` ships).
2. **"Pipeline refusals" as a defect — the opposite is true.** `simulation`'s
   `refuse_execution` / `attach_execution_command` machinery is deliberate and tested
   (42 tests). The defect is that it is *bypassed* in §2.2, where the ledger's router
   never consults a gate.
3. **"RC-2 dedup" is fixed in `extractor`.** Content-addressed IDs + cross-run `seen_ids`
   + a regression test proving the old doubling. The live variant is §3.2 (events).
4. **"`SHA256SUMS` drift" — worse than "drift".** One mismatch, one unverifiable
   `__pycache__` entry, and *no consumer anywhere in the tree*. §3.4.
5. **"`listener.py` stub"** — true, but it is **not in the repo**; it is a Dropbox
   artifact. Keep it out. §3.5.
6. **"Promote `gig_hunter_find.py`"** — confirmed, and it is better than described: the
   v0.2 rewrite already fixed the two defects that make a job finder useless (substring
   skill matching, FX-blind scoring). §4.2.
7. **"WP8 vs `rre/phases.py`"** — they agree. WP-8's 8 phases match `rre/phases.py`
   one-for-one, including "re-run 1–2". No divergence to report.
8. **"Three conflicting topologies → one canonical table"** — three confirmed, but they do
   not conflict on *implementation*: none of them is implemented. The conflict is in the
   documentation, and `acls/` already resolved the only part that touches code. §5.1.

---

## 7. ORDERED WORK QUEUE

> **Status 2026-12-06: all 13 items applied.** See §10 for what changed,
> what was done differently, and what is still waiting on the owner.

| # | Item | File | Effort | Why now |
|---|---|---|---|---|
| 1 | Make `LORA_KEY` failure fatal; test the shipped config | `shed-bridge/firmware/main.py`, `config.py` | 1 h | Ships unencrypted today |
| 2 | Replace `handoff-core/agios/xovei.py` with an adapter to `xovei_scoring` | `handoff-core/agios/xovei.py` | 3 h | Ledger records unsafe decisions |
| 3 | Add `golden_routing.json` as a `handoff-core` test | `handoff-core/tests/` | 1 h | Would have caught #2 |
| 4 | Filter `bridge_host` datagrams by source address | `shed-bridge/host/bridge_host.py` | 1 h | Log poisoning |
| 5 | Split `skipped` from `failed` in extractor reports; support/flag `.zst` | `extractor/extractor.py` | 3 h | 4 of 17 corpus files vanish |
| 6 | Commit `check_sums.py`; regenerate manifest without `.pyc` | `handoff-core/` | 1 h | A control nothing checks |
| 7 | Idempotent event ids in `dual-db` / `one-store` | `dual_db.py:518,573`, `one_store.py` | 3 h | Re-ingest duplicates the audit trail |
| 8 | Fixture-skip the 11 environment-bound tests | `safe-run/tests`, `one-store/tests` | 2 h | Suites go green for reviewers |
| 9 | Adopt the llama.cpp RPC mandate; add `SECURITY.md` | repo root | 1 h | Policy currently lives in a PDF |
| 10 | Promote `gig_hunter_find.py` with tests + FX refresh | new `revenue/gig_hunter/` | 4 h | Only real revenue asset |
| 11 | Write the revenue de-scope ruling | `BUILD_STATE.md` | 30 m | Stops flash-loan work returning |
| 12 | One `docs/CANONICAL_TOPOLOGY.md`; record WP titles in `rre/phases.py` | docs, `rre/` | 2 h | Ends the 3-topology ambiguity |
| 13 | Replace Ghost Protocol "wipe" with verified erase, or drop the claim | docs | 2 h | Resale claim is false today |

Everything above is inside `apex-core`. Nothing in the corpus needs to be re-downloaded;
`artifacts/source-inventory/` has the 17 files (git-ignored). The `.zst` decoders used
here are reproducible with `zstandard` and a six-iteration loop to `%PDF`; that recipe
belongs in the extractor (§7 item 5), not in a shell history.

---

## 8. SURFACE SWEEP: WHAT IS EMPTY, AND WHAT THAT MEANS

Six of the ten surfaces in scope contain nothing. This is a finding, not a
gap in the audit: the question "is anything hiding in Notion/Vercel/Sheets
that contradicts the repo?" now has an evidence-backed answer.

| Surface | Query | Result | Reading |
|---|---|---|---|
| **Vercel** | `list_projects` | **0 projects** | Nothing is deployed. Every "live" claim in the corpus is aspirational. |
| **Google Sheets** | `list_spreadsheets` | **0 spreadsheets** | No P&L model, no fee table, no inventory sheet exists as a sheet. The CONTINUITY MANIFEST's margin math exists only as text. |
| **Google Slides** | Drive `mimeType=presentation` | **0 decks** | No pitch, no architecture deck. Slides has no list tool, so this was checked through Drive. |
| **Linear** | team list | **0** | No tracked work items. The §7 queue in this report is the only backlog. |
| **Supabase** | projects | **0** | No database beyond the local SQLite files. |
| **Gmail** | outreach query | 4 self-sent "Apex Strategies" replies + vendor promos | **No outreach pipeline.** Nothing has been sent to a prospective client. |

Consequences that belong in the build plan:

1. **There is no external evidence of anything working.** Zero deployments,
   zero decks, zero sent emails, zero sheets. The repo's test suites are the
   only machine-checkable proof that any of this works, which is why §7
   item 8 (green suites) mattered more than it looked.
2. **The first revenue step cannot be building.** It is `gig_hunter` run
   once and one proposal sent by the owner, by hand. Everything about
   automation is premature until that happens, and no code in this repo
   should be written to solve a problem the first real client has not
   produced.
3. **The margin math has no spreadsheet.** The only real numbers in the
   corpus (net $455, net $66.09, STR/Days) live in a `.txt` manifest. If
   resale is adopted, that is one sheet with four columns, not a system.

## 9. GITHUB: THE SECOND REPO

`gh repo list` returns two repos, not the one this audit was scoped to.

| Repo | Visibility | Created | State |
|---|---|---|---|
| `apex-core` | private | 2026-12-02 | This repo. |
| `proof-of-work` | **public** | 2026-12-06 | Public portfolio: `gig_hunter_find.py`, `bid_tracker.py`, `proposal_draft.py`, two audit scripts, a TypeScript CLI demo, research briefs. |

**The public repo's test suite was red: 53 tests, 1 failure, 2 errors.**
All three needed `runs/2026-12-01-2140-find.json`, which was never
committed, so a fresh clone failed immediately. For a repo whose entire
purpose is to demonstrate competence to a client, that is the worst
possible defect: it advertises the failure mode it exists to disprove.

Fixed, and the fix is committed to the clone. The patch ships with this
repo at **`docs/patches/proof-of-work-green-suite.patch`** so it survives
the sandbox:

- the fixture is committed, in the finder's real output shape, named after
  the historical run so the schema a reviewer sees is the real schema;
- the four run-file tests skip with a reason when it is absent (49 pass +
  4 skip on a checkout without it);
- `.gitignore` added — the repo had none, so `__pycache__` was untracked
  noise waiting for the next `git add -A`;
- the README's "Live runs (real output, not a demo)" heading overstated
  the evidence: the live run files are not committed, so the 288/289
  project counts are historical claims about files nobody can inspect.
  It says so now, and points at the command that produces fresh output.

**Not pushed.** The sandbox token is a fine-grained token without write
access to `proof-of-work` (`remote: Permission … denied`, HTTP 403). The
commit exists locally in `/tmp/pow` and as a patch, which is not durable.
**Owner action required:** apply the patch, or grant write access and ask
for it to be pushed.

## 10. FIX LOG: WHAT WAS ACTUALLY CHANGED

Items 1–13 of §7 are applied. Two commits:

| Commit | Scope |
|---|---|
| `3443767` | Items 1–8: code. `shed-bridge`, `handoff-core`, `calibration`, `rre`, `extractor`, `safe-run`, `dual-db`, `one-store`. |
| `cfb2af4` | Items 9–13: documents + `revenue/gig_hunter/`, `SECURITY.md`, `docs/CANONICAL_TOPOLOGY.md`, `docs/DEVICE_SANITIZATION.md`, `BUILD_STATE.md`. |

Test state, measured after the changes:

```
acls 35 | calibration 75 | dual-db 48 | extractor 43 | graph-engine 20
handoff-core 32 | observability 8 | one-store 32 | resilience 26
router-cascade 22 | rre 80 | safe-run 17 | shed-bridge 94 | simulation 42
triladderal 42 | xovei-router 30 | revenue/gig_hunter 65
= 646 passing, 14 skipped (each names a missing machine-local fixture)
```

Three things in §7 were resolved differently than written, and the
differences are deliberate:

1. **Item 2 was not a rewrite.** `handoff-core/agios/xovei.py` is now an
   adapter that imports `xovei_scoring` and raises if it is missing. There
   is no fallback and no second formula. The old file's `Candidate` keeps
   its defaults so existing call sites still compile, but
   `dependencies_ready` now defaults to **False** — the fail-closed value.
   Four routing tests had to start declaring it; that is the gate working,
   not a test being bent.
2. **Item 5 does not decode `.zst`.** It stops lying about `.zst`. Adding a
   zstd dependency to a stdlib-only extractor is a real trade-off; the
   report says the files are `skipped` with a reason, and the run file
   counts them separately. Implement the decoder when the corpus is
   actually ingested, not before.
3. **Item 8 skipped tests rather than fixing them.** They need corpus
   dumps that are not repository content. A skip that names the path it
   wanted is honest; a passing test that silently reads nothing is not.

### Corrections to this report's own earlier sections

- **§5.1 lists three topologies. There are four.** The fourth is the
  CONTINUITY MANIFEST v2.0 (HYDRA→ORACLE→NEXUS→SENTINEL→FORGE→STRIKE→VAULT),
  and it is the only one carrying real P&L ($455 and $66.09 net sales,
  STR/Days formulas, a fee schedule). It is now `docs/CANONICAL_TOPOLOGY.md`
  §1, and whether its stages become the system's vocabulary is marked
  FOUNDER DECISION.
- **§5.2 says writing the WP titles into `rre/phases.py` is a "can".** It is
  done, and `rre/tests/test_plan.py` pins all eight so the module cannot
  drift back to claiming the corpus is silent.
- **The "Lane B" lineage is not in this report at all.** Drive doc
  `AGIOS-Consolidation-ChatGPT-Chatlog-1` shows Lane B = the financial
  infrastructure (Friendly Bank, Leadership Matrix, Insurance Fund) and
  HackYourWealth = the consumer front-end. The original spec, `Lane B:
  Personal Finance App Features.pdf`, is **missing Section 5** in every
  copy. That spec is a consumer fintech product, not the AGIOS build, and
  it should not be merged into it. Not scheduled by this report.

### What is still open, and needs the owner

Nothing below is an engineering task until the owner decides.

1. **Adopt the CONTINUITY MANIFEST's seven stages, or retire them.**
   Without a ruling, the repo accumulates a fifth stage vocabulary.
2. **Keep or drop the resale/sanitization workflow.** Either answer is
   defensible; the false "zero forensic residue" claim is not. The
   procedure is now written correctly in `docs/DEVICE_SANITIZATION.md`.
3. **Grant write access to `proof-of-work`**, or apply the patch yourself.
   A public repo with a red suite is worse than a private one.
4. **Send one proposal.** Not a system, not a pipeline: run `gig_hunter`,
   pick one listing, send one proposal by hand. Everything in §4.4's
   de-scoped legs is a way to avoid this step, not an alternative to it.
