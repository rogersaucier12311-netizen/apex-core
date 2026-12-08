#!/usr/bin/env python3
"""Read-only hardware audit (WF2-03, Batch 2).

Collects host capabilities (OS, CPU model/cores, RAM total/free, disk
total/free per volume, network interfaces, Python version, available
tools) into a structured profile and writes ``hardware_profile.json``.

Runs on Windows (the Lenovo, via Python) and degrades honestly on
Android/Termux: anything it cannot read is reported as unavailable in
the ``notes`` / ``unavailable`` fields, never invented.

IMPORTANT: this code is designed to RUN on the target host. Running it
on this VM measures the VM, not the Lenovo or the phone. See
``RUNBOOK_2026-12-08.md`` for the procedure on each host.

``hardware_profile.json`` schema (EXACT — a parallel worker's capacity
gate consumes it; do not add, remove, or rename keys)::

    {"host": str, "os": str, "cpu": str, "cpu_cores": int,
     "memory_gb": number, "disk_free_gb": number, "workers_max": int,
     "worker_cost_estimate": {"memory_gb": number, "cpu_share": number},
     "generated_at": ISO-8601, "source": "hardware_audit", "notes": []}

workers_max derivation rule (recorded here and in README.md)
------------------------------------------------------------
One worker is costed at WORKER_MEMORY_GB (0.5 GB) of RAM and
WORKER_CPU_SHARE (0.25) of one CPU core — i.e. four workers per core
at most. The host keeps OS_RESERVE_GB (2.0 GB) for the OS, the gateway
and daily use, and the total is capped at WORKERS_CAP (16) so a
large machine does not get an unbounded worker count from a formula
that knows nothing about the gateway's single-writer serialization::

    memory_bound = floor(max(0, memory_gb - 2.0) / 0.5)
    cpu_bound    = floor(cpu_cores / 0.25)
    workers_max  = max(0, min(memory_bound, cpu_bound, 16))

The rule is deliberately conservative: it is a capacity ceiling for
the capacity gate, not a recommendation to run that many workers.
The actual worker count is a separate, owner-approved decision.
"""

import json
import os
import platform
import shutil
import socket
import sys
from datetime import datetime, timezone

# --- workers_max derivation rule (see module docstring) ---------------
WORKER_MEMORY_GB = 0.5
WORKER_CPU_SHARE = 0.25
OS_RESERVE_GB = 2.0
WORKERS_CAP = 16

DERIVATION_RULE = (
    "workers_max = max(0, min(floor(max(0, memory_gb - 2.0) / 0.5), "
    "floor(cpu_cores / 0.25), 16)); one worker costs 0.5 GB RAM and "
    "0.25 CPU core; 2.0 GB is reserved for the OS/gateway/daily use; "
    "16 is a policy cap"
)

# Exact keys of hardware_profile.json, in order. Do not change.
PROFILE_KEYS = [
    "host", "os", "cpu", "cpu_cores", "memory_gb", "disk_free_gb",
    "workers_max", "worker_cost_estimate", "generated_at", "source",
    "notes",
]

# Placeholder recorded in the profile when the CPU model string
# cannot be read (e.g. Termux on Android). The model string is
# informational only — the capacity gate needs cores/RAM/disk, not
# the model name — so it is NOT a required measurement: the audit
# still writes a profile, with this placeholder and a note, instead
# of aborting. The schema key stays ``cpu`` (str); only the value
# gains this documented placeholder.
CPU_MODEL_UNAVAILABLE = "unavailable"

# Tools whose presence is informative for the worker host. Presence is
# checked with shutil.which; absence is recorded, never an error.
TOOLS_CHECKED = [
    "python", "python3", "git", "ollama", "schtasks", "nssm", "wsl",
    "docker", "termux-job-scheduler", "syncthing",
]

_GB = 1024.0 ** 3


# ----------------------------------------------------------------------
# Low-level collectors. Each returns a value or None (unreadable), and
# records nothing by itself; collect_measurements() turns Nones into
# "unavailable" notes. Platform-specific code is guarded so the module
# imports and runs on Windows, Linux, and Android/Termux alike.
# ----------------------------------------------------------------------

