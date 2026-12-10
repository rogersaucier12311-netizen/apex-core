"""Tests: AMACG HTTP adapter — local HTTP transport over dispatch.

Runs a real loopback server (ephemeral port, background thread)
against the same TEST-ONLY seeded mirror fixtures as
test_service.py, and exercises the adapter end to end over
``http.client``: auth (Bearer token, prefix lookup, scrypt verify,
agent-status gate, body/key agent match), envelope validation,
body cap, rate limiting, idempotency passthrough, loopback-only
binding, and the audit row for every adapter-level rejection.

No network beyond loopback; no secrets: tokens used here are
generated in-process and never written to disk.
"""

import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.audit import ensure_audit_tables
from amacg.gateway.operations import ensure_operations_tables
from amacg.gateway.registry import (
    ensure_registry_tables,
    grant_permission,
    register_agent,
    revoke_agent,
)
from amacg.gateway.service import ensure_idempotency_tables
from amacg.gateway.scope_enforcement import ensure_scope_tables, grant_scope
from amacg.http_adapter import (
    MAX_BODY_BYTES,
    RateLimiter,
    TokenStore,
    hash_token,
    make_server,
    verify_token,
)
from amacg.mirror import load_schema
from amacg.mirror.seed import seed_mirror

RESEARCHER = "agent-researcher"
WORKER = "agent-worker"
OWNER = "owner-operator"
GHOST = "agent-ghost"

READ_OPS = ["continuity.retrieve", "task.discover", "source.retrieve",
            "integrity.verify"]
RESEARCHER_OPS = READ_OPS + ["finding.register", "task.update.propose",
                             "handoff.create", "handoff.accept",
                             "handoff.complete"]
WORKER_OPS = RESEARCHER_OPS + ["task.update.apply", "event.append",
                               "checkpoint.create"]
OWNER_OPS = WORKER_OPS


def fresh_conn():
    # check_same_thread=False: the server thread serves requests on
    # this connection while the test thread owns it (single-threaded
    # server, single writer — no concurrent use).
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    load_schema(conn)
    seed_mirror(conn)
    ensure_registry_tables(conn)
    ensure_scope_tables(conn)
    ensure_operations_tables(conn)
    ensure_idempotency_tables(conn)
    ensure_audit_tables(conn)
    register_agent(conn, RESEARCHER, "Meta Muse", owner="Roger")
    register_agent(conn, WORKER, "Worker Agent", owner="Roger")
    register_agent(conn, OWNER, "Owner Operator", owner="Roger")
    for op in RESEARCHER_OPS:
        grant_permission(conn, RESEARCHER, op, granted_by="Roger")
        grant_scope(conn, RESEARCHER, op, "*", granted_by="Roger")
    for op in WORKER_OPS:
        grant_permission(conn, WORKER, op, granted_by="Roger")
        grant_scope(conn, WORKER, op, "*", granted_by="Roger")
    for op in OWNER_OPS:
        grant_permission(conn, OWNER, op, granted_by="Roger")
        grant_scope(conn, OWNER, op, "*", granted_by="Roger")
    return conn


def event_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM continuity_events").fetchone()[0]


def audit_rows(conn):
    rows = conn.execute(
        "SELECT agent_id, operation, result, detail FROM amacg_audit_log"
        " ORDER BY rowid").fetchall()
    return [(r["agent_id"], r["operation"], r["result"],
             json.loads(r["detail"])) for r in rows]


