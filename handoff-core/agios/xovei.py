from dataclasses import dataclass,asdict
@dataclass(frozen=True)
class Candidate:
    name:str
    capability_match:float
    performance:float
    risk:float
    health:float=1.0
    available:bool=True
    policy_allowed:bool=True
def route(candidates,profile="balanced"):
    weights={"conservative":(.35,.25,.30,.10),"balanced":(.40,.30,.20,.10),"aggressive":(.45,.35,.10,.10)}
    if profile not in weights: raise ValueError("Unknown profile")
    w=weights[profile]
    eligible=[c for c in candidates if c.available and c.policy_allowed and all(0<=v<=1 for v in (c.capability_match,c.performance,c.risk,c.health))]
    if not eligible: return {"decision":"ABSTAIN","candidate":None,"reason":"No candidate passed hard gates"}
    score=lambda c:w[0]*c.capability_match+w[1]*c.performance-w[2]*c.risk+w[3]*c.health
    ranked=sorted(eligible,key=score,reverse=True); best=ranked[0]
    return {"decision":"ROUTE_PROPOSAL","candidate":best.name,"score":round(score(best),6),"score_semantics":"uncalibrated advisory ranking; not authorization","eligible":[asdict(x) for x in ranked]}
