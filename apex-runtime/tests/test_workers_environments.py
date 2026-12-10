import unittest
from apex_runtime.workers import WorkerRegistry, WorkerSpec
from apex_runtime.environments import EnvironmentKind, EnvironmentRegistry, EnvironmentSpec

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.r=WorkerRegistry(); self.r.register(WorkerSpec("worker:review:v1","1","reviewer",frozenset({"read","review"}),frozenset({"worktree"}),max_concurrent_leases=1))
    def test_lease_scoped_and_released(self):
        lease=self.r.acquire("worker:review:v1","task-1","env-1","worktree",{"read"},"internal",now_epoch=10)
        self.assertEqual(lease.expires_at,910); self.assertTrue(self.r.release(lease.lease_id))
    def test_capability_escalation_denied(self):
        with self.assertRaises(PermissionError): self.r.acquire("worker:review:v1","t","e","worktree",{"deploy"},"internal")
    def test_environment_mismatch_denied(self):
        with self.assertRaises(PermissionError): self.r.acquire("worker:review:v1","t","e","local",{"read"},"internal")
    def test_concurrency_limit(self):
        self.r.acquire("worker:review:v1","t1","e","worktree",{"read"},"internal",now_epoch=10)
        with self.assertRaises(RuntimeError): self.r.acquire("worker:review:v1","t2","e","worktree",{"read"},"internal",now_epoch=10)
    def test_worker_cannot_be_approver_or_policy_admin(self):
        with self.assertRaises(ValueError): self.r.register(WorkerSpec("bad","1","admin",frozenset(),frozenset(),can_approve=True))

class EnvironmentTests(unittest.TestCase):
    def test_container_requires_immutable_digest(self):
        spec=EnvironmentSpec("c1",EnvironmentKind.CONTAINER,("/workspace",),True,image_digest="latest")
        self.assertIn("container environment requires an immutable sha256 image digest",spec.admission_errors())
    def test_no_sandbox_fails_closed(self):
        spec=EnvironmentSpec("local1",EnvironmentKind.LOCAL,("/workspace",),False)
        self.assertIn("OS/runtime sandbox enforcement is not attested",spec.admission_errors())
    def test_remote_requires_policy_digest(self):
        spec=EnvironmentSpec("r1",EnvironmentKind.REMOTE,("/workspace",),True)
        self.assertIn("remote/cloud environment requires a policy bundle digest",spec.admission_errors())
    def test_unknown_environment_kind_rejected(self):
        spec=EnvironmentSpec("bad","container",("/workspace",),True)
        self.assertIn("environment kind must be a recognized EnvironmentKind value",spec.admission_errors())
    def test_unrestricted_network_rejected(self):
        spec=EnvironmentSpec("e1",EnvironmentKind.EDGE,("/workspace",),True,network_mode="allow")
        self.assertIn("unrestricted network mode is prohibited",spec.admission_errors())
    def test_registered_environment_admission(self):
        r=EnvironmentRegistry(); r.register(EnvironmentSpec("w1",EnvironmentKind.WORKTREE,("/repo",),True))
        self.assertEqual(r.admit("w1"),(True,()))

if __name__ == "__main__": unittest.main()
