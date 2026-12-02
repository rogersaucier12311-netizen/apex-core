"""Markdown research-report writer for RRE v2.0.

Produces one report from a Checklist's recorded state: findings (grouped
by phase, then vector), sources consulted, open questions, per-vector
confidence notes, and — explicitly — the gaps: vectors and files with
zero findings. A report never claims coverage the checklist does not
have; uncovered items are listed, not hidden.

The report format is this module's decision: the corpus specifies no
report format. The section order follows the RRE v2.0 phase structure
(phases 1-8) and the "extractor" note's zero-loss aim (record what was
found, what was consulted, and what is still open).
"""

from datetime import date

from rre.checklist import aggregate_confidence
from rre.external import (
    DISAGREEMENTS,
    atom_attestation_summary,
    disagreements_for,
    entries_by_id,
)
from rre.phases import NAMED_VECTOR_FAMILIES, PHASES, VECTORS


def build_report(checklist):
    """Return the Markdown report text for a Checklist."""
    plan = checklist.plan
    summary = checklist.status_summary()
    cov = checklist.coverage()
    lines = []
    lines.append("# RRE v2.0 Research Report: %s" % plan.topic)
    lines.append("")
    lines.append("**Scope:** %s" % plan.scope)
    lines.append("**RRE version:** %s (8-phase structure; see README.md for the v2.7.0 note)" % plan.rre_version)
    lines.append("**Plan created:** %s" % plan.created)
    lines.append("**Report date:** %s" % date.today().isoformat())
    lines.append(
        "**Status:** %d/%d phases complete; %d findings; %d/%d vectors with findings; %d open questions"
        % (
            summary["phases_complete"],
            summary["phases_total"],
            summary["findings_total"],
            summary["vectors_with_findings"],
            summary["vectors_total"],
            summary["open_questions"],
        )
    )
    lines.append("")

    # -- findings, phase by phase -------------------------------------------
    lines.append("## Findings by phase")
    lines.append("")
    for phase in PHASES:
        pid = phase["id"]
        state = checklist.phases[pid]
        lines.append("### Phase %d — %s (%s)" % (pid, phase["name"], state["status"]))
        lines.append("")
        lines.append("_Purpose: %s_" % phase["purpose"])
        lines.append("")
        if not state["findings"]:
            lines.append("No findings recorded in this phase.")
            lines.append("")
            continue
        by_vector = {}
        for f in state["findings"]:
            by_vector.setdefault(f["vector"], []).append(f)
        for vector in sorted(by_vector):
            findings = by_vector[vector]
            lines.append(
                "**%s** — %d finding(s), confidence: %s"
                % (vector, len(findings), aggregate_confidence(findings))
            )
            for f in findings:
                src = " (source: %s)" % f["source"] if f.get("source") else ""
                lines.append("- %s [confidence: %s]%s" % (f["text"], f["confidence"], src))
            lines.append("")

    # -- vector coverage ------------------------------------------------------
    lines.append("## Vector coverage")
    lines.append("")
    lines.append(
        "%d of %d vectors in the plan's coverage set have at least one finding."
        % (cov["vectors_with_findings"], cov["vectors_total"])
    )
    lines.append("")
    lines.append("| Vector | Findings | Confidence |")
    lines.append("| --- | ---: | --- |")
    all_vectors = list(VECTORS)
    for fam in NAMED_VECTOR_FAMILIES:
        if fam not in all_vectors:
            all_vectors.append(fam)
    # Only rows for vectors in the plan (or cited in findings) keep the table honest.
    plan_vectors = set(plan.vectors)
    cited = set()
    for state in checklist.phases.values():
        for f in state["findings"]:
            cited.add(f["vector"])
    for vector in all_vectors:
        if vector not in plan_vectors and vector not in cited:
            continue
        findings = [
            f
            for state in checklist.phases.values()
            for f in state["findings"]
            if f["vector"] == vector
        ]
        lines.append(
            "| %s | %d | %s |" % (vector, len(findings), aggregate_confidence(findings))
        )
    lines.append("")
    uncovered = checklist.uncovered_vectors()
    if uncovered:
        lines.append("**Vectors with no findings (gap):** %s" % ", ".join(uncovered))
        lines.append("")
    else:
        lines.append("**No vector gaps:** every vector in the plan has at least one finding.")
        lines.append("")

    # -- file coverage --------------------------------------------------------
    lines.append("## File coverage")
    lines.append("")
    consulted_files = set()
    for src in checklist.sources_consulted:
        consulted_files.add(src)
    files_touched = [f for f in plan.files if f in consulted_files]
    lines.append(
        "Plan covers %d of the 46 RRE files (%s). %d named as consulted sources."
        % (len(plan.files), ", ".join(plan.files) if len(plan.files) <= 10 else "see plan JSON", len(files_touched))
    )
    not_named = [f for f in plan.files if f not in consulted_files]
    if not_named:
        lines.append("")
        lines.append("**Files in the plan not named as consulted sources (gap):** %s" % ", ".join(not_named))
        lines.append("")

    # -- sources ---------------------------------------------------------------
    lines.append("## Sources consulted")
    lines.append("")
    if checklist.sources_consulted:
        for src in checklist.sources_consulted:
            lines.append("- %s" % src)
    else:
        lines.append("No sources recorded as consulted yet. (Plan source classes: %s.)" % ", ".join(plan.sources))
    lines.append("")

    # -- open questions ---------------------------------------------------------
    lines.append("## Open questions")
    lines.append("")
    if checklist.open_questions:
        for q in checklist.open_questions:
            phase = " (phase %s)" % q["phase"] if q.get("phase") else ""
            lines.append("- %s%s" % (q["text"], phase))
    else:
        lines.append("None recorded.")
    lines.append("")

    # -- confidence notes --------------------------------------------------------
    lines.append("## Confidence notes")
    lines.append("")
    lines.append(
        "Confidence scale (this module's decision — the corpus specifies none): "
        "high / medium / low / unassessed. Per-vector confidence is the lowest "
        "confidence among that vector's findings, so a single unassessed finding "
        "keeps the vector at 'unassessed'. Vectors with no findings are "
        "'unassessed' by definition, not by judgement."
    )
    lines.append("")
    low = []
    for state in checklist.phases.values():
        for f in state["findings"]:
            if f["confidence"] in ("low", "unassessed"):
                low.append(f)
    if low:
        lines.append("%d finding(s) are low-confidence or unassessed:" % len(low))
        for f in low:
            lines.append("- [%s] %s (%s)" % (f["vector"], f["text"], f["confidence"]))
        lines.append("")
    else:
        lines.append("No low-confidence or unassessed findings.")
        lines.append("")

    lines.append("## Corpus caveats")
    lines.append("")
    lines.append(
        "- The 45-vector inventory is unverified: the corpus names 14 vector "
        "families but gives no V-number for any of them, and the master file "
        "records 'No complete numbered vector inventory found' (L2 §3 row 15). "
        "Vector numbers in this report are slots (V1-V45), not corpus facts."
    )
    lines.append(
        "- The 8 white papers in the 46-file map are not enumerated in the "
        "corpus; they appear here as WP-1..WP-8 with no titles."
    )
    lines.append(
        "- FILE 08, 09, 25 and 28 are not named in the corpus; see the plan JSON."
    )
    lines.append(
        "- RRE v2.7.0 (the extraction prompt, Aug 2026) is a different artefact "
        "from the v2.0 8-phase structure implemented here; do not merge the versions."
    )
    lines.append("")
    lines.append("### Dual-database atom attestation")
    lines.append("")
    lines.append(atom_attestation_summary())
    lines.append("")

    # -- external prior art ----------------------------------------------------
    lines.append("## External prior art consulted")
    lines.append("")
    entries = entries_by_id(plan.external)
    if not entries:
        lines.append(
            "None. This plan was generated with `--external none`: the run draws "
            "on the corpus only. That is an explicit, recorded choice — see the "
            "plan JSON (`external_prior_art: []`)."
        )
        lines.append("")
    else:
        lines.append(
            "Prior art retrieved from the public web on 2026-12-02 "
            "(see `rre/external.py` for full summaries and corpus relations):"
        )
        lines.append("")
        for e in entries:
            lines.append(
                "- **%s** (%s) — %s" % (e["name"], e["corpus_relation"], e["url"])
            )
            lines.append("  %s" % e["summary"])
        lines.append("")

    lines.append("## Corpus vs external — disagreements")
    lines.append("")
    disagreements = disagreements_for(plan.external) if plan.external else DISAGREEMENTS
    lines.append(
        "Where the corpus and external sources disagree, this report states both "
        "positions. The tool follows the corpus structure and records the external "
        "position as an open question — it does not silently adopt it."
        if plan.external
        else
        "This plan consulted no external prior art, so the disagreements below are "
        "shown in full for reference: they are what an externally-grounded run "
        "would have to reckon with."
    )
    lines.append("")
    for d in disagreements:
        lines.append("### %s — %s" % (d["id"], d["title"]))
        lines.append("")
        lines.append("**Corpus:** %s" % d["corpus_position"])
        lines.append("")
        lines.append("**External:** %s" % d["external_position"])
        lines.append("")
        lines.append("**Resolution in this tool:** %s" % d["resolution"])
        lines.append("")
    return "\n".join(lines)


def write_report(checklist, path):
    """Write the report to path; return the report text."""
    text = build_report(checklist)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return text
