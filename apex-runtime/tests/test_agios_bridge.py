import unittest
from apex_runtime.agios_bridge import AGIOSIntegrationBridge
from apex_runtime.control_plane import AuthorizationError, NotFoundError

class FakeWorkers:
    def __init__(self,worker=None): self.worker=worker
    def get_worker(self,worker_id): return self.worker if self.worker and self.worker.get("worker_id")==worker_id else None

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.workers=FakeWorkers({"worker_id":"w-1","role_id":"W-GW-HTTP","status":"active",
                                  "capabilities":["read","review"],"template_version":"1.0",
                                  "provenance":{"source":"AGIOS workforce registry"}})
        self.bridge=AGIOSIntegrationBridge(
            worker_registry=self.workers,
            workspace_loader=lambda name: {"name":name,"kind":"lab","lanes":["gateway"],"teams":[]},
            clearance_checker=lambda agent,clearance,scope: clearance=="lab.enter" and scope=="*",
            scope_authorizer=lambda conn,agent,op,ws:(True,None),
            core_dispatch=lambda conn,agent,op,params: self.calls.append(("core",op,params)) or {"ok":True,"data":{"op":op}},
            storage_dispatch=lambda conn,agent,op,params: self.calls.append(("storage",op,params)) or {"ok":True,"data":{"op":op}},
            approval_verifier=lambda request: request.get("approval_receipt",{}).get("verified") is True,
            continuity_write_gate=lambda request: request.get("approval_receipt",{}).get("cips_gate") is True
        )
    def test_worker_snapshot_comes_from_existing_workforce_registry(self):
        result=self.bridge.inspect_worker("w-1",{"read"},"W-GW-HTTP")
        self.assertEqual(result["authority"],"AGIOS workforce registry")
        self.assertEqual(result["execution"],"NOT_PERFORMED")
    def test_inactive_worker_denied(self):
        self.workers.worker["status"]="standby"
        with self.assertRaises(AuthorizationError): self.bridge.inspect_worker("w-1")
    def test_missing_worker_denied(self):
        with self.assertRaises(NotFoundError): self.bridge.inspect_worker("missing")
    def test_role_mismatch_denied(self):
        with self.assertRaises(AuthorizationError): self.bridge.inspect_worker("w-1",expected_role="W-ADMIN")
    def test_capability_escalation_denied(self):
        with self.assertRaises(AuthorizationError): self.bridge.inspect_worker("w-1",{"deploy"})
    def test_workspace_requires_clearance(self):
        self.assertEqual(self.bridge.inspect_workspace("lab-a","agent-1","lab.enter")["kind"],"lab")
        with self.assertRaises(AuthorizationError): self.bridge.inspect_workspace("lab-a","agent-1","review.enter")
    def test_read_dispatch_uses_scope_authorizer_and_core_gateway(self):
        result=self.bridge.dispatch_read(object(),"agent-1","task.discover",{"workstream_id":"AGIOS_CORE"})
        self.assertTrue(result["ok"]); self.assertEqual(self.calls[-1][0],"core")
    def test_storage_read_uses_storage_dispatcher(self):
        result=self.bridge.dispatch_read(object(),"agent-1","storage.retrieve",{"artifact_id":"a-1"})
        self.assertTrue(result["ok"]); self.assertEqual(self.calls[-1][0],"storage")
    def test_write_not_in_read_allowlist(self):
        with self.assertRaises(AuthorizationError):
            self.bridge.dispatch_read(object(),"agent-1","event.append",{})
    def test_scope_denial_fails_closed(self):
        b=AGIOSIntegrationBridge(scope_authorizer=lambda *a:(False,"scope_denied"),
                                 core_dispatch=lambda *a:{"ok":True})
        with self.assertRaises(AuthorizationError): b.dispatch_read(object(),"agent-1","task.discover",{})
    def test_write_requires_exact_approval_and_cips_gate(self):
        with self.assertRaises(AuthorizationError):
            self.bridge.dispatch_approved_write(object(),"agent-1","event.append",{},{"verified":True},"p1","env","target","hash")
        result=self.bridge.dispatch_approved_write(object(),"agent-1","event.append",{},{"verified":True,"cips_gate":True},"p1","env","target","hash")
        self.assertTrue(result["ok"])
    def test_non_continuity_write_also_requires_cips_gate(self):
        with self.assertRaises(AuthorizationError):
            self.bridge.dispatch_approved_write(object(),"agent-1","task.update.propose",{},{"verified":True},"p1","env","task","hash")
    def test_sandbox_plan_does_not_execute(self):
        p=self.bridge.plan_sandbox_run("lab-a",["python","-m","unittest"])
        self.assertEqual(p["execution"],"NOT_PERFORMED")
        self.assertIn("T1 is not an OS security boundary",p["warning"])
        with self.assertRaises(AuthorizationError):
            self.bridge.plan_sandbox_run("lab-a",["python","script.py"],allow_network=True)

if __name__=="__main__": unittest.main()
