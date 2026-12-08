"""AMACG gateway package: integrity verifiers, agent registry, audit log.

All functions take an explicit connection and never mutate anything
(the verifiers are strictly read-only; the registry/audit functions
that do write say so in their docstrings).
"""

from amacg.gateway.audit import ensure_audit_tables, log_action, verify_audit_chain
from amacg.gateway.integrity import (
    verify_checkpoint_chain,
    verify_event_chain,
    verify_references,
)
from amacg.gateway.registry import (
    check_permission,
    ensure_registry_tables,
    get_agent,
    grant_permission,
    list_agents,
    register_agent,
    revoke_agent,
    revoke_permission,
)

__all__ = [
    "ensure_audit_tables",
    "log_action",
    "verify_audit_chain",
    "verify_checkpoint_chain",
    "verify_event_chain",
    "verify_references",
    "check_permission",
    "ensure_registry_tables",
    "get_agent",
    "grant_permission",
    "list_agents",
    "register_agent",
    "revoke_agent",
    "revoke_permission",
]
