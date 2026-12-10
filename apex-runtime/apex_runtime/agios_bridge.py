"""Read-only-by-default integration bridge to existing AGIOS registries and AMACG.

This module deliberately adapts existing authority systems rather than
creating a second workforce, workspace, or canonical continuity authority.
No process, model, connector, or network action is performed here.
"""
from __future__ import annotations
from typing import Callable, Any
from .control_plane import AuthorizationError, NotFoundError, canonical_json
import hashlib

CORE_READ_OPERATIONS = frozenset({"continuity.retrieve", "task.discover", "source.retrieve"})
STORAGE_READ_OPERATIONS = frozenset({"storage.retrieve", "storage.verify"})
WRITE_OPERATIONS = frozenset({
    "finding.register", "task.update.propose", "task.update.apply",
    "event.append", "checkpoint.create", "handoff.create",
    "handoff.accept", "handoff.complete", "storage.replicate",
    "storage.snapshot",
})
# Every current AMACG write path records or changes canonical continuity state.
# Keep all writes behind the independent CIPS gate until the authenticated
# append gateway and integrity controls are production-verified.
CONTINUITY_MUTATIONS = WRITE_OPERATIONS
SANDBOX_RUN_KINDS = frozenset({"producer_test", "review_verify", "continuity_dryrun"})

