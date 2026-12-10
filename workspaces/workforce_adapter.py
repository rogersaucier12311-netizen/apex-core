"""Read-only adapter from the canonical workforce SQLite registry to workspaces.

This replaces the duplicate JSON worker store as the source of identity for
new workspaces when explicitly injected. It does not register or activate
workers and it never writes to the workforce database.
"""
class WorkforceRegistryProvider:
    def __init__(self, registry):
        if not callable(getattr(registry,"get_worker",None)):
            raise TypeError("registry must expose get_worker(worker_id)")
        self.registry=registry

    @staticmethod
    def _project(worker):
        if worker is None: return None
        worker_id=worker.get("id") or worker.get("worker_id")
        role=worker.get("role_id") or worker.get("role")
        if not worker_id or not role:
            raise ValueError("canonical workforce record lacks worker ID or role ID")
        return {
            "worker_id":worker_id,
            "role":role,
            "status":worker.get("status"),
            "capabilities":list(worker.get("capabilities") or []),
            "template_version":worker.get("template_version"),
            "provenance":{
                "source_registry":"workforce.registry",
                "worker_id":worker_id,
                "updated_at_ms":worker.get("updated_at_ms"),
                "triggered_by":worker.get("triggered_by")
            }
        }

    def get_worker(self, worker_id):
        """Return a workspace-compatible projection, without copying state."""
        return self._project(self.registry.get_worker(worker_id))

    def list_workers(self, status=None, role=None):
        """List projected workforce records when the source supports listing."""
        listing=getattr(self.registry,"list_workers",None)
        if not callable(listing):
            raise TypeError("canonical registry does not expose list_workers")
        rows=listing(status=status,role_id=role)
        return [self._project(row) for row in rows]
