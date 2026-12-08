"""Capacity gate — the hardware audit gates worker generation.

The gate consumes a hardware profile file written by the hardware
profiler (a parallel worker's deliverable — this module does NOT
write the profiler and does NOT invent a profile). The profile
schema is EXACTLY::

    hardware_profile.json = {
        "host": str,
        "os": str,
        "cpu": str,
        "cpu_cores": int,
        "memory_gb": number,
        "disk_free_gb": number,
        "workers_max": int,
        "worker_cost_estimate": {"memory_gb": number,
                                 "cpu_share": number},
        "generated_at": ISO-8601,
        "source": "hardware_audit",
        "notes": []
    }

Gate rule — a new worker is generated ONLY if ALL of these hold:

1. the profile file exists and parses as valid JSON with this exact
   schema (``source`` must be ``"hardware_audit"``);
2. the profile is fresh: ``generated_at`` is no more than 7 days old
   at generation time;
3. the live-worker count is below ``workers_max``;
4. the estimated cost of one more worker fits the remaining capacity:
   remaining memory (``memory_gb`` minus live workers times the
   per-worker memory estimate) is at least the per-worker memory
   estimate, and remaining CPU (``cpu_cores`` minus live workers
   times the per-worker cpu share) is at least the per-worker cpu
   share.

Any failure REFUSES generation with a written reason — never
silently, never by generating anyway. If no profile exists, the
gate denies with reason ``"no hardware profile"``. That is correct
behaviour, not a bug: without a hardware audit there is no evidence
the host can handle another worker.

Live workers = every registered worker except retired ones (see
``WorkerRegistry.count_live_workers``): standby, active, and paused
workers all count, because they exist and will consume resources
when activated.

Stdlib only. This module reads the profile file and the registry;
it writes nothing except through the registry's refusal record
(which the generator calls, not this module).
"""

import json
import os
import time
from datetime import datetime, timezone

STALE_AFTER_S = 7 * 24 * 3600  # 7 days

REQUIRED_FIELDS = (
    "host", "os", "cpu", "cpu_cores", "memory_gb", "disk_free_gb",
    "workers_max", "worker_cost_estimate", "generated_at", "source",
    "notes",
)


def _now_ms():
    return int(time.time() * 1000)


