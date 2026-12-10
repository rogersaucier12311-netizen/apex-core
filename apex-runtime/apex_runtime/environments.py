"""Environment metadata and fail-closed admission checks; no environment is provisioned."""
from dataclasses import dataclass
from enum import Enum

class EnvironmentKind(str, Enum):
    LOCAL = "local"
    WORKTREE = "worktree"
    CONTAINER = "container"
    WSL2 = "wsl2"
    REMOTE = "remote"
    CLOUD = "cloud"
    EDGE = "edge"

@dataclass(frozen=True)
class EnvironmentSpec:
    environment_id: str
    kind: EnvironmentKind
    workspace_roots: tuple[str, ...]
    sandbox_enforced: bool
    network_mode: str = "deny"
    allowed_hosts: tuple[str, ...] = ()
    ephemeral: bool = True
    privileged: bool = False
    image_digest: str = ""
    policy_digest: str = ""

    def admission_errors(self) -> tuple[str, ...]:
        errors = []
        if not isinstance(self.kind, EnvironmentKind): errors.append("environment kind must be a recognized EnvironmentKind value")
        if not self.environment_id or not self.workspace_roots: errors.append("environment ID and at least one workspace root are required")
        if not self.sandbox_enforced: errors.append("OS/runtime sandbox enforcement is not attested")
        if self.privileged: errors.append("privileged execution environments are prohibited")
        if self.network_mode not in {"deny", "restricted", "allow"}: errors.append("unknown network mode")
        if self.network_mode == "restricted" and not self.allowed_hosts: errors.append("restricted network mode requires an explicit host allowlist")
        if self.network_mode == "allow": errors.append("unrestricted network mode is prohibited")
        if self.kind == EnvironmentKind.CONTAINER and not self.image_digest.startswith("sha256:"):
            errors.append("container environment requires an immutable sha256 image digest")
        if self.kind in {EnvironmentKind.REMOTE, EnvironmentKind.CLOUD} and not self.policy_digest:
            errors.append("remote/cloud environment requires a policy bundle digest")
        return tuple(errors)

class EnvironmentRegistry:
    def __init__(self): self._items: dict[str, EnvironmentSpec] = {}
    def register(self, spec: EnvironmentSpec) -> None:
        if spec.environment_id in self._items: raise ValueError("environment ID already registered")
        self._items[spec.environment_id] = spec
    def get(self, environment_id: str) -> EnvironmentSpec: return self._items[environment_id]
    def admit(self, environment_id: str) -> tuple[bool, tuple[str, ...]]:
        errors = self.get(environment_id).admission_errors()
        return (not errors, errors)
