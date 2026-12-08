"""Workforce role definitions — the 14 roles from the standing spec.

Source: ``~/workspace/goals/agios-v1-core-build/hidden_files/
WORKFORCE_2026-12-08.md`` §2. Role id, name, spec class, lane, and
must-not-touch list are copied from that table verbatim in substance.
Inputs/outputs are the role's assignment as described in §2 and the
Batch 1 record (§8).

Capabilities: the spec table does not list per-role capabilities, so
each role's capability list is DERIVED from the role's own described
work (name + lane + assignment) and is labelled as such in the
template (``capabilities_source: "derived from role definition"``).
They are a starting declaration for the template, not a measured
profile — a worker's real capability levels are established by what
it actually does (cf. the assets profiler, which never invents a
capability an asset does not declare). The review-worker capability
minima from the persistent-workers research (§Q6: verify_tests 0.7,
verify_provenance 0.7, verify_readback 0.5, report_failure 0.7,
isolated_execution 0.5 hard-fail) apply to CHECKERS, not to producer
templates, and are therefore not copied into these templates.
"""

ROLE_IDS = (
    "W-GW-HTTP",
    "W-GW-MCP",
    "W-GW-SEC",
    "W-ROUTER",
    "W-TRI",
    "W-ACLS",
    "W-DEDUP",
    "W-OCR",
    "W-FOOTER",
    "W-CUTOVER",
    "W-BOOT",
    "W-LMARENA",
    "W-IP",
    "W-LOG",
)

LANES = ("gateway", "routing", "research", "corpus", "store",
         "continuity", "business")

# Spec classes (§1.1 of the spec): A = local AI workers, B = coding
# agents. C (MCP/tool workers) and D (workflow engines) are not used
# by any of the 14 roles.
CLASSES = ("A", "B")


def _caps(**levels):
    return [{"capability": name, "level": level}
            for name, level in levels.items()]


