import tempfile,unittest
from pathlib import Path
from agios.db import initialize
from agios.events import append_event,verify_event_chain
from agios.intake import register_source,create_atom
from agios.approvals import issue_approval,require_approval
from agios.workforce import create_task,claim_task,transition_task
from agios.xovei import Candidate,route
from agios.triladderal import validate_shape,acronym_pairing
from agios.errors import ApprovalRequired,ValidationError
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.db=str(Path(self.tmp.name)/"state"/"continuity.db"); initialize(self.db)
 def tearDown(self): self.tmp.cleanup()
 def test_events(self):
  a=append_event(self.db,"T","x","owner",{"n":1},"idem"); b=append_event(self.db,"T","x","owner",{"n":1},"idem")
  self.assertEqual(a["event_id"],b["event_id"]); self.assertTrue(b["replayed"]); self.assertTrue(verify_event_chain(self.db)["valid"])
 def test_intake(self):
  p=Path(self.tmp.name)/"a.txt"; p.write_text("source"); s=register_source(self.db,p)
  self.assertTrue(register_source(self.db,p)["duplicate"]); self.assertTrue(create_atom(self.db,"CLAIM","claim",s["source_id"]).startswith("atm_"))
 def test_approval(self):
  params={"publish":False}; a=issue_approval(self.db,"owner","PUBLISH","scope",params)
  self.assertTrue(require_approval(self.db,a["approval_id"],"owner","PUBLISH","scope",params))
  with self.assertRaises(ApprovalRequired): require_approval(self.db,a["approval_id"],"owner","PUBLISH","scope",{"publish":True})
 def test_workforce(self):
  t=create_task(self.db,"job",["read"]); claim_task(self.db,t["task_id"],"reader",["read"])
  transition_task(self.db,t["task_id"],"RUNNING","reader"); transition_task(self.db,t["task_id"],"VERIFYING","reader"); transition_task(self.db,t["task_id"],"COMPLETED","owner")
 def test_capability_gate(self):
  t=create_task(self.db,"job",["write"])
  with self.assertRaises(ValidationError): claim_task(self.db,t["task_id"],"reader",["read"])
 def test_router_gate(self):
  r=route([Candidate("blocked",1,1,0,1,True,False)]); self.assertEqual(r["decision"],"ABSTAIN")
 def test_tri_contract(self):
  self.assertTrue(validate_shape(3,"TRIAD",2)["valid_against_known_register"])
  with self.assertRaises(ValidationError): validate_shape(3,"TRIAD",3)
 def test_pairing(self):
  self.assertFalse(acronym_pairing(["a","b","c","d"])["semantic_equivalence"])
if __name__=="__main__": unittest.main()
