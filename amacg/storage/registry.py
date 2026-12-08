"""Backend registry for storage adapters.

Two registries, both explicit and in-process only:

* Location records (:mod:`amacg.storage.common`, ``LOCATIONS``) — one
  record per storage location: adapter name, inventory rows (B1–B20),
  a one-line inventory note, and an approval status
  (``"in-assignment"`` for the original four, ``"proposed"`` for
  expansions, ``"unknown"`` for the unreviewed second Supabase
  project). New locations join with
  ``common.register_location(...)`` — a record per location, no
  code change to the dispatch path.
* Backend bindings (this module) — a backend is any object
  implementing the adapter interface used by
  :mod:`amacg.storage.operations`::

    adapter.location            # "local" | "dropbox" | ... (a LOCATIONS key)
    adapter.read(record_id)     # -> record dict (with "provenance")
    adapter.write(record, idempotency_key=None)  # -> outcome dict
    adapter.snapshot(dest_dir, label=None)       # local only; others
                                                 # raise StorageError
                                                 # "unsupported_location"
    adapter.verify()            # -> {"verdict": ..., "checks": [...]}

Registration is explicit: tests and the owner CLI register the
backends they want; nothing is auto-discovered and no backend is
constructed from a network address or a credential. A live backend
does not exist in this batch — cloud adapters are built against
injected facades (see ``dropbox.py`` / ``drive.py`` / ``github.py``).
"""

from amacg.storage.common import LOCATIONS, StorageError


class _Registry:
    def __init__(self):
        self._backends = {}

    def register(self, name, adapter):
        if name not in LOCATIONS:
            raise ValueError(
                "unknown storage location %r (known: %s)"
                % (name, ", ".join(sorted(LOCATIONS))))
        if getattr(adapter, "location", None) != name:
            raise ValueError(
                "adapter location %r does not match registered name %r"
                % (getattr(adapter, "location", None), name))
        self._backends[name] = adapter
        return adapter

    def get(self, name):
        try:
            return self._backends[name]
        except KeyError:
            raise StorageError(
                "storage_unavailable",
                "no storage backend registered for location %r" % (name,),
                http_status=503) from None

    def list(self):
        return dict(self._backends)

    def clear(self):
        self._backends.clear()


_REGISTRY = _Registry()


def register_backend(name, adapter):
    """Register *adapter* under location *name* ("local"/"dropbox"/"drive")."""
    return _REGISTRY.register(name, adapter)


def get_backend(name):
    """Return the registered backend for *name* or raise StorageError."""
    return _REGISTRY.get(name)


def list_backends():
    """Return a dict of {location: adapter} for registered backends."""
    return _REGISTRY.list()


def clear_backends():
    """Remove all registered backends (tests / owner CLI)."""
    _REGISTRY.clear()
