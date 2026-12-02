"""Small shared helpers (mirrors handoff-core/agios/util.py so this
package does not import the core for pure functions)."""

import hashlib
import json
import time
import uuid


def now_ms():
    return int(time.time() * 1000)


def new_id(prefix):
    return prefix + "_" + uuid.uuid4().hex


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()
