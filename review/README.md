# review/ — Hardware-Change Review Mechanism (WF2-04, Batch 2)

No hardware / operating-capability change is applied without the same
triple-check the workers use. This package is that mechanism.

## Terminology (owner ruling, Dec 8 ~14:00 EST)

"Interphase" is a typo for **"interface"**. Two distinct interfaces,
do not merge them: (a) the SIDED/SIDID interface, part of the
Tri-Ladderal system; (b) the gateway/continuity interface, how the
assets access and work with the mechanisms and backup/storage
locations. This mechanism concerns **(b)**. See the design note §0.

## Modules

| Module | Purpose |
|---|---|
| `proposal.py` | Proposal record + status state machine (transitions only, never delete). `applied-never-in-this-batch` is unreachable by design. |
| `clearance.py` | Default-deny clearance registry (`review.enter`, `review.move`, `review.hw`, `review.restricted`). SQLite. |
| `workspace.py` | Review workspace layout + clearance-checked entry; hardware cases under `hw/`. |
| `sandbox.py` | Thin T1 sandbox adapter (fresh scratch dir, inputs only, scrubbed env, timeout, 1 MiB output cap, JSONL run log). Converges with WF2-05's factory sandbox in Batch 3 — see the module docstring. |
| `checks.py` | Named, evidence-carrying review checks. |
| `approval.py` | Exact-plan approval records. A failed check blocks approval in code. |
| `triple_check.py` | Orchestrator: two independent reviewers + human gate (spec §4). |

## Use

```python
from review.triple_check import TripleCheck

flow = TripleCheck("/path/to/review-workspace-root")

# 1. submit (producer)
proposal = flow.submit({
    "change": "Replace the Lenovo's failing HDD with an SSD",
    "target_host": "lenovo-aio",
    "rationale": "HDD SMART errors; boot times over 4 minutes",
    "expected_benefit": "Faster boot, no data-loss risk from the failing drive",
    "risk": "Cloning may fail mid-copy; the SSD could be DOA",
    "rollback": "Swap the old HDD back in and restore from the clone image",
    "research_refs": ["hardware/audit.py profile for lenovo-aio"],
    "submitted_by": "WF2-03",
})

# 2. coordinator grants clearance (owner-granted in production)
flow.clearance.grant("rev-a", "review.enter", granted_by="owner")
flow.clearance.grant("rev-a", "review.hw", granted_by="owner")
flow.clearance.grant("rev-b", "review.enter", granted_by="owner")
flow.clearance.grant("rev-b", "review.hw", granted_by="owner")

# 3. start review, record two independent verdicts, human gate
flow.start_review(proposal["proposal_id"], ["rev-a", "rev-b"], coordinator="pax")
flow.record_verdict(proposal["proposal_id"], "rev-a",
                    sandbox_command=["python3", "-c", "print('verify ok')"])
flow.record_verdict(proposal["proposal_id"], "rev-b")
approval = flow.finalize(proposal["proposal_id"], actor="roger",
                         rationale="Risk and rollback are sound; proceed to the application step when scheduled.")
```

## What this package deliberately does NOT do

There is **no `apply()` path**. Nothing here applies a hardware
change, executes a change, or writes to any host. An `approved`
proposal is a reviewed proposal awaiting a later, owner-approved
application step that does not exist in this batch. `tests/test_no_apply.py`
asserts this structurally.

## Tests

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s review/tests -v
```

## Design note

`HARDWARE_CHANGE_REVIEW_DESIGN_2026-12-08.md` — the (a)-vs-(b)
comparison, the hybrid recommendation, the WF2-05 convergence
point, and the honest limits.
