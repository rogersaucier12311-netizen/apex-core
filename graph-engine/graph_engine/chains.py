"""Chains: an ordered list of atoms materialized as a single composite atom.

This is the working core of the AAGE idea Roger stated on 2026-10-15 --
"chains stored and reusable as a single atom" -- in minimal real form:

* a chain is an ordered list of atom ids;
* materializing it creates a composite atom with atom_type ``"chain"``,
  its own stable id, and the member list recorded in its content;
* the composite atom is stored alongside ordinary atoms and is
  retrievable by the same ``get_atom`` -- downstream code (router,
  dual-DB) can treat a chain exactly like any other atom.

What this is NOT (see README.md): the full AAGE. No 4-quadrant atoms,
no 32-integration model, no port/connector/adapter machinery -- those
are SPECIFIED in the AAGE contract v0.1.0 (ChatGPT-side, report-only;
ABSENT from the connected corpus) and are not built here.
"""

from __future__ import annotations

import hashlib
import json

from .atoms import content_hash, utc_now_iso

CHAIN_TYPE = "chain"


def chain_id(member_ids):
    """Stable chain id: ``"chain_" + sha256_hex(joined member ids)[:16]``.

    The digest is over the *ordered* member list (one id per line), so
    the same members in the same order always give the same id, and a
    different order gives a different id -- a chain is an ordered thing.
    """
    joined = "\n".join(member_ids)
    return "chain_" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def make_chain_atom(member_ids, run_id=""):
    """Build the composite atom dict for an ordered member list.

    The member list is recorded in ``content`` as canonical JSON so the
    chain is self-describing; ``content_hash`` is the SHA-256 of that
    content, exactly as for ordinary atoms. ``source_path`` names the
    engine that minted the chain, not a document.
    """
    if len(member_ids) < 2:
        raise ValueError("a chain needs at least 2 members, got %d"
                         % len(member_ids))
    if len(set(member_ids)) != len(member_ids):
        raise ValueError("chain members must be distinct ids")
    content = json.dumps({"members": list(member_ids)}, sort_keys=True)
    return {
        "id": chain_id(member_ids),
        "content": content,
        "content_hash": content_hash(content),
        "atom_type": CHAIN_TYPE,
        "source_path": "graph-engine:chain",
        "source_sha256": hashlib.sha256(
            "\n".join(member_ids).encode("utf-8")).hexdigest(),
        "source_offset": 0,
        "run_id": run_id,
        "extracted_at": utc_now_iso(),
        "quality": {"defensive": False, "reason": None},
    }


def materialize_chain(graph, member_ids, run_id=""):
    """Materialize a chain inside a graph and return the composite atom.

    Every member must already be an atom in the graph. The composite
    atom is added to the graph as a node, and each member gets a
    ``mentions`` edge pointing at the chain (members reference the chain
    they belong to). Re-materializing the same ordered list returns the
    same atom (same id) -- materialization is idempotent.
    """
    for member in member_ids:
        if graph.get_atom(member) is None:
            raise ValueError("materialize_chain: unknown member %r" % member)
    chain = make_chain_atom(member_ids, run_id=run_id)
    graph.add_atom(chain)
    for member in member_ids:
        graph.add_edge(member, chain["id"], "mentions")
    return chain
