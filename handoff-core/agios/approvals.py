from .db import connect
from .util import new_id,now_ms,sha256_bytes,canonical_json
from .errors import ApprovalRequired,ValidationError
def plan_digest(action_type,scope,parameters):
    return sha256_bytes(canonical_json({"action_type":action_type,"resource_scope":scope,"parameters":parameters}).encode())
def issue_approval(db_path,actor_id,action_type,scope,parameters,ttl_seconds=900):
    if not 1<=ttl_seconds<=86400: raise ValidationError("TTL must be 1..86400 seconds")
    aid,created=new_id("apr"),now_ms(); digest=plan_digest(action_type,scope,parameters); c=connect(db_path)
    try: c.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?)",(aid,actor_id,action_type,scope,digest,"APPROVED",created+ttl_seconds*1000,created,None)); c.commit()
    finally: c.close()
    return {"approval_id":aid,"plan_hash":digest,"expires_at_ms":created+ttl_seconds*1000}
def require_approval(db_path,approval_id,actor_id,action_type,scope,parameters,consume=False):
    c=connect(db_path)
    try:
        r=c.execute("SELECT * FROM approvals WHERE approval_id=?",(approval_id,)).fetchone()
        if not r or r["status"]!="APPROVED" or r["actor_id"]!=actor_id: raise ApprovalRequired("No matching active approval")
        if r["expires_at_ms"]<now_ms(): raise ApprovalRequired("Approval expired")
        if (r["action_type"],r["resource_scope"],r["plan_hash"])!=(action_type,scope,plan_digest(action_type,scope,parameters)): raise ApprovalRequired("Approval does not bind exact action and plan")
        if consume: c.execute("UPDATE approvals SET status='CONSUMED',consumed_at_ms=? WHERE approval_id=?",(now_ms(),approval_id)); c.commit()
        return True
    finally: c.close()
