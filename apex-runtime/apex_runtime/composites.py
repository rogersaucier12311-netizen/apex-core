"""Evidence-preserving composition of existing Apex assets into secondary assets.

The composer is a pure transformation. It does not register, publish, deploy,
merge, or promote the resulting manifest.
"""
from __future__ import annotations
from typing import Mapping, Any
import hashlib
from .control_plane import canonical_json

CLASSIFICATION_ORDER={"public":0,"internal":1,"confidential":2,"restricted":3,"regulated":4,"secret":5}
RIGHTS_ORDER={"cleared":0,"not_started":1,"clearance_pending":2,"unknown":3,"restricted":4}
COMPLIANCE_ORDER={"passed":0,"not_applicable":0,"not_started":1,"pending":2,"failed":3}
LIFECYCLE_ORDER={"candidate":0,"specified":1,"designed":2,"implemented_unverified":3,"implemented_tested":4,"deployed":5,"retired":6,"superseded":7,"blocked":8}

class CompositionError(ValueError): pass

class CompositeAssetComposer:
    """Build a draft composite manifest from version-pinned existing asset records."""
    def compose(self, spec: dict, asset_records: Mapping[str, Mapping[str, Any]]) -> dict:
        if not isinstance(spec,dict): raise CompositionError("composite spec must be an object")
        required=("composite_id","version","name","purpose","components","assembly_method","method_version")
        missing=[x for x in required if not spec.get(x)]
        if missing: raise CompositionError("missing required fields: "+", ".join(missing))
        if not isinstance(spec["components"],list) or len(spec["components"])<2:
            raise CompositionError("a composite requires at least two component references")
        ids=[c.get("asset_id") for c in spec["components"] if isinstance(c,dict)]
        if len(ids)!=len(spec["components"]) or any(not x for x in ids):
            raise CompositionError("every component must be an object with an asset_id")
        if any(not x.get("version") or not x.get("content_hash") for x in spec["components"]):
            raise CompositionError("every component must pin an exact version and content_hash")
        if len(set(ids))!=len(ids): raise CompositionError("duplicate component references are prohibited")
        resolved=[]
        reasons=[]
        for component in spec["components"]:
            asset_id=component["asset_id"]
            record=asset_records.get(asset_id)
            if record is None:
                reasons.append("component asset is not present in supplied canonical registry: "+asset_id)
                continue
            if record.get("asset_id",asset_id)!=asset_id:
                reasons.append(f"{asset_id} registry key does not match its asset_id")
            for field in ("version","content_hash","classification","rights_review","compliance_review","lifecycle_state","evidence_state","review_state"):
                if record.get(field) in (None,""):
                    reasons.append(f"{asset_id} is missing required evidence field: {field}")
            if record.get("version")!=component["version"]:
                reasons.append(f"{asset_id} version mismatch")
            if record.get("content_hash")!=component["content_hash"]:
                reasons.append(f"{asset_id} content hash mismatch")
            if record.get("classification") not in CLASSIFICATION_ORDER:
                reasons.append(f"{asset_id} has unknown classification")
            if record.get("rights_review") not in RIGHTS_ORDER:
                reasons.append(f"{asset_id} has unknown rights review state")
            if record.get("compliance_review") not in COMPLIANCE_ORDER:
                reasons.append(f"{asset_id} has unknown compliance review state")
            if record.get("lifecycle_state") not in LIFECYCLE_ORDER:
                reasons.append(f"{asset_id} has unknown lifecycle state")
            resolved.append({"component_ref":dict(component),"record":dict(record)})
        if len(resolved)!=len(spec["components"]):
            state="blocked"
        else:
            state="draft"
        if resolved:
            classification=max((x["record"].get("classification","internal") for x in resolved),
                               key=lambda v:CLASSIFICATION_ORDER.get(v,CLASSIFICATION_ORDER["internal"]))
            rights=max((x["record"].get("rights_review","unknown") for x in resolved),
                       key=lambda v:RIGHTS_ORDER.get(v,RIGHTS_ORDER["unknown"]))
            compliance=max((x["record"].get("compliance_review","not_started") for x in resolved),
                           key=lambda v:COMPLIANCE_ORDER.get(v,COMPLIANCE_ORDER["not_started"]))
            lifecycle=min((x["record"].get("lifecycle_state","candidate") for x in resolved),
                          key=lambda v:LIFECYCLE_ORDER.get(v,0))
            evidence_states={x["record"].get("evidence_state") for x in resolved}
            review_states={x["record"].get("review_state") for x in resolved}
        else:
            classification="internal"; rights="unknown"; compliance="not_started"; lifecycle="candidate"
            evidence_states=set(); review_states=set()
        dependency_edges=list(spec.get("dependency_edges") or [])
        adjacency={asset_id:[] for asset_id in ids}
        for edge in dependency_edges:
            if not isinstance(edge,dict) or edge.get("from") not in adjacency or edge.get("to") not in adjacency:
                reasons.append("dependency edges must connect declared component asset IDs")
                continue
            adjacency[edge["from"]].append(edge["to"])
        visiting=set();visited=set()
        def visit(node):
            if node in visiting: return True
            if node in visited: return False
            visiting.add(node)
            for nxt in adjacency.get(node,[]):
                if visit(nxt): return True
            visiting.remove(node);visited.add(node);return False
        if any(visit(node) for node in adjacency):
            reasons.append("component dependency graph contains a cycle")
        conflicts=list(spec.get("conflicts") or [])
        unresolved=[x for x in conflicts if x.get("resolution_state") not in {"resolved_by_authority","resolved_by_evidence"}]
        tests=list(spec.get("test_evidence") or [])
        independent_review=spec.get("independent_review") or {}
        owner_approval=spec.get("owner_approval") or {}
        if any(x["record"].get("compliance_review")=="failed" for x in resolved):
            reasons.append("one or more component compliance reviews failed")
        if any(x["record"].get("lifecycle_state") in {"blocked","retired","superseded"} for x in resolved):
            reasons.append("one or more component assets are blocked, retired, or superseded")
        if any(not x["record"].get("source_refs") for x in resolved):
            reasons.append("one or more component assets have no source lineage")
        if rights in {"unknown","restricted","clearance_pending","not_started"}:
            reasons.append("component rights are not fully cleared; composite is not eligible for public release")
        if compliance in {"failed","pending","not_started"}:
            reasons.append("component compliance review is incomplete or failed")
        if unresolved:
            reasons.append("unresolved source/architecture conflicts are preserved")
        if any(x["record"].get("review_state")!="reviewed_complete" for x in resolved):
            reasons.append("one or more component assets have not completed source review")
        if not tests:
            reasons.append("composite-level validation evidence is missing")
        if independent_review.get("status")!="passed":
            reasons.append("independent review has not passed")
        if owner_approval.get("status")!="approved":
            reasons.append("owner approval has not been recorded")
        if independent_review.get("reviewer_id") and owner_approval.get("approver_id") and independent_review.get("reviewer_id")==owner_approval.get("approver_id"):
            reasons.append("independent reviewer and owner approver must be distinct identities")
        structural_ready=(not reasons and len(resolved)==len(spec["components"]))
        # This composer never authorizes promotion. A separate trusted registry workflow
        # must verify signed owner/reviewer receipts and promote the immutable asset.
        lineage=[]
        for x in resolved:
            for source in x["record"].get("source_refs",[]):
                lineage.append({"asset_id":x["record"]["asset_id"],"source_ref":source})
        payload={
            "composite_id":spec["composite_id"],"version":spec["version"],"name":spec["name"],
            "purpose":spec["purpose"],"components":[x["component_ref"] for x in resolved],
            "assembly_method":spec["assembly_method"],"method_version":spec["method_version"],
            "dependency_edges":list(spec.get("dependency_edges") or []),
            "conflicts":conflicts,"unresolved_conflict_count":len(unresolved),
            "source_lineage":lineage,"classification":classification,"rights_review":rights,
            "compliance_review":compliance,"component_lifecycle_floor":lifecycle,
            "component_evidence_states":sorted(str(x) for x in evidence_states),
            "component_review_states":sorted(str(x) for x in review_states),
            "test_evidence":tests,"independent_review":independent_review,
            "owner_approval":owner_approval,"structural_review_ready":structural_ready,
            "promotion_eligible":False,"promotion_state":"draft_structurally_ready_for_external_review" if structural_ready else "draft_or_blocked",
            "review_state":"reviewed_partial",
            "lifecycle_state":"designed" if state!="blocked" else "blocked",
            "evidence_state":"specification","reasons":reasons,
            "execution":"NOT_PERFORMED","publication":"NOT_PERFORMED"
        }
        payload["composite_hash"]=hashlib.sha256(canonical_json(payload).encode()).hexdigest()
        return payload
