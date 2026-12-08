"""AMACG HTTP adapter — local HTTP transport for the gateway dispatch layer.

Thin adapter only: it receives a JSON request on local HTTP,
authenticates the calling agent, hands the request to
:func:`amacg.gateway.service.dispatch`, and serialises the result.
It makes no permission decisions of its own (dispatch + the
registry do that), never touches Supabase, and never sees, holds,
or stores the Supabase ``service_role`` key — the storage backend
is the SQLite connection handed to the server at construction time
(the local mirror in dev). The production storage backend is out
of scope for this wave; only the core's storage backend ever holds
a server-side credential (design §1.5).

Design references (``amacg/docs/DESIGN_2026-12-08.md``):
    §1.5 transport — stdlib ``http.server``, loopback or Tailscale
    interface only, 1 MiB request-body cap, 30 s handler timeout,
    transport errors never leak stack traces or credential material.
    §2.2 authentication — ``Authorization: Bearer <key>`` per
    request; the key is looked up by its 8-char prefix and verified
    with ``hashlib.scrypt`` + ``hmac.compare_digest``; status must
    be ``active``; 60 requests/minute per agent, burst 10.
    §3 envelope — ``{"operation", "agent_id", "params",
    "idempotency_key"}``; ``agent_id`` in the body must match the
    key's agent; the envelope-level ``idempotency_key`` is passed
    through to dispatch.

Authentication tokens
----------------------
The staged registry (``amacg/gateway/registry.py``) stores agent
identities and permissions but no key material — the design's
``api_key_hash`` column (§1.4, ``amacg.agents``) does not exist in
the staged tables yet. The adapter therefore owns a small
per-agent token store: a JSON file mapping ``agent_id`` to
``{"prefix": <first 8 chars of the key>, "scrypt": <hash record>}``.
Only the scrypt hash + salt are stored, never the plaintext key.
The plaintext key exists only at issuance: the owner runs
``python3 -m amacg.http_adapter issue --tokens TOKENS.json
--agent-id <id>`` and hands the printed key to the agent operator
once, over a channel the owner chooses (design §2.1). A lost key
is rotated by revoking the agent and issuing a new one; there is
no key-recovery path.

Endpoints
---------
``POST /v1/dispatch`` (``/dispatch`` is accepted as an alias):
    one gateway call. Returns the dispatch envelope verbatim, with
    the HTTP status taken from ``error.http_status`` (200 on
    success). Requests rejected above dispatch (bad auth, bad
    envelope, rate limit) get the same envelope shape with an
    ``audit_ref`` pointing at the adapter's own audit row.
``GET /health``:
    unauthenticated transport metadata — ``{"ok": true, "service",
    "version", "operations"}``. Not a gateway request, so it is
    not audited and consumes no rate-limit budget.

Binding: loopback only. :func:`make_server` refuses any host that
is not ``127.0.0.1``, ``::1``, or ``localhost``. The server is
single-threaded by design (single-writer discipline for the
SQLite connection); the connection passed in must not be shared
with another thread.

Status: STAGED CODE ONLY. This adapter is not deployed, not
listening anywhere, and not connected to the live project. It is
exercised by ``amacg/tests/test_http_adapter.py`` against the
local SQLite mirror.
"""

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

from amacg.gateway.audit import log_action
from amacg.gateway.registry import get_agent
from amacg.gateway.service import OPERATIONS, dispatch

__version__ = "0.1.0"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 1024 * 1024            # design §1.5: 1 MiB body cap
HANDLER_TIMEOUT_SECONDS = 30            # design §1.5: 30 s timeout
DISPATCH_PATHS = ("/v1/dispatch", "/dispatch")
HEALTH_PATH = "/health"
TOKEN_PREFIX_LEN = 8

# Localhost-only binding (design §1.5). Any other host is refused.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

# Rate limiting (design §2.2): 60 requests/minute per agent, burst 10.
RATE_LIMIT_PER_MINUTE = 60
RATE_LIMIT_BURST = 10

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_SALT_LEN = 16


# ---------------------------------------------------------------------------
# Token hashing (design §1.4 record format, stdlib hashlib.scrypt)
# ---------------------------------------------------------------------------

