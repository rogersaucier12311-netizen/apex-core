import unittest
from apex_runtime.composites import CompositeAssetComposer, CompositionError

def record(asset_id,classification="internal",rights="cleared",compliance="passed",review="reviewed_complete",lifecycle="implemented_tested"):
    return {"asset_id":asset_id,"version":"1.0.0","content_hash":"sha256:"+"a"*64,
            "classification":classification,"rights_review":rights,"compliance_review":compliance,
            "lifecycle_state":lifecycle,"evidence_state":"verified_artifact","review_state":review,
            "source_refs":[{"source_id":"SRC-1","locator":"repo/path.py:L1-L20","review_state":"complete"}]}

def spec():
    return {"composite_id":"APX-COMP-001","version":"0.1.0","name":"Test Composite",
            "purpose":"Test provenance-preserving composition",
            "components":[{"asset_id":"APX-MOD-1","version":"1.0.0","content_hash":"sha256:"+"a"*64,"role":"policy"},
                          {"asset_id":"APX-MOD-2","version":"1.0.0","content_hash":"sha256:"+"a"*64,"role":"audit"}],
            "assembly_method":"ordered_contract_composition","method_version":"1.0",
            "test_evidence":["test-suite:47/47"],"independent_review":{"status":"passed","reviewer_id":"reviewer-1"},
            "owner_approval":{"status":"approved","approver_id":"owner-1"}}

class CompositeTests(unittest.TestCase):
    def setUp(self):
        self.composer=CompositeAssetComposer()
        self.records={"APX-MOD-1":record("APX-MOD-1"),"APX-MOD-2":record("APX-MOD-2")}
    def test_valid_composition_is_only_eligible_not_promoted(self):
        result=self.composer.compose(spec(),self.records)
        self.assertTrue(result["structural_review_ready"])
        self.assertFalse(result["promotion_eligible"])
        self.assertEqual(result["promotion_state"],"draft_structurally_ready_for_external_review")
        self.assertEqual(result["lifecycle_state"],"designed")
        self.assertEqual(result["execution"],"NOT_PERFORMED")
    def test_classification_inherits_strictest_component(self):
        self.records["APX-MOD-2"]=record("APX-MOD-2","restricted")
        self.assertEqual(self.composer.compose(spec(),self.records)["classification"],"restricted")
    def test_uncleared_rights_blocks_promotion(self):
        self.records["APX-MOD-2"]=record("APX-MOD-2",rights="unknown")
        result=self.composer.compose(spec(),self.records)
        self.assertFalse(result["promotion_eligible"])
        self.assertIn("not fully cleared", " ".join(result["reasons"]))
    def test_failed_compliance_blocks_promotion(self):
        self.records["APX-MOD-2"]=record("APX-MOD-2",compliance="failed")
        self.assertFalse(self.composer.compose(spec(),self.records)["promotion_eligible"])
    def test_unresolved_conflicts_are_preserved(self):
        s=spec();s["conflicts"]=[{"conflict_id":"C-1","resolution_state":"open","statement_a":"A","statement_b":"B"}]
        result=self.composer.compose(s,self.records)
        self.assertEqual(result["unresolved_conflict_count"],1)
        self.assertFalse(result["promotion_eligible"])
    def test_duplicate_component_is_rejected(self):
        s=spec();s["components"].append(dict(s["components"][0]))
        with self.assertRaises(CompositionError): self.composer.compose(s,self.records)
    def test_missing_component_blocks_composition(self):
        result=self.composer.compose(spec(),{"APX-MOD-1":self.records["APX-MOD-1"]})
        self.assertEqual(result["lifecycle_state"],"blocked")
        self.assertFalse(result["promotion_eligible"])
    def test_version_mismatch_blocks_promotion(self):
        s=spec();s["components"][0]["version"]="9.9"
        self.assertFalse(self.composer.compose(s,self.records)["promotion_eligible"])
    def test_hash_mismatch_blocks_promotion(self):
        s=spec();s["components"][0]["content_hash"]="sha256:"+"b"*64
        self.assertFalse(self.composer.compose(s,self.records)["promotion_eligible"])
    def test_missing_source_lineage_blocks_promotion(self):
        self.records["APX-MOD-2"]["source_refs"]=[]
        self.assertFalse(self.composer.compose(spec(),self.records)["promotion_eligible"])
    def test_independent_reviewer_must_differ_from_owner_approver(self):
        s=spec();s["owner_approval"]["approver_id"]="reviewer-1"
        self.assertFalse(self.composer.compose(s,self.records)["promotion_eligible"])
    def test_missing_tests_prevents_promotion(self):
        s=spec();s["test_evidence"]=[]
        self.assertFalse(self.composer.compose(s,self.records)["promotion_eligible"])
    def test_unknown_component_review_state_prevents_promotion(self):
        self.records["APX-MOD-2"]=record("APX-MOD-2",review="reviewed_partial")
        self.assertFalse(self.composer.compose(spec(),self.records)["promotion_eligible"])
    def test_dependency_cycle_blocks_composition(self):
        s=spec()
        s["dependency_edges"]=[{"from":"APX-MOD-1","to":"APX-MOD-2"},{"from":"APX-MOD-2","to":"APX-MOD-1"}]
        result=self.composer.compose(s,self.records)
        self.assertFalse(result["structural_review_ready"])
        self.assertIn("cycle"," ".join(result["reasons"]))
    def test_composite_hash_is_deterministic(self):
        a=self.composer.compose(spec(),self.records);b=self.composer.compose(spec(),self.records)
        self.assertEqual(a["composite_hash"],b["composite_hash"])

if __name__=="__main__": unittest.main()
