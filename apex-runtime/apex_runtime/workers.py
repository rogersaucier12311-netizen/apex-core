"""Metadata-only worker registry and bounded lease manager; never executes code."""
from dataclasses import dataclass
from typing import Optional
import threading, time, uuid

@dataclass(frozen=True)
class WorkerSpec:
    worker_id: str
    version: str
    role: str
    capabilities: frozenset[str]
    allowed_environments: frozenset[str]
    allowed_classifications: frozenset[str] = frozenset({"public", "internal"})
    max_concurrent_leases: int = 1
    max_runtime_seconds: int = 900
    max_output_bytes: int = 1_000_000
    can_approve: bool = False
    can_change_policy: bool = False

@dataclass(frozen=True)
class WorkerLease:
    lease_id: str
    worker_id: str
    task_id: str
    environment_id: str
    capabilities: frozenset[str]
    issued_at: int
    expires_at: int

class WorkerRegistry:
    """In-memory admission control. Persistence and signed leases are future work."""
    def __init__(self):
        self._workers: dict[str, WorkerSpec] = {}
        self._leases: dict[str, WorkerLease] = {}
        self._lock = threading.RLock()

    def register(self, spec: WorkerSpec) -> None:
        if not all((spec.worker_id, spec.version, spec.role)):
            raise ValueError("worker_id, version and role are required")
        if spec.max_concurrent_leases < 1 or spec.max_runtime_seconds < 1 or spec.max_output_bytes < 1:
            raise ValueError("worker resource limits must be positive")
        if spec.can_approve or spec.can_change_policy:
            raise ValueError("worker identities cannot approve actions or change policy")
        with self._lock:
            if spec.worker_id in self._workers:
                raise ValueError("worker_id already registered; use a new immutable ID for a new version")
            self._workers[spec.worker_id] = spec

    def acquire(self, worker_id: str, task_id: str, environment_id: str, environment_kind: str,
                required_capabilities: set[str], data_classification: str, now_epoch: Optional[int] = None) -> WorkerLease:
        now = int(time.time()) if now_epoch is None else now_epoch
        with self._lock:
            spec = self._workers.get(worker_id)
            if spec is None: raise PermissionError("unknown worker identity")
            if environment_kind not in spec.allowed_environments: raise PermissionError("worker is not authorized for this environment class")
            if not required_capabilities.issubset(spec.capabilities): raise PermissionError("requested capabilities exceed worker manifest")
            if data_classification not in spec.allowed_classifications: raise PermissionError("worker is not authorized for this data classification")
            self._leases = {k:v for k,v in self._leases.items() if v.expires_at >= now}
            active = [x for x in self._leases.values() if x.worker_id == worker_id]
            if len(active) >= spec.max_concurrent_leases: raise RuntimeError("worker concurrency limit reached")
            lease = WorkerLease(str(uuid.uuid4()), worker_id, task_id, environment_id, frozenset(required_capabilities), now, now + spec.max_runtime_seconds)
            self._leases[lease.lease_id] = lease
            return lease

    def release(self, lease_id: str) -> bool:
        with self._lock: return self._leases.pop(lease_id, None) is not None

    def active_leases(self, now_epoch: Optional[int] = None) -> tuple[WorkerLease, ...]:
        now = int(time.time()) if now_epoch is None else now_epoch
        with self._lock: return tuple(x for x in self._leases.values() if x.expires_at >= now)