def _parse_generated_at(value):
    """Parse an ISO-8601 timestamp to epoch ms. Returns None when
    unparsable. Accepts a trailing ``Z``."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _is_number(value):
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def validate_profile(profile):
    """Validate a parsed profile dict against the exact schema.

    Returns ``(True, None)`` when valid, else ``(False, reason)``.
    The reason names the first problem found — it is the written
    reason the gate reports when it refuses on a malformed profile.
    """
    if not isinstance(profile, dict):
        return False, "hardware profile is not a JSON object"
    for field in REQUIRED_FIELDS:
        if field not in profile:
            return False, "hardware profile missing field %r" % field
    if not isinstance(profile["host"], str) or not profile["host"].strip():
        return False, "hardware profile field 'host' must be a non-empty string"
    if not isinstance(profile["os"], str) or not profile["os"].strip():
        return False, "hardware profile field 'os' must be a non-empty string"
    if not isinstance(profile["cpu"], str) or not profile["cpu"].strip():
        return False, "hardware profile field 'cpu' must be a non-empty string"
    if (not isinstance(profile["cpu_cores"], int)
            or isinstance(profile["cpu_cores"], bool)
            or profile["cpu_cores"] <= 0):
        return False, ("hardware profile field 'cpu_cores' must be a "
                       "positive integer")
    if not _is_number(profile["memory_gb"]) or profile["memory_gb"] <= 0:
        return False, ("hardware profile field 'memory_gb' must be a "
                       "positive number")
    if not _is_number(profile["disk_free_gb"]) or profile["disk_free_gb"] < 0:
        return False, ("hardware profile field 'disk_free_gb' must be a "
                       "number >= 0")
    if (not isinstance(profile["workers_max"], int)
            or isinstance(profile["workers_max"], bool)
            or profile["workers_max"] < 0):
        return False, ("hardware profile field 'workers_max' must be an "
                       "integer >= 0")
    cost = profile["worker_cost_estimate"]
    if not isinstance(cost, dict):
        return False, ("hardware profile field 'worker_cost_estimate' "
                       "must be an object")
    for key in ("memory_gb", "cpu_share"):
        if key not in cost:
            return False, ("hardware profile worker_cost_estimate missing "
                           "field %r" % key)
        if not _is_number(cost[key]) or cost[key] <= 0:
            return False, ("hardware profile worker_cost_estimate %r must "
                           "be a positive number" % key)
    if _parse_generated_at(profile["generated_at"]) is None:
        return False, ("hardware profile field 'generated_at' is not a "
                       "valid ISO-8601 timestamp")
    if profile["source"] != "hardware_audit":
        return False, ("hardware profile field 'source' must be "
                       "'hardware_audit', got %r" % (profile["source"],))
    if not isinstance(profile["notes"], list):
        return False, "hardware profile field 'notes' must be a list"
    return True, None


def load_profile(profile_path):
    """Load and validate a profile file.

    Returns ``(profile, None)`` on success, else ``(None, reason)``.
    A missing file is ``(None, "no hardware profile")`` — the
    canonical denial reason, not an exception.
    """
    if profile_path is None or not os.path.exists(str(profile_path)):
        return None, "no hardware profile"
    try:
        with open(str(profile_path), "r", encoding="utf-8") as fh:
            profile = json.load(fh)
    except (ValueError, OSError) as exc:
        return None, "hardware profile unreadable: %s" % (exc,)
    valid, reason = validate_profile(profile)
    if not valid:
        return None, reason
    return profile, None


def check_capacity(profile_path, registry, now_ms=None):
    """Run the capacity gate for one new worker.

    ``registry`` is a :class:`workforce.registry.WorkerRegistry`.
    Returns::

        {"allowed": bool, "reason": str, "profile": <dict or None>,
         "live_workers": int, "workers_max": int or None,
         "remaining_memory_gb": float or None,
         "remaining_cpu": float or None}

    ``reason`` is the written reason: on allow it states the
    remaining capacity; on refusal it states exactly which gate
    condition failed. This function never raises for a missing,
    stale, or malformed profile — those are refusals, not errors.
    """
    now = now_ms if now_ms is not None else _now_ms()
    profile, error = load_profile(profile_path)
    if profile is None:
        return {"allowed": False, "reason": error, "profile": None,
                "live_workers": registry.count_live_workers(),
                "workers_max": None, "remaining_memory_gb": None,
                "remaining_cpu": None}
    generated_ms = _parse_generated_at(profile["generated_at"])
    age_s = (now - generated_ms) / 1000.0
    if age_s > STALE_AFTER_S:
        return {"allowed": False,
                "reason": ("stale hardware profile: generated_at %s is "
                           "%.1f days old (> 7 days)"
                           % (profile["generated_at"], age_s / 86400.0)),
                "profile": profile,
                "live_workers": registry.count_live_workers(),
                "workers_max": profile["workers_max"],
                "remaining_memory_gb": None, "remaining_cpu": None}
    live = registry.count_live_workers()
    workers_max = profile["workers_max"]
    if live >= workers_max:
        return {"allowed": False,
                "reason": ("at capacity: %d live workers, workers_max %d"
                           % (live, workers_max)),
                "profile": profile, "live_workers": live,
                "workers_max": workers_max,
                "remaining_memory_gb": None, "remaining_cpu": None}
    cost = profile["worker_cost_estimate"]
    remaining_memory = profile["memory_gb"] - live * cost["memory_gb"]
    remaining_cpu = profile["cpu_cores"] - live * cost["cpu_share"]
    if cost["memory_gb"] > remaining_memory:
        return {"allowed": False,
                "reason": ("over cost: one more worker needs %.3f GB "
                           "memory, only %.3f GB remains (%d live workers)"
                           % (cost["memory_gb"], remaining_memory, live)),
                "profile": profile, "live_workers": live,
                "workers_max": workers_max,
                "remaining_memory_gb": remaining_memory,
                "remaining_cpu": remaining_cpu}
    if cost["cpu_share"] > remaining_cpu:
        return {"allowed": False,
                "reason": ("over cost: one more worker needs %.3f CPU "
                           "share, only %.3f remains (%d live workers)"
                           % (cost["cpu_share"], remaining_cpu, live)),
                "profile": profile, "live_workers": live,
                "workers_max": workers_max,
                "remaining_memory_gb": remaining_memory,
                "remaining_cpu": remaining_cpu}
    return {"allowed": True,
            "reason": ("capacity available: %d/%d live workers, "
                       "%.3f GB memory and %.3f CPU remain after one "
                       "more worker"
                       % (live, workers_max,
                          remaining_memory - cost["memory_gb"],
                          remaining_cpu - cost["cpu_share"])),
            "profile": profile, "live_workers": live,
            "workers_max": workers_max,
            "remaining_memory_gb": remaining_memory,
            "remaining_cpu": remaining_cpu}