def _read_cpu_model():
    """Best-effort CPU model string; None when it cannot be read."""
    if sys.platform.startswith("win"):
        ident = os.environ.get("PROCESSOR_IDENTIFIER", "").strip()
        if ident:
            return ident
    else:
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8",
                      errors="replace") as fh:
                for line in fh:
                    if line.startswith("model name"):
                        _, _, value = line.partition(":")
                        value = value.strip()
                        if value:
                            return value
                    if line.startswith("Hardware"):
                        _, _, value = line.partition(":")
                        value = value.strip()
                        if value:
                            return value
        except OSError:
            pass
    proc = platform.processor().strip()
    return proc or None


def _read_memory_windows():
    """(total_gb, free_gb) via GlobalMemoryStatusEx, or (None, None)."""
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(
                ctypes.byref(status)):
            return None, None
        return (round(status.ullTotalPhys / _GB, 2),
                round(status.ullAvailPhys / _GB, 2))
    except Exception:
        return None, None


def _read_memory_proc():
    """(total_gb, free_gb) from /proc/meminfo, or (None, None)."""
    try:
        mem = {}
        with open("/proc/meminfo", "r", encoding="utf-8",
                  errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    try:
                        mem[parts[0][:-1]] = int(parts[1])
                    except ValueError:
                        pass
        if "MemTotal" not in mem:
            return None, None
        total = mem["MemTotal"] / 1024.0 / 1024.0  # KiB -> GiB
        free_kib = mem.get("MemAvailable", mem.get("MemFree"))
        free = None if free_kib is None else free_kib / 1024.0 / 1024.0
        return round(total, 2), (None if free is None else round(free, 2))
    except OSError:
        return None, None


def _read_memory():
    if sys.platform.startswith("win"):
        return _read_memory_windows()
    return _read_memory_proc()


def _read_volumes():
    """List of {path, total_gb, free_gb} for each readable volume."""
    candidates = []
    if sys.platform.startswith("win"):
        system_drive = os.environ.get("SystemDrive", "C:")
        candidates.append(system_drive + "\\")
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            path = letter + ":\\"
            if path not in candidates and os.path.exists(path):
                candidates.append(path)
    else:
        candidates.append("/")
        try:
            with open("/proc/mounts", "r", encoding="utf-8",
                      errors="replace") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) >= 2:
                        mount = parts[1]
                        if mount not in candidates and os.path.isdir(mount):
                            candidates.append(mount)
        except OSError:
            pass
    volumes = []
    for path in candidates:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        volumes.append({
            "path": path,
            "total_gb": round(usage.total / _GB, 2),
            "free_gb": round(usage.free / _GB, 2),
        })
    return volumes


def _primary_volume_path():
    if sys.platform.startswith("win"):
        return os.environ.get("SystemDrive", "C:") + "\\"
    return "/"


def _read_network():
    """Interface names + addresses; never makes an external connection."""
    interfaces = []
    try:
        for index, name in socket.if_nameindex():
            interfaces.append({"index": index, "name": name,
                               "addresses": []})
    except (OSError, AttributeError):
        pass
    try:
        hostname = socket.gethostname()
        by_name = {}
        for family, _socktype, _proto, _canon, sockaddr in \
                socket.getaddrinfo(hostname, None):
            addr = sockaddr[0]
            by_name.setdefault(addr, True)
        addresses = sorted(by_name)
    except socket.gaierror:
        addresses = []
    return {"interfaces": interfaces, "host_addresses": addresses}


def _read_tools():
    found = {}
    for tool in TOOLS_CHECKED:
        found[tool] = shutil.which(tool) is not None
    return found


# ----------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------

