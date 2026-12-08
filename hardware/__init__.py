"""Hardware audit + optimizer package (WF2-03, Batch 2).

Read-only audit first; the optimizer PROPOSES changes only. Nothing in
this package applies a change to any machine. A separate review
mechanism gates any change.

Modules
-------
``audit``
    Collects host capabilities into a structured profile and writes
    ``hardware_profile.json`` (exact schema — a parallel worker's
    capacity gate consumes it; do not change the schema).
``optimizer``
    Takes a profile + a task description and produces structured change
    proposals (status always ``"proposed"``).
``research_hook``
    Gives the optimizer access to the RRE (Recursive Research Engine)
    in ``rre/``: it stages an RRE research run for an optimization
    question. It never fabricates findings — a staged run is a plan +
    empty checklist; the research itself is done by a researcher
    (human or agent) with ``rre check`` / ``rre report``.

Design notes
------------
* Stdlib-only Python 3. Runs on Windows (Lenovo) and degrades honestly
  on Android/Termux: anything it cannot read is reported as
  unavailable, never invented.
* This VM is NOT the Lenovo or the phone. Running the audit here
  measures the VM, not the target host. The runbook
  (``RUNBOOK_2026-12-08.md``) is the procedure for running it on the
  real hosts.
* The workers_max derivation rule lives in ``audit.py``
  (:func:`audit.derive_workers_max`) and is stated in ``README.md``.
"""
