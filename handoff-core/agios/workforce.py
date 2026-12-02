import json
from .db import connect
from .events import append_event
from .util import new_id,now_ms
from .errors import ValidationError,ConflictError
def create_task(db_path,title,capabilities,dependencies=None,role=None,actor_id="owner"):
    deps=list(dependencies or []); caps=list(capabilities or [])
    if len(caps)!=len(set(caps)) or len(deps)!=len(set(deps)): raise ValidationError("Duplicate capability or dependency")
    tid,t=new_id("tsk"),now_ms(); c=connect(db_path)
    try:
        states=[]
        for d in deps:
            if d==tid: raise ValidationError("Self-dependency")
            r=c.execute("SELECT status FROM tasks WHERE task_id=?",(d,)).fetchone()
            if not r: raise ValidationError("Unknown dependency: "+d)
            states.append(r["status"])
        status="READY" if all(x=="COMPLETED" for x in states) else "BLOCKED"
        c.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",(tid,title,status,json.dumps(caps),json.dumps(deps),role,t,t)); c.commit()
    finally: c.close()
    append_event(db_path,"TASK_CREATED",tid,actor_id,{"title":title,"capabilities":caps,"dependencies":deps,"role":role})
    return {"task_id":tid,"status":status}
def claim_task(db_path,task_id,role,role_capabilities):
    c=connect(db_path)
    try:
        c.execute("BEGIN IMMEDIATE"); r=c.execute("SELECT * FROM tasks WHERE task_id=?",(task_id,)).fetchone()
        if not r: raise ValidationError("Task not found")
        if r["status"]!="READY": raise ConflictError("Task is not READY")
        if not set(json.loads(r["capabilities_json"])).issubset(set(role_capabilities)): raise ValidationError("Role lacks requested capability")
        for d in json.loads(r["dependencies_json"]):
            q=c.execute("SELECT status FROM tasks WHERE task_id=?",(d,)).fetchone()
            if not q or q["status"]!="COMPLETED": raise ConflictError("Dependency incomplete")
        c.execute("UPDATE tasks SET status='ASSIGNED',assigned_role=?,updated_at_ms=? WHERE task_id=?",(role,now_ms(),task_id)); c.commit()
    except: c.rollback(); raise
    finally: c.close()
    append_event(db_path,"TASK_ASSIGNED",task_id,role,{"role":role})
    return {"task_id":task_id,"status":"ASSIGNED","role":role}
def transition_task(db_path,task_id,new_status,actor_id):
    allowed={"ASSIGNED":{"RUNNING","CANCELLED","FAILED","REQUIRES_APPROVAL"},"RUNNING":{"VERIFYING","FAILED","CANCELLED","REQUIRES_APPROVAL"},"VERIFYING":{"COMPLETED","FAILED","REQUIRES_APPROVAL"},"READY":{"CANCELLED","REJECTED"}}
    c=connect(db_path)
    try:
        r=c.execute("SELECT status FROM tasks WHERE task_id=?",(task_id,)).fetchone()
        if not r: raise ValidationError("Task not found")
        old=r["status"]
        if new_status not in allowed.get(old,set()): raise ConflictError(f"Invalid transition {old}->{new_status}")
        c.execute("UPDATE tasks SET status=?,updated_at_ms=? WHERE task_id=?",(new_status,now_ms(),task_id)); c.commit()
    finally: c.close()
    append_event(db_path,"TASK_STATE_CHANGED",task_id,actor_id,{"from":old,"to":new_status})
    return {"task_id":task_id,"from":old,"to":new_status}