class LiveServerCase(unittest.TestCase):
    """Base: a real loopback server on an ephemeral port."""

    rate_limiter = None     # subclass override for rate-limit tests

    def get_rate_limiter(self):
        # Fresh limiter per test: buckets are per agent and must not
        # leak between tests sharing one class.
        return self.rate_limiter

    def setUp(self):
        self.conn = fresh_conn()
        self.store = TokenStore()
        self.tokens = {}
        for agent_id in (RESEARCHER, WORKER, OWNER):
            token, _entry = self.store.issue(agent_id)
            self.tokens[agent_id] = token
        self.server = make_server("127.0.0.1", 0, self.conn, self.store,
                                  rate_limiter=self.get_rate_limiter())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.conn.close()

    def request(self, method, path, body=None, token=None, headers=None,
                raw_body=None):
        hdrs = dict(headers or {})
        if token is not None:
            hdrs["Authorization"] = "Bearer " + token
        if raw_body is not None:
            data = raw_body
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        else:
            data = None
        client = http.client.HTTPConnection("127.0.0.1", self.port,
                                            timeout=10)
        try:
            client.request(method, path, body=data, headers=hdrs)
            resp = client.getresponse()
            raw = resp.read()
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except ValueError:
                parsed = None
            return resp.status, parsed, raw
        finally:
            client.close()

    def dispatch(self, agent_id, operation, params=None, **extra):
        body = {"operation": operation, "agent_id": agent_id,
                "params": params or {}}
        body.update(extra)
        return self.request("POST", "/v1/dispatch", body=body,
                            token=self.tokens[agent_id])


class TestTokenCrypto(unittest.TestCase):
    def test_hash_then_verify_round_trip(self):
        record = hash_token("test-token-123")
        self.assertTrue(record.startswith("scrypt$"))
        self.assertTrue(verify_token(record, "test-token-123"))

    def test_wrong_token_fails(self):
        record = hash_token("correct-token")
        self.assertFalse(verify_token(record, "wrong-token"))
        self.assertFalse(verify_token(record, "correct-token "))

    def test_malformed_record_fails_without_raising(self):
        for bad in ("", "not-a-record", "scrypt$zz$zz$1,2,3",
                    "bcrypt$aa$bb$1,2,3", None, 12345):
            self.assertFalse(verify_token(bad, "anything"), bad)

    def test_each_hash_uses_a_fresh_salt(self):
        self.assertNotEqual(hash_token("same"), hash_token("same"))

    def test_issue_and_authenticate(self):
        store = TokenStore()
        token, entry = store.issue("agent-x")
        self.assertEqual(entry["prefix"], token[:8])
        self.assertEqual(store.authenticate(token), "agent-x")
        self.assertIsNone(store.authenticate(token + "tampered"))
        self.assertIsNone(store.authenticate(""))

    def test_reissue_replaces_the_old_token(self):
        store = TokenStore()
        old_token, _ = store.issue("agent-x")
        new_token, _ = store.issue("agent-x")
        self.assertIsNone(store.authenticate(old_token))
        self.assertEqual(store.authenticate(new_token), "agent-x")

    def test_load_and_save_json_round_trip(self):
        store = TokenStore()
        token, _ = store.issue("agent-x")
        with tempfile.NamedTemporaryFile("w", suffix=".json",
                                        delete=False) as fh:
            path = fh.name
        try:
            store.save_json(path)
            # The file holds hashes only — never the plaintext token.
            with open(path, "r", encoding="utf-8") as fh:
                self.assertNotIn(token, fh.read())
            loaded = TokenStore.load_json(path)
            self.assertEqual(loaded.authenticate(token), "agent-x")
        finally:
            os.unlink(path)

    def test_load_json_rejects_malformed_entries(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json",
                                        delete=False) as fh:
            json.dump({"agent-x": {"prefix": "abc"}}, fh)
            path = fh.name
        try:
            with self.assertRaises(ValueError):
                TokenStore.load_json(path)
        finally:
            os.unlink(path)


class TestRateLimiter(unittest.TestCase):
    def test_burst_then_refill(self):
        limiter = RateLimiter(rate_per_minute=60, burst=2)
        self.assertTrue(limiter.allow("a", now=1000.0))
        self.assertTrue(limiter.allow("a", now=1000.0))
        self.assertFalse(limiter.allow("a", now=1000.0))
        # One token refills after 1 s at 60/min.
        self.assertTrue(limiter.allow("a", now=1001.0))
        self.assertFalse(limiter.allow("a", now=1001.0))

    def test_buckets_are_per_agent(self):
        limiter = RateLimiter(rate_per_minute=60, burst=1)
        self.assertTrue(limiter.allow("a", now=1000.0))
        self.assertTrue(limiter.allow("b", now=1000.0))
        self.assertFalse(limiter.allow("a", now=1000.0))


