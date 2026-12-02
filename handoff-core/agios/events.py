import json
from .db import connect
from .util import canonical_json,new_id,now_ms,sha256_bytes
def append_event(db_path,event_type,subject_id,actor_id,payload,idempotency_key=None):
    c=connect(db_path)
    try:
        c.execute("BEGIN IMMEDIATE")
        if idempotency_key:
            old=c.execute("SELECT event_id FROM events WHERE idempotency_key=?",(idempotency_key,)).fetchone()
            if old: c.rollback(); return {"event_id":old["event_id"],"replayed":True}
        prev=c.execute("SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        previous=prev["event_hash"] if prev else "GENESIS"
        eid,created=new_id("evt"),now_ms()
        env={"event_id":eid,"event_type":event_type,"subject_id":subject_id,"actor_id":actor_id,"payload":payload,"created_at_ms":created,"idempotency_key":idempotency_key,"previous_hash":previous}
        digest=sha256_bytes(canonical_json(env).encode())
        c.execute("INSERT INTO events(event_id,event_type,subject_id,actor_id,payload_json,created_at_ms,idempotency_key,previous_hash,event_hash) VALUES(?,?,?,?,?,?,?,?,?)",(eid,event_type,subject_id,actor_id,canonical_json(payload),created,idempotency_key,previous,digest))
        c.commit(); return {"event_id":eid,"replayed":False,"event_hash":digest}
    except: c.rollback(); raise
    finally: c.close()
def verify_event_chain(db_path):
    c=connect(db_path)
    try:
        rows=c.execute("SELECT * FROM events ORDER BY seq").fetchall(); previous="GENESIS"
        for r in rows:
            env={"event_id":r["event_id"],"event_type":r["event_type"],"subject_id":r["subject_id"],"actor_id":r["actor_id"],"payload":json.loads(r["payload_json"]),"created_at_ms":r["created_at_ms"],"idempotency_key":r["idempotency_key"],"previous_hash":previous}
            if r["previous_hash"]!=previous or r["event_hash"]!=sha256_bytes(canonical_json(env).encode()): return {"valid":False,"failed_seq":r["seq"]}
            previous=r["event_hash"]
        return {"valid":True,"events":len(rows),"head":previous}
    finally: c.close()
