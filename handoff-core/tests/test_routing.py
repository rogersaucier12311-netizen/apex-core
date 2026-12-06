import tempfile,unittest
from pathlib import Path
from agios.db import initialize
from agios.events import verify_event_chain
from agios.health import health_report
from agios.routing import (route_and_record,record_routing_decision,
 record_task_outcome,record_task_outcome_from_status,
 list_routing_decisions,list_routing_outcomes,routing_summary,
 OUTCOME_VALUES)
from agios.workforce import create_task,claim_task,transition_task
from agios.xovei import Candidate,route
from agios.errors import ValidationError
class RoutingTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.db=str(Path(self.tmp.name)/"state"/"continuity.db"); initialize(self.db)
 def tearDown(self): self.tmp.cleanup()
 def test_route_and_record_proposal(self):
  cands=[Candidate("a",0.9,0.8,0.1,dependencies_ready=True),Candidate("b",0.5,0.5,0.4,dependencies_ready=True)]
  plain=route(cands)
  rec=route_and_record(self.db,cands,task_id="tsk_x")
  self.assertEqual(rec["decision"],plain["decision"]); self.assertEqual(rec["candidate"],plain["candidate"]); self.assertEqual(rec["score"],plain["score"])
  self.assertEqual(rec["decision"],"ROUTE_PROPOSAL"); self.assertEqual(rec["candidate"],"a")
  self.assertTrue(rec["decision_id"].startswith("dec_")); self.assertFalse(rec["replayed"])
  rows=list_routing_decisions(self.db); self.assertEqual(len(rows),1)
  self.assertEqual(rows[0]["subject_id"],rec["decision_id"]); self.assertEqual(rows[0]["payload"]["task_id"],"tsk_x"); self.assertEqual(rows[0]["payload"]["candidate"],"a")
  self.assertTrue(verify_event_chain(self.db)["valid"])
 def test_abstain_is_recorded_with_reason(self):
  rec=route_and_record(self.db,[Candidate("blocked",1,1,0,1,True,False)])
  self.assertEqual(rec["decision"],"ABSTAIN"); self.assertIsNone(rec["candidate"])
  rows=list_routing_decisions(self.db); self.assertEqual(rows[0]["payload"]["decision"],"ABSTAIN"); self.assertIn("policy",rows[0]["payload"]["reason"])
 def test_decision_recording_is_idempotent(self):
  dec=route([Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  first=record_routing_decision(self.db,dec,decision_id="dec_fixed")
  second=record_routing_decision(self.db,dec,decision_id="dec_fixed")
  self.assertEqual(first["event_id"],second["event_id"]); self.assertTrue(second["replayed"])
  self.assertEqual(len(list_routing_decisions(self.db)),1)
  self.assertTrue(verify_event_chain(self.db)["valid"])
 def test_outcome_links_to_decision(self):
  rec=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  out=record_task_outcome(self.db,rec["decision_id"],"tsk_1","success",detail={"note":"ran clean"})
  self.assertFalse(out["replayed"]); self.assertEqual(out["decision_id"],rec["decision_id"])
  rows=list_routing_outcomes(self.db,rec["decision_id"]); self.assertEqual(len(rows),1)
  self.assertEqual(rows[0]["subject_id"],rec["decision_id"]); self.assertEqual(rows[0]["payload"]["task_id"],"tsk_1"); self.assertEqual(rows[0]["payload"]["outcome"],"success")
  self.assertTrue(verify_event_chain(self.db)["valid"])
 def test_outcome_replay_and_distinct_outcomes(self):
  rec=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  a=record_task_outcome(self.db,rec["decision_id"],"tsk_1","failure")
  b=record_task_outcome(self.db,rec["decision_id"],"tsk_1","failure")
  self.assertEqual(a["event_id"],b["event_id"]); self.assertTrue(b["replayed"])
  c=record_task_outcome(self.db,rec["decision_id"],"tsk_1","success")
  self.assertNotEqual(c["event_id"],a["event_id"])
  self.assertEqual(len(list_routing_outcomes(self.db)),2)
 def test_outcome_rejects_unknown_value(self):
  rec=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  with self.assertRaises(ValidationError):
   record_task_outcome(self.db,rec["decision_id"],"tsk_1","maybe")
  with self.assertRaises(ValidationError):
   record_routing_decision(self.db,{"not":"a route result"})
 def test_outcome_from_task_status(self):
  rec=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  t=create_task(self.db,"job",["read"])
  with self.assertRaises(ValidationError):
   record_task_outcome_from_status(self.db,rec["decision_id"],t["task_id"])
  claim_task(self.db,t["task_id"],"reader",["read"]); transition_task(self.db,t["task_id"],"RUNNING","reader"); transition_task(self.db,t["task_id"],"VERIFYING","reader"); transition_task(self.db,t["task_id"],"COMPLETED","owner")
  out=record_task_outcome_from_status(self.db,rec["decision_id"],t["task_id"])
  self.assertEqual(out["outcome"],"success"); self.assertEqual(out["task_id"],t["task_id"])
  self.assertEqual(list_routing_outcomes(self.db,rec["decision_id"])[0]["payload"]["detail"]["task_status"],"COMPLETED")
  with self.assertRaises(ValidationError):
   record_task_outcome_from_status(self.db,rec["decision_id"],"tsk_missing")
 def test_failed_task_maps_to_failure(self):
  rec=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  t=create_task(self.db,"job",["read"]); claim_task(self.db,t["task_id"],"reader",["read"]); transition_task(self.db,t["task_id"],"FAILED","reader")
  out=record_task_outcome_from_status(self.db,rec["decision_id"],t["task_id"])
  self.assertEqual(out["outcome"],"failure")
 def test_summary_and_health_counts(self):
  r1=route_and_record(self.db,[Candidate("a",0.9,0.8,0.1,dependencies_ready=True)])
  r2=route_and_record(self.db,[Candidate("blocked",1,1,0,1,True,False)])
  record_task_outcome(self.db,r1["decision_id"],"tsk_1","success")
  s=routing_summary(self.db)
  self.assertEqual(s["decisions"],2); self.assertEqual(s["decisions_by_type"],{"ROUTE_PROPOSAL":1,"ABSTAIN":1})
  self.assertEqual(s["outcomes"],1); self.assertEqual(s["outcomes_by_value"],{"success":1}); self.assertEqual(s["decisions_awaiting_outcome"],1)
  h=health_report(self.db)
  self.assertEqual(h["status"],"HEALTHY"); self.assertEqual(h["routing"]["decisions"],2); self.assertEqual(h["routing"]["decisions_awaiting_outcome"],1)
  self.assertTrue(h["event_chain"]["valid"])
 def test_outcome_values_match_calibration(self):
  import sys
  sys.path.insert(0,str(Path(__file__).resolve().parent.parent.parent))
  from calibration.store import OUTCOME_VALUES as CAL_OUTCOMES
  self.assertTrue(set(OUTCOME_VALUES)<=set(CAL_OUTCOMES))
if __name__=="__main__": unittest.main()
