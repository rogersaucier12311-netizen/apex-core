import os, sys, tempfile, unittest
from pathlib import Path

REPO_ROOT=str(Path(__file__).resolve().parents[2])
if REPO_ROOT not in sys.path: sys.path.insert(0,REPO_ROOT)

from workforce.registry import WorkerRegistry
from workforce.templates import TEMPLATE_VERSION
from workspaces.factory import create_workspace
from workspaces.workforce_adapter import WorkforceRegistryProvider

class WorkforceWorkspaceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=os.path.join(self.tmp.name,"workspaces")
        self.registry=WorkerRegistry(os.path.join(self.tmp.name,"workforce.db"))
        self.provider=WorkforceRegistryProvider(self.registry)
    def tearDown(self): self.tmp.cleanup()
    def register(self,worker_id="worker-1",role="W-GW-HTTP",status="active"):
        self.registry.register(worker_id,role,TEMPLATE_VERSION,
            [{"capability":"gateway_review","level":0.8}],
            "Gateway worker","integration test fixture",triggered_by="test",now_ms=1)
        if status!="standby":
            self.registry.set_status(worker_id,status,"test status transition",actor="test",now_ms=2)
    def spec(self,worker_id="worker-1",role="W-GW-HTTP"):
        return {"name":"integration-lab","kind":"lab","lanes":["gateway"],
                "members":[{"worker_id":worker_id,"role":role}]}
    def test_workspace_factory_reads_canonical_workforce_registry(self):
        self.register()
        manifest=create_workspace(self.root,self.spec(),worker_provider=self.provider,
                                  now="2026-12-10T00:00:00+00:00")
        self.assertEqual(manifest["members"][0]["worker_id"],"worker-1")
        self.assertEqual(manifest["members"][0]["role"],"W-GW-HTTP")
        self.assertFalse(os.path.exists(os.path.join(self.root,"registry","workers.json")))
    def test_standby_worker_is_not_eligible_for_workspace_membership(self):
        self.register(status="standby")
        with self.assertRaises(ValueError):
            create_workspace(self.root,self.spec(),worker_provider=self.provider)
        self.assertFalse(os.path.exists(os.path.join(self.root,"integration-lab")))
    def test_unknown_worker_is_rejected_without_partial_workspace(self):
        with self.assertRaises(ValueError):
            create_workspace(self.root,self.spec(),worker_provider=self.provider)
        self.assertFalse(os.path.exists(os.path.join(self.root,"integration-lab")))
    def test_role_mismatch_is_rejected(self):
        self.register()
        with self.assertRaises(ValueError):
            create_workspace(self.root,self.spec(role="W-GW-SEC"),worker_provider=self.provider)
    def test_provider_preserves_capabilities_and_template_provenance(self):
        self.register()
        worker=self.provider.get_worker("worker-1")
        self.assertEqual(worker["capabilities"],[{"capability":"gateway_review","level":0.8}])
        self.assertEqual(worker["template_version"],TEMPLATE_VERSION)
        self.assertEqual(worker["provenance"]["source_registry"],"workforce.registry")
    def test_provider_lists_canonical_workers(self):
        self.register()
        rows=self.provider.list_workers(status="active",role="W-GW-HTTP")
        self.assertEqual([x["worker_id"] for x in rows],["worker-1"])

if __name__=="__main__": unittest.main()
