"""Persistent ALAR control plane: tasks, identities, workers, environments, approvals, outbox and audit.

This module stores governance state only. It does not launch commands, workers, models or network calls.
Authentication and trusted bootstrap are external responsibilities.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import hashlib, json, sqlite3, time, uuid

GENESIS = "0" * 64
TASK_TRANSITIONS = {
    "queued": {"planned", "cancelled"},
    "planned": {"awaiting_approval", "ready", "blocked", "cancelled"},
    "awaiting_approval": {"ready", "blocked", "cancelled"},
    "ready": {"leased", "blocked", "cancelled"},
    "leased": {"running", "ready", "failed", "cancelled"},
    "running": {"succeeded", "failed", "blocked", "cancelled"},
    "blocked": {"planned", "cancelled"},
    "failed": {"planned", "cancelled"},
    "succeeded": set(),
    "cancelled": set(),
}

class ControlPlaneError(Exception): pass
class ConflictError(ControlPlaneError): pass
class AuthorizationError(ControlPlaneError): pass
class NotFoundError(ControlPlaneError): pass

def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)

def digest_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()

class ControlPlane:
    """SQLite transactional control plane with an in-database hash-linked event ledger."""
    def __init__(self, db_path: str):
        self.db_path = str(Path(db_path).expanduser())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS principals(
                principal_id TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('owner','approver','operator','worker','reviewer')),
                status TEXT NOT NULL CHECK(status IN ('active','revoked')), created_at INTEGER NOT NULL, created_by TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS workers(
                worker_id TEXT PRIMARY KEY, version TEXT NOT NULL, manifest_json TEXT NOT NULL,
                manifest_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('registered','suspended','revoked')),
                registered_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS environments(
                environment_id TEXT PRIMARY KEY, kind TEXT NOT NULL, manifest_json TEXT NOT NULL,
                manifest_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('registered','suspended','revoked')),
                registered_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(
                task_id TEXT PRIMARY KEY, canonical_task_ref TEXT, idempotency_key TEXT UNIQUE, request_hash TEXT NOT NULL,
                title TEXT NOT NULL, lane TEXT NOT NULL, status TEXT NOT NULL, actor_id TEXT NOT NULL,
                plan_json TEXT NOT NULL, plan_hash TEXT NOT NULL, classification TEXT NOT NULL,
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS task_dependencies(
                task_id TEXT NOT NULL REFERENCES tasks(task_id), depends_on TEXT NOT NULL REFERENCES tasks(task_id),
                PRIMARY KEY(task_id, depends_on), CHECK(task_id <> depends_on));
            CREATE TABLE IF NOT EXISTS worker_leases(
                lease_id TEXT PRIMARY KEY, worker_id TEXT NOT NULL REFERENCES workers(worker_id),
                task_id TEXT NOT NULL REFERENCES tasks(task_id), environment_id TEXT NOT NULL REFERENCES environments(environment_id),
                issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('active','released','expired')));
            CREATE TABLE IF NOT EXISTS approvals(
                approval_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
                approver_id TEXT NOT NULL REFERENCES principals(principal_id), actor_id TEXT NOT NULL,
                operation TEXT NOT NULL, target TEXT NOT NULL, plan_hash TEXT NOT NULL,
                policy_version TEXT NOT NULL, environment_id TEXT NOT NULL, rationale TEXT NOT NULL,
                nonce TEXT NOT NULL UNIQUE, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending','consumed','expired','revoked')));
            CREATE TABLE IF NOT EXISTS outbox(
                outbox_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, aggregate_id TEXT NOT NULL,
                payload_json TEXT NOT NULL, created_at INTEGER NOT NULL, published_at INTEGER);
            CREATE TABLE IF NOT EXISTS control_events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
                event_type TEXT NOT NULL, actor_id TEXT NOT NULL, aggregate_id TEXT NOT NULL,
                payload_json TEXT NOT NULL, prev_hash TEXT NOT NULL, event_hash TEXT NOT NULL UNIQUE);
            CREATE TRIGGER IF NOT EXISTS control_events_no_update BEFORE UPDATE ON control_events
                BEGIN SELECT RAISE(ABORT, 'append-only control event ledger'); END;
            CREATE TRIGGER IF NOT EXISTS control_events_no_delete BEFORE DELETE ON control_events
                BEGIN SELECT RAISE(ABORT, 'append-only control event ledger'); END;
            INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(1,unixepoch());
            """)
            task_columns={row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "canonical_task_ref" not in task_columns:
                db.execute("ALTER TABLE tasks ADD COLUMN canonical_task_ref TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_canonical_task_ref_uq ON tasks(canonical_task_ref) WHERE canonical_task_ref IS NOT NULL")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(2,unixepoch())")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA journal_mode=WAL")

    def _connect(self):
        db=sqlite3.connect(self.db_path, timeout=20, isolation_level=None)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=20000")
        return db

    @contextmanager
    def _db(self):
        db=self._connect()
        try: yield db
        finally: db.close()

    @contextmanager
    def _tx(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def _event(self, db, event_type: str, actor_id: str, aggregate_id: str, payload: dict, now: int):
        event_id=str(uuid.uuid4())
        body=canonical_json(payload)
        row=db.execute("SELECT event_hash FROM control_events ORDER BY seq DESC LIMIT 1").fetchone()
        previous=row["event_hash"] if row else GENESIS
        material={"event_id":event_id,"created_at":now,"event_type":event_type,"actor_id":actor_id,
                  "aggregate_id":aggregate_id,"payload_json":body,"prev_hash":previous}
        event_hash=hashlib.sha256(canonical_json(material).encode()).hexdigest()
        db.execute("""INSERT INTO control_events(event_id,created_at,event_type,actor_id,aggregate_id,payload_json,prev_hash,event_hash)
                      VALUES(?,?,?,?,?,?,?,?)""",(event_id,now,event_type,actor_id,aggregate_id,body,previous,event_hash))
        return event_hash

    def _principal(self, db, principal_id: str, roles: set[str]):
        row=db.execute("SELECT role,status FROM principals WHERE principal_id=?",(principal_id,)).fetchone()
        if not row or row["status"]!="active" or row["role"] not in roles:
            raise AuthorizationError("active principal with required role is not registered")
        return row

    def register_principal(self, principal_id: str, role: str, created_by: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if role not in {"owner","approver","operator","worker","reviewer"}: raise ValueError("unsupported principal role")
        with self._tx() as db:
            count=db.execute("SELECT COUNT(*) FROM principals").fetchone()[0]
            if count==0:
                if role!="owner" or created_by!="bootstrap": raise AuthorizationError("first principal must be explicitly bootstrapped as owner")
            else: self._principal(db,created_by,{"owner"})
            db.execute("INSERT INTO principals VALUES(?,?, 'active', ?, ?)",(principal_id,role,timestamp,created_by))
            self._event(db,"principal.registered",created_by,principal_id,{"role":role},timestamp)

    def revoke_principal(self, principal_id: str, owner_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        with self._tx() as db:
            self._principal(db,owner_id,{"owner"})
            if principal_id==owner_id: raise AuthorizationError("owner cannot revoke their own active identity")
            cur=db.execute("UPDATE principals SET status='revoked' WHERE principal_id=? AND status='active'",(principal_id,))
            if cur.rowcount!=1: raise NotFoundError("active principal not found")
            self._event(db,"principal.revoked",owner_id,principal_id,{},timestamp)

    def register_worker(self, worker_id: str, version: str, manifest: dict, actor_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if not isinstance(manifest,dict): raise ValueError("worker manifest must be an object")
        body=canonical_json(manifest); h=hashlib.sha256(body.encode()).hexdigest()
        capabilities=manifest.get("capabilities",[])
        allowed_envs=manifest.get("allowed_environments",[])
        allowed_classes=manifest.get("allowed_classifications",["public","internal"])
        limits=manifest.get("limits",{})
        if not isinstance(capabilities,list) or not all(isinstance(x,str) for x in capabilities):
            raise ValueError("worker capabilities must be a list of strings")
        if not isinstance(allowed_envs,list) or not all(isinstance(x,str) for x in allowed_envs):
            raise ValueError("allowed_environments must be a list of strings")
        if not isinstance(allowed_classes,list) or not all(isinstance(x,str) for x in allowed_classes):
            raise ValueError("allowed_classifications must be a list of strings")
        if not isinstance(limits,dict): raise ValueError("worker limits must be an object")
        if int(limits.get("max_concurrent_leases",1))<1: raise ValueError("worker concurrency limit must be positive")
        if manifest.get("can_approve") or manifest.get("can_change_policy") or set(capabilities) & {"approve","policy_admin","identity_admin","audit_admin"}:
            raise AuthorizationError("worker manifests cannot grant approval, policy, identity, or audit authority")
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator"})
            old=db.execute("SELECT manifest_hash FROM workers WHERE worker_id=?",(worker_id,)).fetchone()
            if old:
                if old["manifest_hash"]==h: return h
                raise ConflictError("worker identity is immutable; register a new versioned worker ID")
            db.execute("INSERT INTO workers VALUES(?,?,?,?,'registered',?)",(worker_id,version,body,h,timestamp))
            self._event(db,"worker.registered",actor_id,worker_id,{"version":version,"manifest_hash":h},timestamp)
        return h

    def register_environment(self, environment_id: str, kind: str, manifest: dict, actor_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if not isinstance(manifest,dict): raise ValueError("environment manifest must be an object")
        if kind not in {"local","worktree","container","wsl2","remote","cloud","edge"}: raise ValueError("unsupported environment kind")
        body=canonical_json(manifest); h=hashlib.sha256(body.encode()).hexdigest()
        if not manifest.get("sandbox_enforced",False): raise AuthorizationError("environment requires attested OS/runtime sandbox enforcement")
        if manifest.get("privileged",False): raise AuthorizationError("privileged execution environments are prohibited")
        network_mode=manifest.get("network_mode","deny")
        if network_mode not in {"deny","restricted"}: raise AuthorizationError("environment network mode must be deny or restricted")
        if network_mode=="restricted" and not manifest.get("allowed_hosts"): raise ValueError("restricted network mode requires an explicit host allowlist")
        if kind=="container" and not str(manifest.get("image_digest","")).startswith("sha256:"):
            raise ValueError("container requires an immutable sha256 image digest")
        if kind in {"remote","cloud"} and not manifest.get("policy_digest"):
            raise ValueError("remote/cloud environment requires a policy bundle digest")
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator"})
            old=db.execute("SELECT manifest_hash FROM environments WHERE environment_id=?",(environment_id,)).fetchone()
            if old:
                if old["manifest_hash"]==h: return h
                raise ConflictError("environment identity is immutable; register a new versioned environment ID")
            db.execute("INSERT INTO environments VALUES(?,?,?,?,'registered',?)",(environment_id,kind,body,h,timestamp))
            self._event(db,"environment.registered",actor_id,environment_id,{"kind":kind,"manifest_hash":h},timestamp)
        return h

    def create_task(self, task_id: str, title: str, lane: str, actor_id: str, plan: dict,
                    classification: str="internal", dependencies: tuple[str,...]=(),
                    idempotency_key: str|None=None, canonical_task_ref: str|None=None, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if not all((task_id,title,lane,actor_id)): raise ValueError("task identity, title, lane and actor are required")
        if not isinstance(plan,dict): raise ValueError("task plan must be a JSON object")
        if classification not in {"public","internal","confidential","restricted","regulated","secret"}:
            raise ValueError("unsupported data classification")
        plan_body=canonical_json(plan); plan_hash=hashlib.sha256(plan_body.encode()).hexdigest()
        request={"task_id":task_id,"title":title,"lane":lane,"actor_id":actor_id,"plan":plan,
                 "classification":classification,"dependencies":sorted(set(dependencies)),"canonical_task_ref":canonical_task_ref}
        request_hash=digest_json(request)
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator"})
            if idempotency_key:
                old=db.execute("SELECT task_id,request_hash FROM tasks WHERE idempotency_key=?",(idempotency_key,)).fetchone()
                if old:
                    if old["request_hash"]!=request_hash: raise ConflictError("idempotency key reused with a different request")
                    return old["task_id"]
            if db.execute("SELECT 1 FROM tasks WHERE task_id=?",(task_id,)).fetchone(): raise ConflictError("task_id already exists")
            if canonical_task_ref and db.execute("SELECT 1 FROM tasks WHERE canonical_task_ref=?",(canonical_task_ref,)).fetchone():
                raise ConflictError("canonical task reference is already mapped to a local runtime task")
            for dep in set(dependencies):
                if not db.execute("SELECT 1 FROM tasks WHERE task_id=?",(dep,)).fetchone(): raise NotFoundError(f"dependency task not found: {dep}")
            db.execute("""INSERT INTO tasks(task_id,canonical_task_ref,idempotency_key,request_hash,title,lane,status,actor_id,plan_json,plan_hash,classification,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,'queued',?,?,?,?,?,?)""",
                       (task_id,canonical_task_ref,idempotency_key,request_hash,title,lane,actor_id,plan_body,plan_hash,classification,timestamp,timestamp))
            for dep in sorted(set(dependencies)): db.execute("INSERT INTO task_dependencies VALUES(?,?)",(task_id,dep))
            self._event(db,"task.created",actor_id,task_id,{"request_hash":request_hash,"plan_hash":plan_hash,"dependencies":sorted(set(dependencies))},timestamp)
            db.execute("INSERT INTO outbox VALUES(?,?,?, ?, ?, NULL)",(str(uuid.uuid4()),"task.created",task_id,canonical_json({"task_id":task_id,"status":"queued"}),timestamp))
        return task_id

    def transition_task(self, task_id: str, new_status: str, actor_id: str, reason: str,
                        expected_status: str|None=None, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator","reviewer"})
            row=db.execute("SELECT status,version FROM tasks WHERE task_id=?",(task_id,)).fetchone()
            if not row: raise NotFoundError("task not found")
            old=row["status"]
            if expected_status and old!=expected_status: raise ConflictError("task status changed; reload before retry")
            if new_status not in TASK_TRANSITIONS.get(old,set()): raise ConflictError(f"invalid task transition: {old} -> {new_status}")
            db.execute("UPDATE tasks SET status=?,updated_at=?,version=version+1 WHERE task_id=? AND version=?",(new_status,timestamp,task_id,row["version"]))
            self._event(db,"task.transitioned",actor_id,task_id,{"from":old,"to":new_status,"reason":reason,"version":row["version"]+1},timestamp)
            db.execute("INSERT INTO outbox VALUES(?,?,?, ?, ?, NULL)",(str(uuid.uuid4()),"task.transitioned",task_id,canonical_json({"from":old,"to":new_status}),timestamp))

    def issue_approval(self, approval_id: str, task_id: str, approver_id: str, actor_id: str,
                       operation: str, target: str, plan_hash: str, policy_version: str,
                       environment_id: str, rationale: str, ttl_seconds: int=600, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if ttl_seconds<1 or ttl_seconds>86400: raise ValueError("approval TTL must be 1..86400 seconds")
        if not all((approval_id,operation,target,plan_hash,policy_version,environment_id,rationale)): raise ValueError("approval fields are required")
        if approver_id==actor_id: raise AuthorizationError("requesting actor cannot approve their own action")
        nonce=str(uuid.uuid4())
        with self._tx() as db:
            self._principal(db,approver_id,{"owner","approver"})
            self._principal(db,actor_id,{"worker","operator"})
            task=db.execute("SELECT plan_hash,status FROM tasks WHERE task_id=?",(task_id,)).fetchone()
            if not task: raise NotFoundError("task not found")
            if task["status"] not in {"awaiting_approval","planned"}: raise ConflictError("task is not in an approval-eligible state")
            if task["plan_hash"]!=plan_hash: raise ConflictError("approval plan hash does not match the registered task plan")
            env=db.execute("SELECT status FROM environments WHERE environment_id=?",(environment_id,)).fetchone()
            if not env or env["status"]!="registered": raise AuthorizationError("approval environment is not registered and active")
            db.execute("""INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'pending')""",
                       (approval_id,task_id,approver_id,actor_id,operation,target,plan_hash,policy_version,environment_id,rationale,nonce,timestamp,timestamp+ttl_seconds))
            self._event(db,"approval.issued",approver_id,approval_id,{"task_id":task_id,"actor_id":actor_id,"operation":operation,"target":target,"plan_hash":plan_hash,"policy_version":policy_version,"environment_id":environment_id,"expires_at":timestamp+ttl_seconds},timestamp)
        return {"approval_id":approval_id,"nonce":nonce,"expires_at":timestamp+ttl_seconds}

    def consume_approval(self, approval_id: str, actor_id: str, operation: str, target: str,
                         plan_hash: str, policy_version: str, environment_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        expired=False
        result=None
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator","worker"})
            row=db.execute("SELECT * FROM approvals WHERE approval_id=?",(approval_id,)).fetchone()
            if not row: raise NotFoundError("approval not found")
            exact=(row["status"]=="pending" and row["actor_id"]==actor_id and row["operation"]==operation
                   and row["target"]==target and row["plan_hash"]==plan_hash
                   and row["policy_version"]==policy_version and row["environment_id"]==environment_id
                   and row["expires_at"]>=timestamp)
            if not exact:
                if row["status"]=="pending" and row["expires_at"]<timestamp:
                    db.execute("UPDATE approvals SET status='expired' WHERE approval_id=? AND status='pending'",(approval_id,))
                    self._event(db,"approval.expired","system",approval_id,{},timestamp)
                    expired=True
                else:
                    raise AuthorizationError("approval is consumed, revoked, or not bound to this exact actor/action/plan/policy/environment")
            else:
                cur=db.execute("UPDATE approvals SET status='consumed' WHERE approval_id=? AND status='pending'",(approval_id,))
                if cur.rowcount!=1: raise ConflictError("approval was concurrently consumed")
                self._event(db,"approval.consumed",actor_id,approval_id,{"operation":operation,"target":target,"plan_hash":plan_hash},timestamp)
                result={"approved":True,"approval_id":approval_id,"task_id":row["task_id"],"approver_id":row["approver_id"]}
        if expired: raise AuthorizationError("approval expired")
        return result

    def acquire_worker_lease(self, lease_id: str, worker_id: str, task_id: str, environment_id: str,
                             required_capabilities: set[str], ttl_seconds: int, actor_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        if ttl_seconds<1 or ttl_seconds>86400: raise ValueError("lease TTL must be 1..86400 seconds")
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator"})
            worker=db.execute("SELECT manifest_json,status FROM workers WHERE worker_id=?",(worker_id,)).fetchone()
            env=db.execute("SELECT manifest_json,status FROM environments WHERE environment_id=?",(environment_id,)).fetchone()
            task=db.execute("SELECT status FROM tasks WHERE task_id=?",(task_id,)).fetchone()
            if not worker or worker["status"]!="registered": raise AuthorizationError("worker is not registered and active")
            if not env or env["status"]!="registered": raise AuthorizationError("environment is not registered and active")
            if not task or task["status"]!="ready": raise ConflictError("task must be ready before a worker lease is issued")
            worker_manifest=json.loads(worker["manifest_json"])
            env_manifest=json.loads(env["manifest_json"])
            capabilities=set(worker_manifest.get("capabilities",[]))
            if not required_capabilities.issubset(capabilities): raise AuthorizationError("worker capability manifest does not authorize this lease")
            allowed_envs=set(worker_manifest.get("allowed_environments",[]))
            if allowed_envs and env_manifest.get("kind") not in allowed_envs: raise AuthorizationError("worker is not authorized for this environment kind")
            limits=worker_manifest.get("limits",{})
            if not env_manifest.get("sandbox_enforced",False) or env_manifest.get("privileged",False):
                raise AuthorizationError("environment sandbox is not admitted")
            if env_manifest.get("network_mode","deny") not in {"deny","restricted"}:
                raise AuthorizationError("environment network policy is not admitted")
            task_class=db.execute("SELECT classification FROM tasks WHERE task_id=?",(task_id,)).fetchone()[0]
            allowed_classes=set(worker_manifest.get("allowed_classifications",["public","internal"]))
            if task_class not in allowed_classes: raise AuthorizationError("worker is not authorized for this task classification")
            max_leases=int(limits.get("max_concurrent_leases",1))
            expired_leases=db.execute("SELECT lease_id,task_id FROM worker_leases WHERE status='active' AND expires_at<?",(timestamp,)).fetchall()
            for expired_lease in expired_leases:
                db.execute("UPDATE worker_leases SET status='expired' WHERE lease_id=? AND status='active'",(expired_lease["lease_id"],))
                cur=db.execute("UPDATE tasks SET status='ready',updated_at=?,version=version+1 WHERE task_id=? AND status='leased'",(timestamp,expired_lease["task_id"]))
                self._event(db,"worker.lease_expired","system",expired_lease["lease_id"],{"task_id":expired_lease["task_id"],"task_requeued":cur.rowcount==1},timestamp)
            active=db.execute("SELECT COUNT(*) FROM worker_leases WHERE worker_id=? AND status='active'",(worker_id,)).fetchone()[0]
            if active>=max_leases: raise ConflictError("worker concurrency limit reached")
            db.execute("INSERT INTO worker_leases VALUES(?,?,?,?,?,?,'active')",(lease_id,worker_id,task_id,environment_id,timestamp,timestamp+ttl_seconds))
            self._event(db,"worker.lease_issued",actor_id,lease_id,{"worker_id":worker_id,"task_id":task_id,"environment_id":environment_id,"capabilities":sorted(required_capabilities),"expires_at":timestamp+ttl_seconds},timestamp)
            db.execute("UPDATE tasks SET status='leased',updated_at=?,version=version+1 WHERE task_id=? AND status='ready'",(timestamp,task_id))
        return {"lease_id":lease_id,"expires_at":timestamp+ttl_seconds}

    def release_worker_lease(self, lease_id: str, actor_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator","worker"})
            row=db.execute("SELECT task_id FROM worker_leases WHERE lease_id=? AND status='active'",(lease_id,)).fetchone()
            if not row: raise ConflictError("active worker lease not found")
            db.execute("UPDATE worker_leases SET status='released' WHERE lease_id=? AND status='active'",(lease_id,))
            cur=db.execute("UPDATE tasks SET status='ready',updated_at=?,version=version+1 WHERE task_id=? AND status='leased'",(timestamp,row["task_id"]))
            self._event(db,"worker.lease_released",actor_id,lease_id,{"task_id":row["task_id"],"task_requeued":cur.rowcount==1},timestamp)

    def get_task(self, task_id: str):
        with self._db() as db:
            row=db.execute("SELECT * FROM tasks WHERE task_id=?",(task_id,)).fetchone()
            if not row: raise NotFoundError("task not found")
            result=dict(row)
            result["plan"]=json.loads(result.pop("plan_json"))
            result["dependencies"]=[x[0] for x in db.execute("SELECT depends_on FROM task_dependencies WHERE task_id=? ORDER BY depends_on",(task_id,))]
            return result

    def pending_outbox(self, limit: int=100):
        with self._db() as db:
            return [dict(x) for x in db.execute("SELECT * FROM outbox WHERE published_at IS NULL ORDER BY created_at,outbox_id LIMIT ?",(limit,))]

    def mark_outbox_published(self, outbox_id: str, actor_id: str, now: int|None=None):
        timestamp=int(time.time()) if now is None else int(now)
        with self._tx() as db:
            self._principal(db,actor_id,{"owner","operator"})
            cur=db.execute("UPDATE outbox SET published_at=? WHERE outbox_id=? AND published_at IS NULL",(timestamp,outbox_id))
            if cur.rowcount!=1: raise ConflictError("outbox item missing or already published")
            self._event(db,"outbox.published",actor_id,outbox_id,{},timestamp)

    def verify(self):
        with self._db() as db: rows=db.execute("SELECT * FROM control_events ORDER BY seq").fetchall()
        previous=GENESIS
        for row in rows:
            if row["prev_hash"]!=previous: return {"valid":False,"checked":row["seq"],"reason":"previous hash mismatch"}
            material={"event_id":row["event_id"],"created_at":row["created_at"],"event_type":row["event_type"],
                      "actor_id":row["actor_id"],"aggregate_id":row["aggregate_id"],"payload_json":row["payload_json"],"prev_hash":previous}
            expected=hashlib.sha256(canonical_json(material).encode()).hexdigest()
            if expected!=row["event_hash"]: return {"valid":False,"checked":row["seq"],"reason":"event hash mismatch"}
            previous=row["event_hash"]
        return {"valid":True,"checked":len(rows),"head":previous}
