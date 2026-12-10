import tempfile, unittest, sqlite3
from pathlib import Path
from apex_runtime import AuditJournal

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=str(Path(self.tmp.name)/"audit.db"); self.j=AuditJournal(self.db)
    def tearDown(self): self.tmp.cleanup()
    def test_append_and_verify(self):
        self.j.append("e1","task.created","owner",{"task":"t1"},created_at=1)
        self.j.append("e2","policy.decision","agent",{"decision":"deny"},created_at=2)
        self.assertTrue(self.j.verify()["valid"]); self.assertEqual(self.j.verify()["checked"],2)
    def test_duplicate_event_rejected(self):
        self.j.append("e1","x","a",{},created_at=1)
        with self.assertRaises(sqlite3.IntegrityError): self.j.append("e1","x","a",{},created_at=2)
    def test_update_and_delete_blocked(self):
        self.j.append("e1","x","a",{},created_at=1)
        with sqlite3.connect(self.db) as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute("UPDATE audit_events SET actor_id='x'")
            with self.assertRaises(sqlite3.IntegrityError): db.execute("DELETE FROM audit_events")

if __name__ == "__main__": unittest.main()
