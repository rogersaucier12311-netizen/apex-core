import mimetypes,json
from pathlib import Path
from .db import connect
from .events import append_event
from .util import new_id,now_ms,sha256_file
from .errors import ValidationError
def register_source(db_path,path,actor_id="owner"):
    p=Path(path).expanduser().resolve(strict=True)
    if not p.is_file(): raise ValidationError("Source must be a regular file")
    digest,size=sha256_file(p),p.stat().st_size; media=mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    c=connect(db_path)
    try:
        old=c.execute("SELECT source_id FROM sources WHERE path=? AND sha256=?",(str(p),digest)).fetchone()
        if old: return {"source_id":old["source_id"],"duplicate":True,"sha256":digest}
        sid=new_id("src"); c.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)",(sid,str(p),digest,size,media,now_ms())); c.commit()
    finally: c.close()
    append_event(db_path,"SOURCE_REGISTERED",sid,actor_id,{"path":str(p),"sha256":digest,"size_bytes":size,"media_type":media},f"source:{digest}:{p}")
    return {"source_id":sid,"duplicate":False,"sha256":digest,"size_bytes":size}
def create_atom(db_path,atom_type,content,source_id=None,locator=None,evidence_class="UNVERIFIED",actor_id="owner"):
    allowed={"CLAIM","REQUIREMENT","DECISION","OBSERVATION","DEFINITION","FORMULA","HYPOTHESIS","ASSUMPTION","PROCEDURE","CORRECTION","EVENT","SPECIFICATION"}
    if atom_type not in allowed or not content.strip(): raise ValidationError("Invalid atom type or empty content")
    aid=new_id("atm"); c=connect(db_path)
    try: c.execute("INSERT INTO atoms VALUES(?,?,?,?,?,?,?,?)",(aid,atom_type,content,source_id,json.dumps(locator or {},sort_keys=True),evidence_class,"PROPOSED",now_ms())); c.commit()
    finally: c.close()
    append_event(db_path,"ATOM_CREATED",aid,actor_id,{"atom_type":atom_type,"source_id":source_id,"evidence_class":evidence_class})
    return aid