def collect_measurements():
    """Collect everything the host can report, read-only.

    Returns a dict with the raw measurements plus an ``unavailable``
    list naming every field that could not be read on this host.
    Nothing is invented: an unreadable value is None + a note.
    """
    unavailable = []
    cpu = _read_cpu_model()
    if cpu is None:
        unavailable.append("cpu model string could not be read")
    cores = os.cpu_count()
    if cores is None:
        unavailable.append("cpu core count could not be read")
    mem_total, mem_free = _read_memory()
    if mem_total is None:
        unavailable.append("total RAM could not be read")
    if mem_free is None:
        unavailable.append("free RAM could not be read")
    volumes = _read_volumes()
    if not volumes:
        unavailable.append("no disk volume could be read")
    network = _read_network()
    if not network["interfaces"] and not network["host_addresses"]:
        unavailable.append("no network interface could be listed")
    return {
        "host": platform.node() or "unknown",
        "os": platform.platform(),
        "cpu": cpu,
        "cpu_cores": cores,
        "memory_gb": mem_total,
        "memory_free_gb": mem_free,
        "volumes": volumes,
        "primary_volume": _primary_volume_path(),
        "network": network,
        "python_version": platform.python_version(),
        "tools": _read_tools(),
        "unavailable": unavailable,
    }


def derive_workers_max(memory_gb, cpu_cores):
    """Apply the workers_max derivation rule (see module docstring).

    Raises ValueError on non-numeric or negative inputs; a host with
    no usable memory or no cores gets 0, never a negative count.
    """
    if isinstance(memory_gb, bool) or not isinstance(
            memory_gb, (int, float)):
        raise ValueError("memory_gb must be a number, got %r" % (memory_gb,))
    if isinstance(cpu_cores, bool) or not isinstance(cpu_cores, int):
        raise ValueError("cpu_cores must be an int, got %r" % (cpu_cores,))
    if memory_gb < 0 or cpu_cores < 0:
        raise ValueError("memory_gb and cpu_cores must be >= 0")
    import math
    memory_bound = math.floor(max(0.0, memory_gb - OS_RESERVE_GB)
                              / WORKER_MEMORY_GB)
    cpu_bound = math.floor(cpu_cores / WORKER_CPU_SHARE)
    return max(0, min(memory_bound, cpu_bound, WORKERS_CAP))