class TestHealthAndRouting(LiveServerCase):
    def test_health_returns_ok_and_operations(self):
        status, body, _raw = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "amacg-http-adapter")
        self.assertIn("continuity.retrieve", body["operations"])
        self.assertIn("event.append", body["operations"])

    def test_health_needs_no_auth(self):
        status, body, _raw = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_unknown_path_is_404(self):
        status, body, _raw = self.request(
            "GET", "/nope", token=self.tokens[RESEARCHER])
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

    def test_get_on_dispatch_is_405(self):
        status, body, _raw = self.request(
            "GET", "/v1/dispatch", token=self.tokens[RESEARCHER])
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["code"], "method_not_allowed")

    def test_put_on_dispatch_is_405(self):
        status, body, _raw = self.request(
            "PUT", "/v1/dispatch", token=self.tokens[RESEARCHER])
        self.assertEqual(status, 405)

    def test_dispatch_alias_path_works(self):
        status, body, _raw = self.request(
            "POST", "/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": {}},
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)


class TestDispatchOverHttp(LiveServerCase):
    def test_read_operation_end_to_end(self):
        status, body, _raw = self.dispatch(
            RESEARCHER, "continuity.retrieve",
            {"from_sequence": 1, "to_sequence": 2})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["operation"], "continuity.retrieve")
        self.assertEqual(len(body["data"]["events"]), 2)
        self.assertIsNotNone(body["audit_ref"])
        # The audit row the envelope points at exists.
        row = self.conn.execute(
            "SELECT audit_id FROM amacg_audit_log WHERE audit_id = ?",
            (body["audit_ref"],)).fetchone()
        self.assertIsNotNone(row)

    def test_write_operation_end_to_end(self):
        status, body, _raw = self.dispatch(
            WORKER, "event.append",
            {"workstream_id": "MOSA", "event_type": "gateway.note",
             "title": "via http", "summary": "s", "payload": {}})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["data"]["sequence_no"], 6)
        self.assertEqual(event_count(self.conn), 6)

    def test_unknown_operation_is_404(self):
        status, body, _raw = self.dispatch(
            RESEARCHER, "teleport.start", {})
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "unknown_operation")

    def test_missing_permission_is_403_and_writes_nothing(self):
        status, body, _raw = self.dispatch(
            RESEARCHER, "event.append",
            {"workstream_id": "MOSA", "event_type": "gateway.note",
             "title": "t", "summary": "s", "payload": {}})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "no_permission")
        self.assertEqual(event_count(self.conn), 5)

    def test_operation_validation_failure_is_400(self):
        status, body, _raw = self.dispatch(
            RESEARCHER, "continuity.retrieve", {})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_envelope_idempotency_key_replays(self):
        key = str(uuid.uuid4())
        params = {"workstream_id": "MOSA", "event_type": "gateway.note",
                  "title": "idem http", "summary": "s", "payload": {}}
        first_status, first, _ = self.dispatch(
            WORKER, "event.append", params, idempotency_key=key)
        self.assertEqual(first_status, 200)
        self.assertTrue(first["ok"], first)
        self.assertNotIn("replayed", first)
        second_status, second, _ = self.dispatch(
            WORKER, "event.append", params, idempotency_key=key)
        self.assertEqual(second_status, 200)
        self.assertTrue(second.get("replayed"))
        self.assertEqual(second["data"]["event_id"],
                         first["data"]["event_id"])
        self.assertEqual(event_count(self.conn), 6)

    def test_conflicting_envelope_and_params_idempotency_key_is_400(self):
        status, body, _raw = self.dispatch(
            WORKER, "event.append",
            {"workstream_id": "MOSA", "event_type": "gateway.note",
             "title": "t", "summary": "s", "payload": {},
             "idempotency_key": str(uuid.uuid4())},
            idempotency_key=str(uuid.uuid4()))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")


