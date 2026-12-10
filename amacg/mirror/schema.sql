-- Local SQLite mirror of the six agios canonical tables.
-- This file is NOT a Supabase migration and MUST NOT be applied to production.
-- Source contract checked read-only against Supabase project fvdwdwpdlmicqdrxmijd
-- on 2026-12-10. JSONB/UUID/timestamptz/UUID[] are represented as TEXT.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS workstreams (
    workstream_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    objective TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active','planned','paused','blocked','completed')),
    priority INTEGER NOT NULL DEFAULT 50 CHECK(priority BETWEEN 0 AND 100),
    parallel_lane TEXT NOT NULL,
    "constraints" TEXT NOT NULL DEFAULT '{}',
    current_state TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    workstream_id TEXT NOT NULL REFERENCES workstreams(workstream_id),
    parent_task_id TEXT REFERENCES tasks(task_id),
    title TEXT NOT NULL,
    objective TEXT,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('backlog','planned','ready','active','blocked','verification','completed','deferred')),
    priority INTEGER NOT NULL DEFAULT 50 CHECK(priority BETWEEN 0 AND 100),
    execution_lane TEXT NOT NULL DEFAULT 'parallel',
    build_level TEXT CHECK(build_level IS NULL OR build_level IN ('atomic','module','service','node','workflow','system')),
    depends_on TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria TEXT NOT NULL DEFAULT '[]',
    evidence TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS continuity_events (
    event_id TEXT PRIMARY KEY,
    sequence_no INTEGER NOT NULL UNIQUE,
    occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    event_type TEXT NOT NULL,
    workstream_id TEXT REFERENCES workstreams(workstream_id),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    source_refs TEXT NOT NULL DEFAULT '[]',
    provenance TEXT NOT NULL DEFAULT '{}',
    previous_event_hash TEXT,
    event_hash TEXT
);

CREATE TABLE IF NOT EXISTS continuity_checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    checkpoint_name TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    state TEXT NOT NULL DEFAULT 'active'
        CHECK(state IN ('active','superseded','archived')),
    executive_summary TEXT NOT NULL,
    checkpoint_payload TEXT NOT NULL,
    source_refs TEXT NOT NULL DEFAULT '[]',
    integrity_hash TEXT,
    supersedes_checkpoint_id TEXT REFERENCES continuity_checkpoints(checkpoint_id)
);

CREATE TABLE IF NOT EXISTS source_registry (
    source_id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    storage_uri TEXT,
    content_type TEXT,
    byte_size INTEGER,
    sha256 TEXT,
    source_created_at TEXT,
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processing_state TEXT NOT NULL DEFAULT 'unprocessed'
        CHECK(processing_state IN ('unprocessed','queued','processing','processed','deferred','error')),
    metadata TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS artifact_registry (
    artifact_id TEXT PRIMARY KEY,
    artifact_name TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    version TEXT,
    workstream_id TEXT REFERENCES workstreams(workstream_id),
    storage_uri TEXT,
    content_hash TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','in_progress','verified','released','superseded','archived')),
    derived_from TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS tasks_parent_idx ON tasks(parent_task_id);
CREATE INDEX IF NOT EXISTS tasks_workstream_status_priority_idx ON tasks(workstream_id,status,priority);
CREATE INDEX IF NOT EXISTS events_type_time_idx ON continuity_events(event_type,occurred_at DESC);
CREATE INDEX IF NOT EXISTS events_workstream_time_idx ON continuity_events(workstream_id,occurred_at DESC);
CREATE INDEX IF NOT EXISTS checkpoints_created_idx ON continuity_checkpoints(created_at DESC);
CREATE INDEX IF NOT EXISTS checkpoints_supersedes_idx ON continuity_checkpoints(supersedes_checkpoint_id);
CREATE INDEX IF NOT EXISTS source_state_idx ON source_registry(processing_state);
CREATE INDEX IF NOT EXISTS artifact_workstream_idx ON artifact_registry(workstream_id,status);

-- Append-only mirror behavior matches the live trigger contract. Inserts remain
-- possible in disposable local fixtures; updates/deletes are rejected.
CREATE TRIGGER IF NOT EXISTS continuity_events_immutable_update
BEFORE UPDATE ON continuity_events BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS continuity_events_immutable_delete
BEFORE DELETE ON continuity_events BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS checkpoints_immutable_update
BEFORE UPDATE ON continuity_checkpoints BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS checkpoints_immutable_delete
BEFORE DELETE ON continuity_checkpoints BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS source_registry_immutable_update
BEFORE UPDATE ON source_registry BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS source_registry_immutable_delete
BEFORE DELETE ON source_registry BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS artifact_registry_immutable_update
BEFORE UPDATE ON artifact_registry BEGIN SELECT RAISE(ABORT,'immutable_record'); END;
CREATE TRIGGER IF NOT EXISTS artifact_registry_immutable_delete
BEFORE DELETE ON artifact_registry BEGIN SELECT RAISE(ABORT,'immutable_record'); END;

CREATE TRIGGER IF NOT EXISTS tasks_touch_updated_at
AFTER UPDATE ON tasks WHEN NEW.updated_at=OLD.updated_at
BEGIN
    UPDATE tasks SET updated_at=CURRENT_TIMESTAMP WHERE task_id=NEW.task_id;
END;
CREATE TRIGGER IF NOT EXISTS workstreams_touch_updated_at
AFTER UPDATE ON workstreams WHEN NEW.updated_at=OLD.updated_at
BEGIN
    UPDATE workstreams SET updated_at=CURRENT_TIMESTAMP WHERE workstream_id=NEW.workstream_id;
END;
