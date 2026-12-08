#!/usr/bin/env python3
"""Role definitions for AGIOS workspaces.

The 14 roles are taken verbatim from the workforce standing spec
(``~/workspace/goals/agios-v1-core-build/hidden_files/WORKFORCE_2026-12-08.md``
§2). They are NOT redefined here: this module is a machine-readable
copy of that table, so the workspace factory can validate that a
member's role exists and belongs to the right lane. If the spec
changes, this table changes with it — never the other way round.

Each role: id, name, spec class (§1.1 of the spec), lane, and what
the role must NOT touch.
"""

ROLES = (
    {
        "id": "W-GW-HTTP",
        "name": "Gateway HTTP adapter engineering",
        "class": "B",
        "lane": "gateway",
        "must_not_touch": "Existing gateway files; any service_role key; "
                          "anything beyond localhost",
    },
    {
        "id": "W-GW-MCP",
        "name": "MCP-on-Edge-Functions design",
        "class": "A",
        "lane": "gateway",
        "must_not_touch": "Any deployment; production DDL; "
                          "any assumed MCP endpoint",
    },
    {
        "id": "W-GW-SEC",
        "name": "Gateway security / RLS review",
        "class": "B",
        "lane": "gateway",
        "must_not_touch": "Existing gateway files (new files only); "
                          "live Supabase",
    },
    {
        "id": "W-ROUTER",
        "name": "Router / XOVEI calibration harness",
        "class": "B",
        "lane": "routing",
        "must_not_touch": "Calibration weights/thresholds; auto-apply; "
                          "any un-checked outcome",
    },
    {
        "id": "W-TRI",
        "name": "Tri-Ladderal research (options draft)",
        "class": "A",
        "lane": "research",
        "must_not_touch": "The definition decision (Roger's); "
                          "Q2/Q6/E6 adoption as decided",
    },
    {
        "id": "W-ACLS",
        "name": "ACLS research (mechanism options draft)",
        "class": "A",
        "lane": "research",
        "must_not_touch": "The mechanism decision (Roger's); "
                          "any invented expansion",
    },
    {
        "id": "W-DEDUP",
        "name": "Batch 3 content-hash dedup",
        "class": "B",
        "lane": "corpus",
        "must_not_touch": "Any corpus file content (read-only); "
                          "the full ~19 GiB remainder in one run",
    },
    {
        "id": "W-OCR",
        "name": "OCR options research (11 failed PDFs)",
        "class": "A",
        "lane": "corpus",
        "must_not_touch": "Bulk OCR; any install; "
                          "any corpus file or run DB",
    },
    {
        "id": "W-FOOTER",
        "name": "Footer-strip cleanup pass",
        "class": "B",
        "lane": "corpus",
        "must_not_touch": "The stored ChatGPT run DB / stored atoms "
                          "(copies only)",
    },
    {
        "id": "W-CUTOVER",
        "name": "One-store cutover readiness",
        "class": "A",
        "lane": "store",
        "must_not_touch": "Cutover execution; agios_store.db; "
                          "CANONICAL_STORE.json",
    },
    {
        "id": "W-BOOT",
        "name": "Bootstrap / assets integration",
        "class": "B",
        "lane": "continuity",
        "must_not_touch": "Existing bootstrap/ or assets/ files; "
                          "the human approval gate; "
                          "the ledger (no forged events)",
    },
    {
        "id": "W-LMARENA",
        "name": "LMArena workflow validation",
        "class": "A",
        "lane": "research",
        "must_not_touch": "Any sign-in, scrape, automation, or "
                          "reverse-engineered endpoint",
    },
    {
        "id": "W-IP",
        "name": "IP / business-plan bump",
        "class": "A",
        "lane": "business",
        "must_not_touch": "v0.4 register (new file only); "
                          "P07 (stays open); any invented valuation",
    },
    {
        "id": "W-LOG",
        "name": "Continuity logging",
        "class": "A",
        "lane": "continuity",
        "must_not_touch": "Live Supabase (staged payloads only); "
                          "any production write",
    },
)

LANES = ("gateway", "routing", "research", "corpus", "store",
         "continuity", "business")

WORKSPACE_KINDS = ("lab", "review")

_ROLE_BY_ID = {role["id"]: role for role in ROLES}


def get_role(role_id):
    """One role dict from the spec table, or None when unknown."""
    return _ROLE_BY_ID.get(role_id)


def role_ids():
    """The 14 role ids, in spec order."""
    return [role["id"] for role in ROLES]