def build_profile(measurements):
    """Build the exact-schema hardware profile from measurements.

    ``measurements`` is a dict as returned by :func:`collect_measurements`
    (tests may pass a fixture with the same keys). Raises ValueError
    when a required measurement is missing — a profile with an invented
    memory/disk value is worse than no profile. The CPU model string
    is the one exception: it is informational only, so an unreadable
    model is recorded as ``CPU_MODEL_UNAVAILABLE`` ("unavailable")
    with a note, and the profile is still built.
    """
    missing = []
    for key in ("host", "os", "cpu_cores", "memory_gb", "volumes"):
        if measurements.get(key) is None:
            missing.append(key)
    if missing:
        raise ValueError(
            "cannot build hardware profile: missing measurements: %s"
            % ", ".join(missing))
    cpu = measurements.get("cpu")
    if cpu is None:
        cpu = CPU_MODEL_UNAVAILABLE
    primary = measurements.get("primary_volume") or _primary_volume_path()
    disk_free = None
    for vol in measurements["volumes"]:
        if vol["path"] == primary:
            disk_free = vol["free_gb"]
            break
    if disk_free is None:
        disk_free = measurements["volumes"][0]["free_gb"]
    notes = list(measurements.get("unavailable") or [])
    if measurements.get("cpu") is None and \
            "cpu model string could not be read" not in notes:
        notes.append("cpu model string could not be read")
    notes.append("workers_max rule: %s" % DERIVATION_RULE)
    if measurements.get("memory_free_gb") is not None:
        notes.append("free RAM at audit time: %.2f GB"
                     % measurements["memory_free_gb"])
    return {
        "host": str(measurements["host"]),
        "os": str(measurements["os"]),
        "cpu": str(cpu),
        "cpu_cores": int(measurements["cpu_cores"]),
        "memory_gb": float(measurements["memory_gb"]),
        "disk_free_gb": float(disk_free),
        "workers_max": derive_workers_max(
            float(measurements["memory_gb"]),
            int(measurements["cpu_cores"])),
        "worker_cost_estimate": {
            "memory_gb": WORKER_MEMORY_GB,
            "cpu_share": WORKER_CPU_SHARE,
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "hardware_audit",
        "notes": notes,
    }


def validate_profile(profile):
    """Check a profile dict against the exact schema. Returns a list
    of error strings (empty = valid)."""
    errors = []
    if set(profile.keys()) != set(PROFILE_KEYS):
        errors.append("keys must be exactly %s, got %s"
                      % (PROFILE_KEYS, sorted(profile.keys())))
    if not isinstance(profile.get("host"), str):
        errors.append("host must be str")
    if not isinstance(profile.get("os"), str):
        errors.append("os must be str")
    if not isinstance(profile.get("cpu"), str):
        errors.append("cpu must be str")
    if not isinstance(profile.get("cpu_cores"), int) or isinstance(
            profile.get("cpu_cores"), bool):
        errors.append("cpu_cores must be int")
    for key in ("memory_gb", "disk_free_gb"):
        value = profile.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append("%s must be a number" % key)
    if not isinstance(profile.get("workers_max"), int) or isinstance(
            profile.get("workers_max"), bool):
        errors.append("workers_max must be int")
    cost = profile.get("worker_cost_estimate")
    if not isinstance(cost, dict) or set(cost.keys()) != {
            "memory_gb", "cpu_share"}:
        errors.append("worker_cost_estimate must be "
                      "{memory_gb, cpu_share}")
    else:
        for key in ("memory_gb", "cpu_share"):
            if isinstance(cost[key], bool) or not isinstance(
                    cost[key], (int, float)):
                errors.append("worker_cost_estimate.%s must be a number"
                              % key)
    if not isinstance(profile.get("generated_at"), str):
        errors.append("generated_at must be an ISO-8601 string")
    else:
        try:
            datetime.fromisoformat(profile["generated_at"])
        except ValueError:
            errors.append("generated_at is not ISO-8601: %r"
                          % profile["generated_at"])
    if profile.get("source") != "hardware_audit":
        errors.append("source must be 'hardware_audit'")
    if not isinstance(profile.get("notes"), list) or not all(
            isinstance(n, str) for n in profile["notes"]):
        errors.append("notes must be a list of strings")
    return errors


def write_profile(profile, path):
    """Validate and write a profile as JSON. Raises ValueError on a
    schema violation; writes nothing in that case."""
    errors = validate_profile(profile)
    if errors:
        raise ValueError("invalid hardware profile: %s" % "; ".join(errors))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(profile, fh, indent=2, sort_keys=False)
        fh.write("\n")
    return path


def main(argv=None):
    """CLI: ``python3 -m hardware.audit [--out PATH]``.

    Collects measurements on THIS host, builds the profile, validates
    it, and writes it. Exit 0 on success, 1 when a required
    measurement is missing (nothing is written then). The CPU model
    string is not required: an unreadable model is recorded as
    "unavailable" with a note and the profile is still written.
    """
    import argparse
    parser = argparse.ArgumentParser(
        description="Read-only hardware audit — writes hardware_profile.json")
    parser.add_argument("--out", default="hardware_profile.json",
                        help="output path (default: hardware_profile.json)")
    args = parser.parse_args(argv)
    measurements = collect_measurements()
    try:
        profile = build_profile(measurements)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        for note in measurements.get("unavailable", []):
            print("  unavailable: %s" % note, file=sys.stderr)
        return 1
    write_profile(profile, args.out)
    print("hardware profile written: %s" % args.out)
    print("host: %s | os: %s | cpu: %s (%d cores) | RAM: %.2f GB | "
          "disk free: %.2f GB | workers_max: %d"
          % (profile["host"], profile["os"], profile["cpu"],
             profile["cpu_cores"], profile["memory_gb"],
             profile["disk_free_gb"], profile["workers_max"]))
    for note in profile["notes"]:
        print("  note: %s" % note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