def hash_token(token, *, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P):
    """Hash a plaintext token for storage.

    Returns ``"scrypt$<salt hex>$<hash hex>$<n>,<r>,<p>"``. The
    plaintext token is never stored — only this record is.
    """
    salt = secrets.token_bytes(SCRYPT_SALT_LEN)
    digest = hashlib.scrypt(token.encode("utf-8"), salt=salt,
                            n=n, r=r, p=p, dklen=SCRYPT_DKLEN)
    return "scrypt$%s$%s$%d,%d,%d" % (salt.hex(), digest.hex(), n, r, p)


def verify_token(record, token):
    """Constant-time check of *token* against a stored hash record.

    Returns False for a malformed record, a wrong token, or a
    non-string input. Never raises for bad stored data.
    """
    try:
        kind, salt_hex, digest_hex, params = str(record).split("$")
        if kind != "scrypt":
            return False
        n, r, p = (int(x) for x in params.split(","))
        expected = bytes.fromhex(digest_hex)
        digest = hashlib.scrypt(token.encode("utf-8"),
                                salt=bytes.fromhex(salt_hex),
                                n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(digest, expected)
    except (ValueError, AttributeError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Per-agent token store (hashes only — never plaintext keys)
# ---------------------------------------------------------------------------

class TokenStore:
    """Maps ``agent_id`` -> ``{"prefix", "scrypt"}`` token records.

    The store holds hashes only. Plaintext tokens exist only in the
    return value of :meth:`issue` (printed once by the owner) and
    in the caller's memory while authenticating.
    """

    def __init__(self, entries=None):
        self._entries = dict(entries or {})

    @classmethod
    def load_json(cls, path):
        """Load a token store from a JSON file (hashes only)."""
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("token file %r must hold a JSON object"
                             % (path,))
        entries = {}
        for agent_id, entry in data.items():
            if (not isinstance(entry, dict)
                    or "prefix" not in entry or "scrypt" not in entry):
                raise ValueError(
                    "malformed token entry for agent %r in %r"
                    % (agent_id, path))
            entries[agent_id] = {"prefix": str(entry["prefix"]),
                                 "scrypt": str(entry["scrypt"])}
        return cls(entries)

    def save_json(self, path):
        """Write the store (hashes only) to a JSON file."""
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self._entries, fh, indent=2, sort_keys=True)
            fh.write("\n")

    def agents(self):
        """Agent ids that hold a token record, sorted."""
        return sorted(self._entries)

    def issue(self, agent_id):
        """Issue a fresh token for *agent_id*.

        Returns ``(token, entry)``: the plaintext token (hand to the
        agent operator once, then forget it) and the stored record
        (prefix + scrypt hash), which is kept in this store. Issuing
        replaces any previous record for the agent — the old token
        stops working.
        """
        token = secrets.token_urlsafe(32)
        entry = {"prefix": token[:TOKEN_PREFIX_LEN],
                 "scrypt": hash_token(token)}
        self._entries[agent_id] = entry
        return token, entry

    def authenticate(self, token):
        """Return the ``agent_id`` for a presented token, or None.

        Lookup is by the token's 8-char prefix (design §2.2), then
        scrypt verification. A missing prefix and a wrong key are
        indistinguishable to the caller: both return None.
        """
        if not token or not isinstance(token, str):
            return None
        prefix = token[:TOKEN_PREFIX_LEN]
        for agent_id, entry in self._entries.items():
            if (entry.get("prefix") == prefix
                    and verify_token(entry.get("scrypt", ""), token)):
                return agent_id
        return None


# ---------------------------------------------------------------------------
# Rate limiting (design §2.2: 60/min per agent, burst 10)
# ---------------------------------------------------------------------------

class RateLimiter:
    """In-memory per-agent token bucket. ``allow`` is the only API."""

    def __init__(self, rate_per_minute=RATE_LIMIT_PER_MINUTE,
                 burst=RATE_LIMIT_BURST):
        self._rate = rate_per_minute / 60.0     # tokens per second
        self._burst = float(burst)
        self._buckets = {}                      # agent_id -> (tokens, last)

    def allow(self, agent_id, now=None):
        """Consume one request token for *agent_id*; False if empty."""
        now = time.monotonic() if now is None else now
        tokens, last = self._buckets.get(agent_id, (self._burst, now))
        tokens = min(self._burst, tokens + (now - last) * self._rate)
        if tokens < 1.0:
            self._buckets[agent_id] = (tokens, now)
            return False
        self._buckets[agent_id] = (tokens - 1.0, now)
        return True


# ---------------------------------------------------------------------------
# HTTP server (loopback only, single-threaded)
# ---------------------------------------------------------------------------

class GatewayHTTPServer(HTTPServer):
    """Loopback-only HTTP server fronting :func:`dispatch`."""

    daemon_threads = False
    allow_reuse_address = True

    def __init__(self, server_address, conn, token_store,
                 rate_limiter=None):
        host, _port = server_address
        if host not in LOOPBACK_HOSTS:
            raise ValueError(
                "refusing non-loopback bind host %r: the AMACG HTTP "
                "adapter binds localhost only (127.0.0.1, ::1, or "
                "localhost)" % (host,))
        self.conn = conn
        self.token_store = token_store
        self.rate_limiter = rate_limiter or RateLimiter()
        super().__init__(server_address, _GatewayRequestHandler)


def make_server(host, port, conn, token_store, rate_limiter=None):
    """Build a loopback-only :class:`GatewayHTTPServer` (not started).

    ``conn`` is the storage connection (the SQLite mirror in dev);
    it must not be shared with another thread — the server is
    single-threaded by design. ``port`` 0 picks an ephemeral port.
    """
    return GatewayHTTPServer((host, port), conn, token_store, rate_limiter)


class _GatewayRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AMACG-HTTP-Adapter/" + __version__

    # -- plumbing ------------------------------------------------------

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(HANDLER_TIMEOUT_SECONDS)
        except OSError:
            pass

    def log_message(self, *args):
        # Silent: nothing about a request (least of all headers) is
        # written to a log by this adapter.
        pass

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, code, message, operation, audit_ref):
        self._send_json(status, {
            "ok": False,
            "data": None,
            "error": {"code": code, "message": message,
                      "http_status": status},
            "audit_ref": audit_ref,
            "operation": operation,
        })

    def _audit_rejection(self, agent_id, operation, deny_reason,
                         detail_extra=None):
        """Write one audit row for a request rejected above dispatch.

        Returns the audit id for the response envelope. An audit
        failure must not mask the rejection itself, so a failure
        here falls back to a fresh id (the response still carries
        an ``audit_ref``).
        """
        audit_id = uuid.uuid4().hex
        detail = {"decision": "denied", "deny_reason": deny_reason}
        if detail_extra:
            detail.update(detail_extra)
        try:
            log_action(self.server.conn, agent_id, operation,
                       result="denied", detail=detail, audit_id=audit_id)
        except Exception:
            pass
        return audit_id

    # -- auth ----------------------------------------------------------

    def _authenticate(self):
        """Return ``(agent_id, presented_prefix)`` for the request.

        ``agent_id`` is None when no usable ``Authorization: Bearer``
        token was presented. ``presented_prefix`` is the first 8
        chars of a presented token (for the audit row, design §1.4)
        or None.
        """
        header = self.headers.get("Authorization")
        if not header:
            return None, None
        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0] != "Bearer":
            return None, None
        token = parts[1].strip()
        if not token:
            return None, None
        return (self.server.token_store.authenticate(token),
                token[:TOKEN_PREFIX_LEN])

    # -- routing -------------------------------------------------------

    def do_GET(self):
        path = urlparse(self.path).path
        if path == HEALTH_PATH:
            self._send_json(200, {
                "ok": True,
                "service": "amacg-http-adapter",
                "version": __version__,
                "operations": sorted(OPERATIONS),
            })
            return
        if path in DISPATCH_PATHS:
            self._send_json(
                405,
                {"ok": False, "data": None,
                 "error": {"code": "method_not_allowed",
                           "message": "use POST for %s" % path,
                           "http_status": 405},
                 "audit_ref": None, "operation": "unknown_operation"},
                extra_headers={"Allow": "POST"})
            return
        self._send_json(404, {
            "ok": False, "data": None,
            "error": {"code": "not_found",
                      "message": "unknown path: %r" % (path,),
                      "http_status": 404},
            "audit_ref": None, "operation": "unknown_operation"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path in DISPATCH_PATHS:
            self._handle_dispatch()
            return
        self._send_json(404, {
            "ok": False, "data": None,
            "error": {"code": "not_found",
                      "message": "unknown path: %r" % (path,),
                      "http_status": 404},
            "audit_ref": None, "operation": "unknown_operation"})

    def do_PUT(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_HEAD(self):
        self._method_not_allowed()

    def do_OPTIONS(self):
        self._method_not_allowed()

    def _method_not_allowed(self):
        self._send_json(
            405,
            {"ok": False, "data": None,
             "error": {"code": "method_not_allowed",
                       "message": "method %s is not supported"
                       % (self.command,),
                       "http_status": 405},
             "audit_ref": None, "operation": "unknown_operation"},
            extra_headers={"Allow": "GET, POST"})

    # -- dispatch ------------------------------------------------------

    def _handle_dispatch(self):
        conn = self.server.conn
        # 1. Authenticate from the header alone (no body needed). A
        # missing prefix and a wrong key are indistinguishable: 401.
        agent_id, prefix = self._authenticate()
        # 2. Body-size pre-check (design §1.5: 1 MiB cap). The body
        # is never read past the cap.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            audit_ref = self._audit_rejection(
                agent_id, "unknown_operation", "validation_failed",
                {"reason": "invalid Content-Length header"})
            self._error(400, "validation_failed",
                        "invalid Content-Length header",
                        "unknown_operation", audit_ref)
            return
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            audit_ref = self._audit_rejection(
                agent_id, "unknown_operation", "request_too_large",
                {"content_length": length})
            self._error(413, "request_too_large",
                        "request body exceeds %d bytes" % MAX_BODY_BYTES,
                        "unknown_operation", audit_ref)
            return
        if agent_id is None:
            audit_ref = self._audit_rejection(
                None, "auth.failed", "auth.failed",
                {"api_key_prefix": prefix} if prefix else None)
            self._error(401, "auth.failed",
                        "missing or invalid Authorization Bearer token",
                        "auth.failed", audit_ref)
            return
        # 3. Read + parse the body.
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            audit_ref = self._audit_rejection(
                agent_id, "unknown_operation", "validation_failed",
                {"reason": "request body is not valid JSON"})
            self._error(400, "validation_failed",
                        "request body is not valid JSON",
                        "unknown_operation", audit_ref)
            return
        if not isinstance(payload, dict):
            audit_ref = self._audit_rejection(
                agent_id, "unknown_operation", "validation_failed",
                {"reason": "request body must be a JSON object"})
            self._error(400, "validation_failed",
                        "request body must be a JSON object",
                        "unknown_operation", audit_ref)
            return
        # 4. Envelope validation (design §3).
        operation = payload.get("operation")
        body_agent = payload.get("agent_id")
        params = payload.get("params", {})
        if not isinstance(operation, str) or not operation:
            audit_ref = self._audit_rejection(
                agent_id, "unknown_operation", "validation_failed",
                {"reason": "operation must be a non-empty string"})
            self._error(400, "validation_failed",
                        "operation must be a non-empty string",
                        "unknown_operation", audit_ref)
            return
        if not isinstance(body_agent, str) or not body_agent:
            audit_ref = self._audit_rejection(
                agent_id, operation, "validation_failed",
                {"reason": "agent_id must be a non-empty string"})
            self._error(400, "validation_failed",
                        "agent_id must be a non-empty string",
                        operation, audit_ref)
            return
        if not isinstance(params, dict):
            audit_ref = self._audit_rejection(
                agent_id, operation, "validation_failed",
                {"reason": "params must be a JSON object"})
            self._error(400, "validation_failed",
                        "params must be a JSON object",
                        operation, audit_ref)
            return
        # agent_id in the body must match the key's agent (design §3).
        if body_agent != agent_id:
            audit_ref = self._audit_rejection(
                agent_id, "auth.failed", "agent_mismatch",
                {"body_agent_id": body_agent})
            self._error(401, "auth.failed",
                        "agent_id in the request body does not match the"
                        " authenticated agent",
                        "auth.failed", audit_ref)
            return
        # 5. The agent must exist and be active in the registry
        # (revoked/suspended agents fail authentication outright,
        # design §2.2 — checked live on every request so a
        # revocation takes effect immediately).
        agent = get_agent(conn, agent_id)
        if agent is None or agent.get("status") != "active":
            audit_ref = self._audit_rejection(
                agent_id, "auth.failed", "agent_not_active")
            self._error(401, "auth.failed",
                        "agent is not active",
                        "auth.failed", audit_ref)
            return
        # 6. Envelope-level idempotency_key -> params (dispatch pops
        # it from params; design §3). A conflicting key in both
        # places is ambiguous, so it is rejected.
        envelope_key = payload.get("idempotency_key")
        if envelope_key is not None:
            if ("idempotency_key" in params
                    and params["idempotency_key"] != envelope_key):
                audit_ref = self._audit_rejection(
                    agent_id, operation, "validation_failed",
                    {"reason": "conflicting idempotency_key"})
                self._error(400, "validation_failed",
                            "idempotency_key in the envelope conflicts"
                            " with the one in params",
                            operation, audit_ref)
                return
            params = dict(params)
            params["idempotency_key"] = envelope_key
        # 7. Rate limit (design §2.2), audited like any denial.
        if not self.server.rate_limiter.allow(agent_id):
            audit_ref = self._audit_rejection(
                agent_id, operation, "rate_limited")
            self._error(429, "rate_limited",
                        "rate limit exceeded for agent %r" % (agent_id,),
                        operation, audit_ref)
            return
        # 8. Dispatch. dispatch is specified not to raise; the guard
        # below exists only so a transport error never leaks a
        # traceback (design §1.5).
        try:
            result = dispatch(conn, agent_id, operation, params)
        except Exception as exc:  # noqa: BLE001 — last-resort guard
            audit_ref = self._audit_rejection(
                agent_id, operation, "internal_error",
                {"error": "%s: %s" % (type(exc).__name__, exc)})
            self._error(500, "internal_error",
                        "gateway dispatch failed",
                        operation, audit_ref)
            return
        status = 200 if result.get("ok") else result["error"]["http_status"]
        self._send_json(status, result)


# ---------------------------------------------------------------------------
# CLI: serve (owner-only, local) and issue (owner-only, prints key once)
# ---------------------------------------------------------------------------

def _load_or_new_store(path):
    if path and os.path.exists(path):
        return TokenStore.load_json(path)
    return TokenStore()


def _cmd_serve(args):
    store = TokenStore.load_json(args.tokens)
    if not store.agents():
        print("no token records in %s — issue one first "
              "(see `issue`)" % (args.tokens,), file=sys.stderr)
        return 2
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    server = make_server(args.host, args.port, conn, store)
    print("AMACG HTTP adapter listening on %s:%d (loopback only)"
          % server.server_address)
    print("agents with tokens: %s" % ", ".join(store.agents()))
    print("dispatch: POST /v1/dispatch   health: GET /health")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        server.server_close()
        conn.close()
    return 0


def _cmd_issue(args):
    store = _load_or_new_store(args.tokens)
    token, _entry = store.issue(args.agent_id)
    store.save_json(args.tokens)
    print("Issued a token for agent %r. The plaintext token exists"
          " only here — hand it to the agent operator once, over a"
          " channel you choose, then forget it. The token file %r"
          " holds only the scrypt hash, never the token itself."
          % (args.agent_id, args.tokens))
    print()
    print(token)
    print()
    print("If this token is lost or compromised, revoke the agent"
          " and issue a new one; there is no recovery path.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="amacg.http_adapter",
        description="AMACG HTTP adapter (local, loopback-only, staged).")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser(
        "serve", help="serve the gateway on local HTTP (owner-only)")
    serve.add_argument("--db", required=True,
                       help="SQLite mirror database file")
    serve.add_argument("--tokens", required=True,
                       help="JSON token file (scrypt hashes only)")
    serve.add_argument("--host", default=DEFAULT_HOST,
                       help="bind host; loopback only (default: %(default)s)")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT,
                       help="bind port (default: %(default)s)")
    serve.set_defaults(func=_cmd_serve)

    issue = sub.add_parser(
        "issue", help="issue a token for an agent (prints it once)")
    issue.add_argument("--tokens", required=True,
                       help="JSON token file to update (hashes only)")
    issue.add_argument("--agent-id", required=True,
                       help="agent id the token is issued for")
    issue.set_defaults(func=_cmd_issue)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
