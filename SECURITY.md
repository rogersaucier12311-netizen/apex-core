# SECURITY

Rules that constrain code in this repository. Each one exists because the
corpus records a failure, not because it is good practice in the abstract.

Status: written 2026-12-06. Owner rulings that this file depends on are
marked **FOUNDER DECISION** and are not settled by this document.

---

## 1. No secrets in the tree, ever

- No `.env`, no `.pem`/`.key`, no filled-in `config.py`, no database dumps,
  no plaintext credentials in any form. `BUILD_STATE.md` already states
  this rule; this file is where the code-side enforcement lives.
- `shed-bridge/firmware/config.py` ships placeholders only, and
  `firmware/main.py` **refuses to boot** on a placeholder password or on
  `LORA_KEY = None` unless `ALLOW_PLAINTEXT = True` is set deliberately.
  A node flashed from the shipped file fails loudly instead of coming up
  with a readable radio link.
- Rotate, do not document, exposed credentials. The corpus has two open
  incidents on this exact network:
  - **E-12** — one weak shed password triplicated across the Yi script,
    the `.ino`, and the DEPLOY script. Still open for rotation.
  - **E-13** — plaintext home-WiFi and AP passwords inside a DRV-B015 tar.
    Still open for rotation.
  Reference: `AGGREGATED_MASTER_FILE_V1.md` §2(l), §5(m). Recording a
  password's location is not the same as removing it.

## 2. The ledger is the audit trail; do not weaken it

- `cont.events` / `events` are hash-chained. `prev_hash` + `sha256` of the
  canonical envelope, `seq` gap-free. Anything that writes there must go
  through `_append_event` / `append_event`, never a bare `INSERT`.
- Event ids are **content-derived** (`evt_` + sha256(kind, payload, ts)),
  not random. A replayed ingest must be detectable, not duplicated.
- Routing decisions are recorded, never acted on. `score` is advisory:
  `authorization` stays `null` and `score_semantics` says so. See §3.

## 3. One scorer

- `xovei-router/xovei_scoring.py` is the only implementation of the score.
  `handoff-core/agios/xovei.py` is an **adapter** to it; it has no
  fallback and raises if the scorer is missing.
- `calibration/sentinel.py` carries a weights-parameterised mirror so the
  calibrator can evaluate a *proposed* weight set without mutating the
  scorer. The mirror is pinned to the real scorer by tests on every gate
  and on a random grid. A divergent mirror must stop the calibrator.
- The frozen golden set (`calibration/golden/golden_routing.json`) is a
  gate, not a suggestion: 14/14 candidate cases, safety-critical cases
  with **zero** tolerance. `handoff-core` now runs the same set.
- Never "fix" a golden mismatch by editing the fixture. Fix the code, or
  record an explicit owner ruling and bump the hash.

## 4. llama.cpp RPC mandate (from the Deebo bible, verbatim)

The corpus states that llama.cpp's RPC backend "operates entirely in
plaintext and lacks cryptographic authentication headers", allowing
"arbitrary remote code execution via tensor manipulation". Treat any RPC
endpoint as an unauthenticated remote code execution surface.

Therefore, if a cluster is ever built:

1. **Trusted VLAN only.** Never expose port 50052 to the LAN, the WAN, or
   the internet. No port forwarding, no tunnel, no "temporary" exception.
2. **`ufw` default-deny inbound on 50052**, with individual whitelist rules
   for master node IPs. Default deny is the baseline; the whitelist is the
   only way in.
3. **Bind to the master's address, not `0.0.0.0`**, where the build allows it.
4. **`-c` tensor cache is a file-write primitive.** An unauthenticated peer
   that can name a cache path can write a file. Keep the cache on a
   dedicated path owned by the service user, and never point it at a
   directory holding scripts, `~/.ssh`, or the ledger.
5. **Pin devices explicitly** with `CUDA_VISIBLE_DEVICES`. Do not let the
   scheduler discover peers. An unexpected GPU in the pool is an
   unexpected code path.
6. Nothing on the RPC path may hold a credential it would not hold anyway.

Rationale for putting this in the repo rather than a PDF: a rule that only
exists in a document nobody greps is not a control. This is the same class
of failure as `SHA256SUMS.json` with no verifier.

## 5. "Wipe" means verified erase or it is not claimed

Current documentation claims "zero forensic residue" for a machine that is
repartitioned, given a fresh OS, and powered off at setup. That is **not**
a wipe: it leaves the previous data recoverable on the underlying media.

Correct procedure for any device leaving this project's control:

1. `nvme sanitize` (NVMe) or `hdparm --security-erase` / ATA Secure Erase
   (SATA). These are the only operations that command the controller to
   erase cells.
2. Verify: read back for zeroes where the interface allows it, and keep the
   command output as evidence.
3. For encrypted volumes, destroy the key — but only if the media was
   encrypted from first write. Encrypting later does not erase the earlier
   plaintext.
4. Record the serial, the command, and the output in the resale log.

Until step 1 is done for a given device, the resale listing must not claim
the device is wiped.

**FOUNDER DECISION:** whether to keep the resale/sanitization workflow at
all, or drop it and sell devices as-is with the original data removed by the
buyer. Both are defensible; a false claim is not.

## 6. Network surfaces in this repo

- `shed-bridge/host/bridge_host.py` binds UDP on `0.0.0.0`. It accepts and
  logs **only** datagrams from the configured bridge address; anything else
  is counted and dropped, never written to the operational log.
  `--allow-any-source` exists for bench tests and is not a default.
- The LoRa link is the backchannel. It carries small JSON/telemetry, not
  bulk traffic (~5.5 kbps at SF7). Do not treat it as a data path.

## 7. Dependencies and execution

- `safe-run` is the only component allowed to spawn pipeline stages, and it
  refuses by default. Do not add a bypass.
- Stdlib-only is the default for new modules here. Every module that obeys
  it installs and runs anywhere; that is why 16 subprojects share one
  interpreter and no virtualenv.
- No `eval`, no `pickle.load` on untrusted input, no `shell=True` with
  interpolated data.

## 8. What this file does not cover

- Application-level auth (there is no server yet).
- Secret scanning in CI (there is no CI). **This is a gap, not a policy:**
  there is no workflow that checks for a committed key. Until one exists,
  review discipline is the only control, and `BUILD_STATE.md` §"Current
  rules" requires a secret scan before any push.

---

See `AUDIT_REPORT_2026-12-06.md` for the findings this file responds to and
`docs/CANONICAL_TOPOLOGY.md` for which of the corpus topologies is real.