class TestAuthentication(LiveServerCase):
    def test_missing_authorization_is_401(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": {}})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")
        self.assertIsNotNone(body["audit_ref"])

    def test_wrong_token_is_401_and_token_is_not_echoed(self):
        status, body, raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": {}},
            token="wrong-token-value-12345678")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")
        self.assertNotIn(b"wrong-token-value-12345678", raw)

    def test_non_bearer_scheme_is_401(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": {}},
            headers={"Authorization": "Basic abcdefgh"})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")

    def test_body_agent_must_match_token_agent(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": WORKER,
                  "params": {}},
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")

    def test_revoked_agent_token_is_401(self):
        revoke_agent(self.conn, WORKER)
        status, body, _raw = self.dispatch(
            WORKER, "task.discover", {})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")

    def test_token_for_agent_unknown_to_registry_is_401(self):
        ghost_token, _ = self.store.issue(GHOST)  # in store, not registry
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": GHOST,
                  "params": {}},
            token=ghost_token)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "auth.failed")

    def test_auth_failure_writes_an_audit_row(self):
        before = len(audit_rows(self.conn))
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": {}},
            token="bad-token-12345678")
        self.assertEqual(status, 401)
        rows = audit_rows(self.conn)
        self.assertEqual(len(rows), before + 1)
        agent_id, operation, result, detail = rows[-1]
        self.assertIsNone(agent_id)
        self.assertEqual(operation, "auth.failed")
        self.assertEqual(result, "denied")
        self.assertEqual(detail["deny_reason"], "auth.failed")
        self.assertEqual(detail["api_key_prefix"], "bad-toke")
        # The response envelope points at that audit row.
        self.assertEqual(body["audit_ref"], self.conn.execute(
            "SELECT audit_id FROM amacg_audit_log ORDER BY rowid DESC"
            " LIMIT 1").fetchone()[0])


class TestEnvelopeValidation(LiveServerCase):
    def test_invalid_json_is_400(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch", raw_body=b"{not json",
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_non_object_json_is_400(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch", raw_body=b"[1, 2, 3]",
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_missing_operation_is_400(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"agent_id": RESEARCHER, "params": {}},
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_missing_agent_id_is_400(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "params": {}},
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_non_object_params_is_400(self):
        status, body, _raw = self.request(
            "POST", "/v1/dispatch",
            body={"operation": "task.discover", "agent_id": RESEARCHER,
                  "params": ["not", "a", "dict"]},
            token=self.tokens[RESEARCHER])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_failed")

    def test_oversize_body_is_413(self):
        oversize = b"x" * (MAX_BODY_BYTES + 1)
        status, body, _raw = self.request(
            "POST", "/v1/dispatch", raw_body=oversize,
            token=self.tokens[RESEARCHER],
            headers={"Content-Type": "application/json"})
        self.assertEqual(status, 413)
        self.assertEqual(body["error"]["code"], "request_too_large")


class TestRateLimiting(LiveServerCase):
    # Burst of 2, refill 1/minute: the third request in a row is denied.

    def get_rate_limiter(self):
        return RateLimiter(rate_per_minute=1, burst=2)

    def test_third_request_in_burst_is_429(self):
        for _ in range(2):
            status, body, _raw = self.dispatch(
                RESEARCHER, "task.discover", {})
            self.assertEqual(status, 200, body)
        status, body, _raw = self.dispatch(RESEARCHER, "task.discover", {})
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "rate_limited")
        agent_id, operation, result, detail = audit_rows(self.conn)[-1]
        self.assertEqual(agent_id, RESEARCHER)
        self.assertEqual(operation, "task.discover")
        self.assertEqual(result, "denied")
        self.assertEqual(detail["deny_reason"], "rate_limited")

    def test_rate_limit_is_per_agent(self):
        for _ in range(2):
            status, _body, _raw = self.dispatch(
                RESEARCHER, "task.discover", {})
            self.assertEqual(status, 200)
        # Another agent still has its own budget.
        status, body, _raw = self.dispatch(WORKER, "task.discover", {})
        self.assertEqual(status, 200, body)


class TestLoopbackOnly(unittest.TestCase):
    def test_non_loopback_host_is_refused(self):
        conn = fresh_conn()
        try:
            for host in ("0.0.0.0", "192.168.1.1", "example.com"):
                with self.assertRaises(ValueError, msg=host):
                    make_server(host, 0, conn, TokenStore())
        finally:
            conn.close()

    def test_localhost_host_is_accepted(self):
        conn = fresh_conn()
        try:
            server = make_server("localhost", 0, conn, TokenStore())
            server.server_close()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
