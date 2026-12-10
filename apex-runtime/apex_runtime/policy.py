"""Deterministic, deny-by-default policy evaluation for ALAR."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional
import fnmatch, hashlib, json, time

class Outcome(str, Enum):
    ALLOW = "allow"
    APPROVAL_REQUIRED = "approval_required"
    DENY = "deny"

@dataclass(frozen=True)
class ActionRequest:
    actor_id: str
    operation: str
    target: str
    purpose: str
    plan: dict
    workspace: Optional[str] = None
    network_host: Optional[str] = None
    data_classification: str = "internal"
    environment: str = "local"
    @property
    def plan_hash(self) -> str:
        raw = json.dumps(self.plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

@dataclass(frozen=True)
class Approval:
    approver_id: str
    actor_id: str
    operation: str
    target: str
    plan_hash: str
    expires_at: int
    nonce: str
    consumed: bool = False

@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reasons: tuple[str, ...]
    policy_version: str
    plan_hash: str

@dataclass
class Policy:
    """Small policy kernel. No execution is performed by this class."""
    version: str = "1.0.0"
    workspace_roots: list[str] = field(default_factory=list)
    readable_roots: list[str] = field(default_factory=list)
    allowed_network_hosts: list[str] = field(default_factory=list)
    allowed_operations: set[str] = field(default_factory=lambda: {"read", "write_workspace", "inspect_git"})
    approval_operations: set[str] = field(default_factory=lambda: {"write_outside_workspace", "run_test", "create_branch", "install_dependency", "git_commit", "git_push", "connector_write", "publish", "deploy", "delete", "secret_access", "restricted_data_access", "change_policy", "change_identity", "execute_external"})
    denied_operations: set[str] = field(default_factory=lambda: {"disable_audit", "tamper_audit", "bypass_sandbox", "exfiltrate_secret"})
    protected_globs: list[str] = field(default_factory=lambda: ["**/.git/**", "**/.env", "**/.env.*", "**/*secret*", "**/*credential*", "**/auth.json", "**/id_rsa*", "**/*.pem", "**/*.key", "**/continuity.db"])
    max_workers: int = 3
    max_task_runtime_seconds: int = 900
    max_output_bytes: int = 2_000_000
    require_approval_for_unknown: bool = True
    @staticmethod
    def _within(path: str, roots: Iterable[str]) -> bool:
        try:
            candidate = Path(path).expanduser().resolve(strict=False)
            for root in roots:
                base = Path(root).expanduser().resolve(strict=False)
                if candidate == base or base in candidate.parents: return True
        except (OSError, RuntimeError): return False
        return False
    def evaluate(self, request: ActionRequest, approval: Optional[Approval] = None, now_epoch: Optional[int] = None) -> Decision:
        now = int(time.time()) if now_epoch is None else now_epoch
        op = request.operation
        if not request.actor_id.strip() or not request.purpose.strip():
            return Decision(Outcome.DENY, ("actor_id and purpose are required",), self.version, request.plan_hash)
        if request.data_classification not in {"public", "internal", "confidential", "restricted", "regulated", "secret"}:
            return Decision(Outcome.APPROVAL_REQUIRED, ("unknown data classification requires review",), self.version, request.plan_hash)
        if op in self.denied_operations:
            return Decision(Outcome.DENY, (f"operation is explicitly prohibited: {op}",), self.version, request.plan_hash)
        if request.data_classification in {"restricted", "regulated", "secret"} and op != "read_metadata":
            return Decision(Outcome.APPROVAL_REQUIRED, (f"classification {request.data_classification} requires a separate controlled-access workflow",), self.version, request.plan_hash)
        if op == "read":
            if not self._within(request.target, self.readable_roots + self.workspace_roots):
                return Decision(Outcome.DENY, ("read target is outside declared readable roots",), self.version, request.plan_hash)
            if self._is_protected(request.target):
                return Decision(Outcome.APPROVAL_REQUIRED, ("target matches a protected-path rule",), self.version, request.plan_hash)
        elif op == "write_workspace":
            if not self._within(request.target, self.workspace_roots):
                return Decision(Outcome.DENY, ("write target is outside declared workspace roots",), self.version, request.plan_hash)
            if self._is_protected(request.target):
                return Decision(Outcome.DENY, ("writes to protected paths are prohibited",), self.version, request.plan_hash)
        elif op in {"inspect_git", "create_branch"}:
            if not self._within(request.target, self.workspace_roots):
                return Decision(Outcome.DENY, ("Git operation target is outside declared workspace roots",), self.version, request.plan_hash)
        elif op == "network":
            host = (request.network_host or "").lower().rstrip(".")
            if not host or host not in {h.lower().rstrip(".") for h in self.allowed_network_hosts}:
                return Decision(Outcome.APPROVAL_REQUIRED, ("network destination is not on the exact-host allowlist",), self.version, request.plan_hash)
        elif op not in self.allowed_operations and op not in self.approval_operations:
            if self.require_approval_for_unknown:
                return Decision(Outcome.APPROVAL_REQUIRED, (f"unknown operation requires explicit review: {op}",), self.version, request.plan_hash)
            return Decision(Outcome.DENY, (f"unknown operation: {op}",), self.version, request.plan_hash)
        if op in self.approval_operations:
            if approval is None:
                return Decision(Outcome.APPROVAL_REQUIRED, (f"human approval required for {op}",), self.version, request.plan_hash)
            valid = (not approval.consumed and approval.expires_at >= now and approval.actor_id == request.actor_id and approval.operation == op and approval.target == request.target and approval.plan_hash == request.plan_hash and bool(approval.approver_id.strip()) and bool(approval.nonce.strip()))
            if not valid:
                return Decision(Outcome.DENY, ("approval is expired, consumed, incomplete, or does not match the exact action plan",), self.version, request.plan_hash)
            return Decision(Outcome.ALLOW, ("exact-plan approval verified; caller must atomically consume approval before dispatch", "action is within the declared policy boundary"), self.version, request.plan_hash)
        return Decision(Outcome.ALLOW, ("action is within the declared policy boundary",), self.version, request.plan_hash)
    def _is_protected(self, path: str) -> bool:
        candidate = Path(path).expanduser()
        try:
            variants = {str(candidate), str(candidate.resolve(strict=False))}
        except (OSError, RuntimeError):
            return True  # fail closed if path resolution is ambiguous
        normalized = [value.replace("\\", "/") for value in variants]
        return any(fnmatch.fnmatch(value, pattern) or fnmatch.fnmatch(value, pattern.lstrip("*/"))
                   for value in normalized for pattern in self.protected_globs)
