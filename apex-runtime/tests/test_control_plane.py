import tempfile, unittest
from pathlib import Path
from apex_runtime.control_plane import (
    ControlPlane, ControlPlaneError, ConflictError, AuthorizationError, NotFoundError
)

class ControlPlaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.cp=ControlPlane(str(Path(self.tmp.name)/"alar.db"))
        self.cp.register_principal("owner-1","owner","bootstrap",now=1)
        self.cp.register_principal("operator-1","operator","owner-1",now=2)
        self.cp.register_principal("worker-principal","worker","owner-1",now=3)
        self.cp.register_principal("approver-1","approver","owner-1",now=4)
        self.cp.register_worker("worker:review:v1","1",{
            "capabilities":["read","review"],"allowed_environments":["worktree"],
            "limits":{"max_concurrent_leases":1}}, "owner-1",now=5)
        self.cp.register_environment("env:worktree:v1","worktree",{
            "kind":"worktree","sandbox_enforced":True,"network_mode":"deny"}, "owner-1",now=6)
    def tearDown(self): self.tmp.cleanup()
    def task(self,task_id="task-1",plan=None,idempotency_key=None):
        return self.cp.create_task(task_id,"Review implementation","A", "operator-1",
            plan or {"operation":"review","target":"repo"},idempotency_key=idempotency_key,now=10)
    def test_explicit_owner_bootstrap_required(self):
        with tempfile.TemporaryDirectory() as d:
            cp=ControlPlane(str(Path(d)/"db.sqlite"))
            with self.assertRaises(AuthorizationError): cp.register_principal("bad","operator","bootstrap")
            cp.register_principal("root","owner","bootstrap")
    def test_task_creation_is_idempotent(self):
        self.assertEqual(self.task(idempotency_key="idem-1"),self.task(idempotency_key="idem-1"))
    def test_idempotency_key_cannot_change_request(self):
        self.task(idempotency_key="idem-2")
        with self.assertRaises(ConflictError):
            self.cp.create_task("task-2","Different","A","operator-1",{"different":True},idempotency_key="idem-2")
    def test_canonical_task_reference_is_preserved_and_unique(self):
        self.cp.create_task("local-1","Mirrored local task","A","operator-1",{"review":True},canonical_task_ref="supabase-task:123",now=10)
        self.assertEqual(self.cp.get_task("local-1")["canonical_task_ref"],"supabase-task:123")
        with self.assertRaises(ConflictError):
            self.cp.create_task("local-2","Duplicate mapping","A","operator-1",{"review":True},canonical_task_ref="supabase-task:123",now=11)
    def test_task_transition_enforces_state_machine(self):
        self.task()
        with self.assertRaises(ConflictError): self.cp.transition_task("task-1","succeeded","operator-1","skip execution",now=11)
        self.cp.transition_task("task-1","planned","operator-1","plan accepted",expected_status="queued",now=12)
        self.assertEqual(self.cp.get_task("task-1")["status"],"planned")
    def test_dependencies_must_exist(self):
        with self.assertRaises(NotFoundError):
            self.cp.create_task("task-2","Dependent","A","operator-1",{},dependencies=("missing",))
    def test_worker_manifest_immutable(self):
        with self.assertRaises(ConflictError):
            self.cp.register_worker("worker:review:v1","2",{"capabilities":["admin"]},"owner-1")
    def test_lease_requires_ready_task_and_declared_capability(self):
        self.task()
        with self.assertRaises(ConflictError):
            self.cp.acquire_worker_lease("lease-1","worker:review:v1","task-1","env:worktree:v1",{"read"},60,"operator-1")
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        self.cp.transition_task("task-1","ready","operator-1","ready",now=12)
        with self.assertRaises(AuthorizationError):
            self.cp.acquire_worker_lease("lease-1","worker:review:v1","task-1","env:worktree:v1",{"deploy"},60,"operator-1")
    def test_worker_lease_is_persistent_and_bounded(self):
        self.task()
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        self.cp.transition_task("task-1","ready","operator-1","ready",now=12)
        lease=self.cp.acquire_worker_lease("lease-1","worker:review:v1","task-1","env:worktree:v1",{"read"},60,"operator-1",now=13)
        self.assertEqual(lease["expires_at"],73)
        self.assertEqual(self.cp.get_task("task-1")["status"],"leased")
        self.task("task-2")
        self.cp.transition_task("task-2","planned","operator-1","plan",now=14)
        self.cp.transition_task("task-2","ready","operator-1","ready",now=15)
        with self.assertRaises(ConflictError):
            self.cp.acquire_worker_lease("lease-2","worker:review:v1","task-2","env:worktree:v1",{"read"},60,"operator-1",now=16)
        self.cp.release_worker_lease("lease-1","operator-1",now=17)
        self.assertEqual(self.cp.get_task("task-1")["status"],"ready")
    def test_approval_is_exact_plan_and_one_time(self):
        self.task(plan={"operation":"git_push","commit":"abc123"})
        plan_hash=self.cp.get_task("task-1")["plan_hash"]
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        self.cp.transition_task("task-1","awaiting_approval","operator-1","requires owner gate",now=12)
        approval=self.cp.issue_approval("approval-1","task-1","approver-1","worker-principal",
            "git_push","repo/main",plan_hash,"policy-1","env:worktree:v1","Reviewed exact diff",ttl_seconds=60,now=13)
        result=self.cp.consume_approval("approval-1","worker-principal","git_push","repo/main",plan_hash,"policy-1","env:worktree:v1",now=14)
        self.assertTrue(result["approved"])
        with self.assertRaises(AuthorizationError):
            self.cp.consume_approval("approval-1","worker-principal","git_push","repo/main",plan_hash,"policy-1","env:worktree:v1",now=15)
    def test_approval_rejects_changed_plan(self):
        self.task(plan={"operation":"deploy","version":"1"})
        plan_hash=self.cp.get_task("task-1")["plan_hash"]
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        self.cp.issue_approval("approval-2","task-1","approver-1","worker-principal","deploy","staging",plan_hash,"p1","env:worktree:v1","review",now=12)
        with self.assertRaises(AuthorizationError):
            self.cp.consume_approval("approval-2","worker-principal","deploy","staging","0"*64,"p1","env:worktree:v1",now=13)
    def test_expired_approval_is_recorded(self):
        self.task(plan={"operation":"deploy"})
        plan_hash=self.cp.get_task("task-1")["plan_hash"]
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        self.cp.issue_approval("approval-3","task-1","approver-1","worker-principal","deploy","staging",plan_hash,"p1","env:worktree:v1","review",ttl_seconds=1,now=12)
        with self.assertRaises(AuthorizationError):
            self.cp.consume_approval("approval-3","worker-principal","deploy","staging",plan_hash,"p1","env:worktree:v1",now=14)
        with self.cp._db() as db:
            self.assertEqual(db.execute("SELECT status FROM approvals WHERE approval_id='approval-3'").fetchone()[0],"expired")
    def test_requester_cannot_approve_own_action(self):
        self.task(plan={"operation":"deploy"})
        plan_hash=self.cp.get_task("task-1")["plan_hash"]
        self.cp.transition_task("task-1","planned","operator-1","plan",now=11)
        with self.assertRaises(AuthorizationError):
            self.cp.issue_approval("approval-4","task-1","operator-1","operator-1","deploy","staging",plan_hash,"p1","env:worktree:v1","self approve")
    def test_worker_cannot_receive_governance_authority(self):
        with self.assertRaises(AuthorizationError):
            self.cp.register_worker("worker:admin:v1","1",{"capabilities":["read","policy_admin"]},"owner-1")
    def test_unattested_environment_rejected(self):
        with self.assertRaises(AuthorizationError):
            self.cp.register_environment("env:unsafe","local",{"sandbox_enforced":False,"network_mode":"deny"},"owner-1")
    def test_restricted_task_requires_explicit_worker_classification(self):
        self.cp.create_task("restricted-task","Restricted review","A","operator-1",{},classification="restricted")
        self.cp.transition_task("restricted-task","planned","operator-1","plan",now=11)
        self.cp.transition_task("restricted-task","ready","operator-1","ready",now=12)
        with self.assertRaises(AuthorizationError):
            self.cp.acquire_worker_lease("lease-r","worker:review:v1","restricted-task","env:worktree:v1",{"read"},60,"operator-1",now=13)
    def test_expired_lease_requeues_task(self):
        self.task("task-expire")
        self.cp.transition_task("task-expire","planned","operator-1","plan",now=11)
        self.cp.transition_task("task-expire","ready","operator-1","ready",now=12)
        self.cp.acquire_worker_lease("lease-expire","worker:review:v1","task-expire","env:worktree:v1",{"read"},1,"operator-1",now=13)
        self.task("task-next")
        self.cp.transition_task("task-next","planned","operator-1","plan",now=14)
        self.cp.transition_task("task-next","ready","operator-1","ready",now=15)
        self.cp.acquire_worker_lease("lease-next","worker:review:v1","task-next","env:worktree:v1",{"read"},60,"operator-1",now=15)
        self.assertEqual(self.cp.get_task("task-expire")["status"],"ready")
    def test_environment_kind_allowlist(self):
        with self.assertRaises(ValueError):
            self.cp.register_environment("env:unknown","unknown",{"sandbox_enforced":True,"network_mode":"deny"},"owner-1")
    def test_worker_manifest_must_be_typed_object(self):
        with self.assertRaises(ValueError):
            self.cp.register_worker("worker:bad:v1","1",{"capabilities":"read"},"owner-1")
    def test_audit_chain_and_outbox(self):
        self.task()
        self.assertTrue(self.cp.verify()["valid"])
        pending=self.cp.pending_outbox()
        self.assertEqual(len(pending),1)
        self.cp.mark_outbox_published(pending[0]["outbox_id"],"operator-1",now=11)
        self.assertEqual(self.cp.pending_outbox(),[])
        self.assertTrue(self.cp.verify()["valid"])

if __name__=="__main__": unittest.main()