class AGIOSIntegrationBridge:
    """Dependency-injected bridge for the existing workforce/workspaces/AMACG assets.

    Inject existing objects/functions:
      * worker_registry: workforce.registry.WorkerRegistry
      * workspace_loader: workspaces.factory.load_manifest or equivalent
      * clearance_checker: workspaces.clearance.check_clearance wrapper
      * scope_authorizer: amacg.gateway.scope_enforcement.authorize
      * core_dispatch: amacg.gateway.service.dispatch
      * storage_dispatch: amacg.storage.dispatch.storage_dispatch

    The scope authorizer must return (allowed, deny_reason). Missing
    authorization dependencies fail closed. Write dispatch requires a
    separate exact-action approval verifier; continuity mutations also
    require an independent CIPS/AMACG continuity gate.
    """
    def __init__(self, worker_registry=None, workspace_loader=None,
                 clearance_checker=None, scope_authorizer=None,
                 core_dispatch=None, storage_dispatch=None,
                 approval_verifier=None, continuity_write_gate=None):
        self.worker_registry = worker_registry
        self.workspace_loader = workspace_loader
        self.clearance_checker = clearance_checker
        self.scope_authorizer = scope_authorizer
        self.core_dispatch = core_dispatch
        self.storage_dispatch = storage_dispatch
        self.approval_verifier = approval_verifier
        self.continuity_write_gate = continuity_write_gate

    def inspect_worker(self, worker_id: str, required_capabilities=(),
                       expected_role: str|None=None) -> dict:
        if self.worker_registry is None:
            raise AuthorizationError("AGIOS workforce registry adapter is not configured")
        worker = self.worker_registry.get_worker(worker_id)
        if not worker:
            raise NotFoundError("worker is not present in the canonical workforce registry")
        if worker.get("status") != "active":
            raise AuthorizationError("worker must be active in the canonical workforce registry")
        role = worker.get("role_id") or worker.get("role")
        if expected_role and role != expected_role:
            raise AuthorizationError("worker role does not match the role contract")
        capabilities = set(worker.get("capabilities") or [])
        if not set(required_capabilities).issubset(capabilities):
            raise AuthorizationError("worker capability set does not satisfy the requested contract")
        return {
            "worker_id": worker_id,
            "role_id": role,
            "status": worker.get("status"),
            "capabilities": sorted(capabilities),
            "template_version": worker.get("template_version"),
            "provenance": worker.get("provenance"),
            "authority": "AGIOS workforce registry",
            "execution": "NOT_PERFORMED",
        }

    def inspect_workspace(self, workspace_name: str, agent_id: str,
                          clearance: str, scope: str="*") -> dict:
        if self.workspace_loader is None or self.clearance_checker is None:
            raise AuthorizationError("AGIOS workspace/clearance adapters are not configured")
        manifest = self.workspace_loader(workspace_name)
        if not manifest:
            raise NotFoundError("workspace is not registered")
        if not self.clearance_checker(agent_id, clearance, scope):
            raise AuthorizationError("workspace clearance denied")
        return {
            "workspace": workspace_name,
            "kind": manifest.get("kind"),
            "lanes": manifest.get("lanes", []),
            "teams": manifest.get("teams", []),
            "clearance": clearance,
            "scope": scope,
            "authority": "AGIOS workspaces registry and clearance store",
            "execution": "NOT_PERFORMED",
        }

    def _authorize_scope(self, conn, agent_id: str, operation: str,
                         workstream_id: str|None):
        if self.scope_authorizer is None:
            raise AuthorizationError("AMACG per-workstream scope authorizer is not configured")
        decision = self.scope_authorizer(conn, agent_id, operation, workstream_id)
        allowed = decision[0] if isinstance(decision, tuple) else bool(decision)
        if not allowed:
            reason = decision[1] if isinstance(decision, tuple) and len(decision)>1 else "scope_denied"
            raise AuthorizationError("AMACG denied operation scope: %s" % reason)

    def dispatch_read(self, conn, agent_id: str, operation: str,
                      params: dict|None=None):
        """Dispatch only explicitly read-oriented AMACG operations."""
        if operation not in CORE_READ_OPERATIONS | STORAGE_READ_OPERATIONS:
            raise AuthorizationError("operation is not in the bridge read allowlist")
        if not isinstance(params or {}, dict):
            raise ValueError("params must be an object")
        call_params=dict(params or {})
        self._authorize_scope(conn,agent_id,operation,call_params.get("workstream_id"))
        if operation in STORAGE_READ_OPERATIONS:
            if self.storage_dispatch is None:
                raise AuthorizationError("AMACG storage dispatcher is not configured")
            return self.storage_dispatch(conn,agent_id,operation,call_params)
        if self.core_dispatch is None:
            raise AuthorizationError("AMACG core dispatcher is not configured")
        return self.core_dispatch(conn,agent_id,operation,call_params)

    def dispatch_approved_write(self, conn, agent_id: str, operation: str,
                                params: dict, approval_receipt: dict,
                                policy_version: str, environment_id: str,
                                target: str, plan_hash: str):
        """Dispatch a canonical write only after independent approval and CIPS gate.

        Continuity mutations remain blocked unless the independent CIPS
        gate is configured and returns true. This does not bypass AMACG's
        own agent permission, separation-of-duties, integrity or scope
        checks; those are evaluated again by the existing gateway.
        """
        if operation not in WRITE_OPERATIONS:
            raise AuthorizationError("operation is not a registered AMACG write")
        if self.approval_verifier is None:
            raise AuthorizationError("independent exact-action approval verifier is not configured")
        request={"actor_id":agent_id,"operation":operation,"target":target,
                 "plan_hash":plan_hash,"policy_version":policy_version,
                 "environment_id":environment_id,"approval_receipt":approval_receipt}
        if not self.approval_verifier(request):
            raise AuthorizationError("exact-action approval receipt was not verified")
        if operation in CONTINUITY_MUTATIONS:
            if self.continuity_write_gate is None or not self.continuity_write_gate(request):
                raise AuthorizationError("CIPS-001/AMACG continuity write gate is not satisfied")
        if not isinstance(params,dict):
            raise ValueError("params must be an object")
        self._authorize_scope(conn,agent_id,operation,params.get("workstream_id"))
        if operation.startswith("storage."):
            if self.storage_dispatch is None:
                raise AuthorizationError("AMACG storage dispatcher is not configured")
            return self.storage_dispatch(conn,agent_id,operation,params)
        if self.core_dispatch is None:
            raise AuthorizationError("AMACG core dispatcher is not configured")
        return self.core_dispatch(conn,agent_id,operation,params)

    @staticmethod
    def plan_sandbox_run(workspace_name: str, command: list[str],
                         run_kind: str="producer_test", inputs: dict|None=None,
                         allow_network: bool=False) -> dict:
        """Produce a hash-bound T1 run plan; never invoke the sandbox."""
        if not workspace_name or not isinstance(workspace_name,str):
            raise ValueError("workspace_name is required")
        if not isinstance(command,(list,tuple)) or not command or not all(isinstance(x,str) and x for x in command):
            raise ValueError("command must be a non-empty argv list of strings")
        if run_kind not in SANDBOX_RUN_KINDS:
            raise ValueError("unsupported workspaces T1 run kind")
        if allow_network:
            raise AuthorizationError("T1 sandbox does not permit network; escalate through owner-mediated workflow")
        plan={"workspace":workspace_name,"command":list(command),"run_kind":run_kind,
              "inputs":inputs or {},"sandbox_tier":"T1","network":"denied",
              "trust_model":"trusted-code/mistake-containment only",
              "execution":"NOT_PERFORMED"}
        plan_hash=hashlib.sha256(canonical_json(plan).encode()).hexdigest()
        return {"plan":plan,"plan_hash":plan_hash,"execution":"NOT_PERFORMED",
                "warning":"T1 is not an OS security boundary against hostile code; it does not enforce filesystem, socket, CPU or memory isolation."}