ROLES = {
    "W-GW-HTTP": {
        "role_id": "W-GW-HTTP",
        "name": "Gateway HTTP adapter engineering",
        "role_class": "B",
        "lane": "gateway",
        "inputs": ["amacg gateway code (service.py, operations.py)",
                   "gateway design docs"],
        "outputs": ["localhost-only HTTP adapter + tests"],
        "must_not_touch": ["Existing gateway files",
                           "any service_role key",
                           "anything beyond localhost"],
        "capabilities": _caps(http_adapter=0.7, gateway_dispatch=0.7,
                              local_service=0.7),
    },
    "W-GW-MCP": {
        "role_id": "W-GW-MCP",
        "name": "MCP-on-Edge-Functions design",
        "role_class": "A",
        "lane": "gateway",
        "inputs": ["AMACG design", "event 97 capability list",
                   "reconciliation gaps"],
        "outputs": ["MCP-on-Edge-Functions design document (draft only)"],
        "must_not_touch": ["Any deployment",
                           "production DDL",
                           "any assumed MCP endpoint"],
        "capabilities": _caps(mcp_design=0.7, edge_functions_design=0.7,
                              gateway_design=0.7),
    },
    "W-GW-SEC": {
        "role_id": "W-GW-SEC",
        "name": "Gateway security / RLS review",
        "role_class": "B",
        "lane": "gateway",
        "inputs": ["amacg gateway code", "RLS / scope design"],
        "outputs": ["security review + scope-enforcement module (new files)"],
        "must_not_touch": ["Existing gateway files (new files only)",
                           "live Supabase"],
        "capabilities": _caps(security_review=0.7, rls_review=0.7,
                              scope_enforcement=0.7),
    },
    "W-ROUTER": {
        "role_id": "W-ROUTER",
        "name": "Router / XOVEI calibration harness",
        "role_class": "B",
        "lane": "routing",
        "inputs": ["xovei-router scorer", "calibration loop",
                   "router-cascade"],
        "outputs": ["outcome-collection harness + tests"],
        "must_not_touch": ["Calibration weights/thresholds",
                           "auto-apply",
                           "any un-checked outcome"],
        "capabilities": _caps(router_calibration=0.7, xovei_scoring=0.7,
                              outcome_collection=0.7),
    },
    "W-TRI": {
        "role_id": "W-TRI",
        "name": "Tri-Ladderal research (options draft)",
        "role_class": "A",
        "lane": "research",
        "inputs": ["Tri-Ladderal corpus material", "Q2/Q6/E6 findings"],
        "outputs": ["definition options draft for the owner"],
        "must_not_touch": ["The definition decision (Roger's)",
                           "Q2/Q6/E6 adoption as decided"],
        "capabilities": _caps(triladderal_research=0.7, research=0.7,
                              options_drafting=0.7),
    },
    "W-ACLS": {
        "role_id": "W-ACLS",
        "name": "ACLS research (mechanism options draft)",
        "role_class": "A",
        "lane": "research",
        "inputs": ["ACLS corpus material", "SIDED/SIDID/TRIAD registry"],
        "outputs": ["mechanism options draft for the owner"],
        "must_not_touch": ["The mechanism decision (Roger's)",
                           "any invented expansion"],
        "capabilities": _caps(acls_research=0.7, research=0.7,
                              options_drafting=0.7),
    },
    "W-DEDUP": {
        "role_id": "W-DEDUP",
        "name": "Batch 3 content-hash dedup",
        "role_class": "B",
        "lane": "corpus",
        "inputs": ["Batch 3 text layer", "dual-db near_dup tool"],
        "outputs": ["content-hash dedup tool + tests (read-only)"],
        "must_not_touch": ["Any corpus file content (read-only)",
                           "the full ~19 GiB remainder in one run"],
        "capabilities": _caps(content_hash_dedup=0.7, corpus_read=0.7,
                              dual_db=0.7),
    },
    "W-OCR": {
        "role_id": "W-OCR",
        "name": "OCR options research (11 failed PDFs)",
        "role_class": "A",
        "lane": "corpus",
        "inputs": ["11 failed PDFs", "extractor failure records"],
        "outputs": ["OCR options document (draft only)"],
        "must_not_touch": ["Bulk OCR",
                           "any install",
                           "any corpus file or run DB"],
        "capabilities": _caps(ocr_research=0.7, pdf_analysis=0.7,
                              options_drafting=0.7),
    },
    "W-FOOTER": {
        "role_id": "W-FOOTER",
        "name": "Footer-strip cleanup pass",
        "role_class": "B",
        "lane": "corpus",
        "inputs": ["stored ChatGPT run atoms (copies only)",
                   "extractor footer measurements"],
        "outputs": ["footer-strip tool + tests + sample measurement"],
        "must_not_touch": ["The stored ChatGPT run DB / stored atoms "
                           "(copies only)"],
        "capabilities": _caps(footer_strip=0.7, extractor=0.7,
                              corpus_cleanup=0.7),
    },
    "W-CUTOVER": {
        "role_id": "W-CUTOVER",
        "name": "One-store cutover readiness",
        "role_class": "A",
        "lane": "store",
        "inputs": ["one-store DB", "dual-db state", "migration checks"],
        "outputs": ["cutover-readiness report (read-only)"],
        "must_not_touch": ["Cutover execution",
                           "agios_store.db",
                           "CANONICAL_STORE.json"],
        "capabilities": _caps(cutover_readiness=0.7, one_store=0.7,
                              store_verification=0.7),
    },
    "W-BOOT": {
        "role_id": "W-BOOT",
        "name": "Bootstrap / assets integration",
        "role_class": "B",
        "lane": "continuity",
        "inputs": ["bootstrap loop", "assets registry/profiler/triggers"],
        "outputs": ["bootstrap/assets integration loop + tests"],
        "must_not_touch": ["Existing bootstrap/ or assets/ files",
                           "the human approval gate",
                           "the ledger (no forged events)"],
        "capabilities": _caps(bootstrap=0.7, asset_integration=0.7,
                              loop_wiring=0.7),
    },
    "W-LMARENA": {
        "role_id": "W-LMARENA",
        "name": "LMArena workflow validation",
        "role_class": "A",
        "lane": "research",
        "inputs": ["LMArena/Arena public docs and API surface"],
        "outputs": ["workflow validation document"],
        "must_not_touch": ["Any sign-in, scrape, automation, or "
                           "reverse-engineered endpoint"],
        "capabilities": _caps(workflow_validation=0.7, research=0.7,
                              api_analysis=0.7),
    },
    "W-IP": {
        "role_id": "W-IP",
        "name": "IP / business-plan bump",
        "role_class": "A",
        "lane": "business",
        "inputs": ["IP-001 register v0.4", "MONEY_ROUTES",
                   "Apex Strategies plan"],
        "outputs": ["IP register draft (new file) + money-routes status"],
        "must_not_touch": ["v0.4 register (new file only)",
                           "P07 (stays open)",
                           "any invented valuation"],
        "capabilities": _caps(ip_inventory=0.7, business_plan=0.7,
                              money_routes=0.7),
    },
    "W-LOG": {
        "role_id": "W-LOG",
        "name": "Continuity logging",
        "role_class": "A",
        "lane": "continuity",
        "inputs": ["batch deliverables + triple-check records",
                   "staged payload conventions"],
        "outputs": ["staged continuity payloads file + backup note"],
        "must_not_touch": ["Live Supabase (staged payloads only)",
                           "any production write"],
        "capabilities": _caps(continuity_logging=0.7, staged_payloads=0.7,
                              backup_notes=0.7),
    },
}


def get_role(role_id):
    """One role definition dict, or None when the id is unknown."""
    return ROLES.get(role_id)


def list_roles():
    """All 14 role definitions, in spec order."""
    return [ROLES[role_id] for role_id in ROLE_IDS]
