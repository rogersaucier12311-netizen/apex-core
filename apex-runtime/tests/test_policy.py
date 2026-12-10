import tempfile, unittest
from pathlib import Path
from apex_runtime import ActionRequest, Approval, Outcome, Policy

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=str(Path(self.tmp.name)/"workspace"); Path(self.root).mkdir()
        self.policy=Policy(workspace_roots=[self.root], readable_roots=[self.root], allowed_network_hosts=["pypi.org"])
    def tearDown(self): self.tmp.cleanup()
    def req(self, operation, target=None, **kw):
        target=target or self.root
        return ActionRequest(actor_id="agent-a",operation=operation,target=target,purpose="unit test",plan={"op":operation,"target":target},**kw)
    def test_workspace_write_allowed(self): self.assertEqual(self.policy.evaluate(self.req("write_workspace")).outcome,Outcome.ALLOW)
    def test_outside_write_denied(self): self.assertEqual(self.policy.evaluate(self.req("write_workspace","/tmp/outside")).outcome,Outcome.DENY)
    def test_secret_path_denied_for_write(self): self.assertEqual(self.policy.evaluate(self.req("write_workspace",self.root+"/.env")).outcome,Outcome.DENY)
    def test_read_outside_denied(self): self.assertEqual(self.policy.evaluate(self.req("read","/etc/passwd")).outcome,Outcome.DENY)
    def test_unknown_operation_requires_review(self): self.assertEqual(self.policy.evaluate(self.req("shell_exec")).outcome,Outcome.APPROVAL_REQUIRED)
    def test_denied_operation_never_approved(self):
        a=self.req("bypass_sandbox"); ap=Approval("owner","agent-a","bypass_sandbox",a.target,a.plan_hash,9999999999,"n")
        self.assertEqual(self.policy.evaluate(a,ap,now_epoch=1).outcome,Outcome.DENY)
    def test_network_exact_allowlist(self):
        self.assertEqual(self.policy.evaluate(self.req("network",network_host="pypi.org")).outcome,Outcome.ALLOW)
        self.assertEqual(self.policy.evaluate(self.req("network",network_host="evilpypi.org")).outcome,Outcome.APPROVAL_REQUIRED)
    def test_exact_plan_approval(self):
        a=self.req("git_push"); ap=Approval("owner","agent-a","git_push",a.target,a.plan_hash,100,"once")
        self.assertEqual(self.policy.evaluate(a,ap,now_epoch=10).outcome,Outcome.ALLOW)
        self.assertEqual(self.policy.evaluate(self.req("git_push","/different"),ap,now_epoch=10).outcome,Outcome.DENY)
    def test_expired_approval_denied(self):
        a=self.req("deploy"); ap=Approval("owner","agent-a","deploy",a.target,a.plan_hash,5,"once")
        self.assertEqual(self.policy.evaluate(a,ap,now_epoch=6).outcome,Outcome.DENY)
    def test_restricted_data_requires_separate_flow(self): self.assertEqual(self.policy.evaluate(self.req("read",data_classification="restricted")).outcome,Outcome.APPROVAL_REQUIRED)
    def test_unknown_classification_requires_review(self): self.assertEqual(self.policy.evaluate(self.req("read",data_classification="unknown-label")).outcome,Outcome.APPROVAL_REQUIRED)
    def test_symlink_to_secret_is_denied(self):
        secret=Path(self.root)/".env"; secret.write_text("not-a-real-secret")
        link=Path(self.root)/"innocent.txt"; link.symlink_to(secret)
        self.assertEqual(self.policy.evaluate(self.req("write_workspace",str(link))).outcome,Outcome.DENY)
    def test_symlink_escape_is_denied(self):
        outside=Path(self.tmp.name)/"outside"; outside.mkdir(); link=Path(self.root)/"escape"; link.symlink_to(outside,target_is_directory=True)
        self.assertEqual(self.policy.evaluate(self.req("write_workspace",str(link/"x.txt"))).outcome,Outcome.DENY)

if __name__=="__main__": unittest.main()
