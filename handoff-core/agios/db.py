import sqlite3
from pathlib import Path
DDL = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT UNIQUE NOT NULL,event_type TEXT NOT NULL,subject_id TEXT NOT NULL,actor_id TEXT NOT NULL,payload_json TEXT NOT NULL,created_at_ms INTEGER NOT NULL,idempotency_key TEXT UNIQUE,previous_hash TEXT,event_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources(source_id TEXT PRIMARY KEY,path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,media_type TEXT NOT NULL,created_at_ms INTEGER NOT NULL,UNIQUE(path,sha256));
CREATE TABLE IF NOT EXISTS atoms(atom_id TEXT PRIMARY KEY,atom_type TEXT NOT NULL,content TEXT NOT NULL,source_id TEXT,locator_json TEXT NOT NULL,evidence_class TEXT NOT NULL,status TEXT NOT NULL,created_at_ms INTEGER NOT NULL,FOREIGN KEY(source_id) REFERENCES sources(source_id));
CREATE TABLE IF NOT EXISTS approvals(approval_id TEXT PRIMARY KEY,actor_id TEXT NOT NULL,action_type TEXT NOT NULL,resource_scope TEXT NOT NULL,plan_hash TEXT NOT NULL,status TEXT NOT NULL,expires_at_ms INTEGER NOT NULL,created_at_ms INTEGER NOT NULL,consumed_at_ms INTEGER);
CREATE TABLE IF NOT EXISTS tasks(task_id TEXT PRIMARY KEY,title TEXT NOT NULL,status TEXT NOT NULL,capabilities_json TEXT NOT NULL,dependencies_json TEXT NOT NULL,assigned_role TEXT,created_at_ms INTEGER NOT NULL,updated_at_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS graph_nodes(node_id TEXT PRIMARY KEY,node_type TEXT NOT NULL,properties_json TEXT NOT NULL,projection_seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS graph_edges(edge_id TEXT PRIMARY KEY,from_id TEXT NOT NULL,to_id TEXT NOT NULL,edge_type TEXT NOT NULL,properties_json TEXT NOT NULL,projection_seq INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS idx_events_subject ON events(subject_id,seq);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
'''
def connect(path):
    p=Path(path).expanduser(); p.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(str(p),timeout=30); c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=FULL"); c.execute("PRAGMA foreign_keys=ON")
    return c
def initialize(path):
    c=connect(path)
    try:
        c.executescript(DDL); c.execute("INSERT OR REPLACE INTO schema_meta VALUES('schema_version','1')"); c.commit()
    finally: c.close()
