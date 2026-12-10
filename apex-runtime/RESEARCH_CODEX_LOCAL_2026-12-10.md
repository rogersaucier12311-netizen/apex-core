# Codex Local: Official Documentation Research

**Research date:** 2026-12-10  
**Scope:** ChatGPT desktop Codex local workflows, CLI, IDE extension, settings/configuration, execution environments, worktrees, subagents/workers, sandboxing, approvals, network, skills, MCP, hooks, identity, state, enterprise controls, and cloud distinctions.  
**Source rule:** OpenAI official product, developer, and help documentation only. The live configuration reference is authoritative for individual keys; Codex changes frequently.

## 1. Executive summary

Codex Local is not merely a code editor with a model attached. It is an agentic harness combining a model/tool loop, project context, command execution, filesystem access, Git workflows, execution environments, parallel subagents, reusable skills, MCP integrations, hooks, and permission controls.

The key security distinction is:
- **Sandbox:** technical boundary on filesystem and network access.
- **Approval policy:** when the agent must stop and ask before acting.
- **Identity/workspace policy:** who is signed in, which role and organization apply, and what enterprise requirements constrain local behavior.
- **Telemetry:** evidence of what the agent attempted and did.

A prompt or AGENTS.md is not a security boundary. A policy decision is not an OS sandbox. A subagent is not a trusted principal merely because it is a worker.

## 2. Surfaces and execution modes

### Local surfaces
1. **ChatGPT desktop app in Codex mode:** project/task UI, parallel threads, worktrees, local environments, integrated terminal, Git review/actions, skills, MCP, and desktop features.
2. **Codex CLI:** interactive TUI and non-interactive `codex exec`; sessions, resume/fork, reviews, diagnostics, MCP, plugins, sandbox commands, profiles, and automation-oriented use.
3. **Codex IDE extension:** editor integration; shares agent configuration with CLI and desktop while retaining editor-specific settings.

The desktop app and IDE extension can share active chats/editor context when enabled. The explicit IDE-context control grants open editor files/context; it is not a general filesystem permission.

### Execution modes
- **Local:** current project checkout.
- **Worktree:** isolated Git worktree on the local/connected computer.
- **Cloud:** remote task workspace.
- **Work in:** distinguishes This computer and Cloud; this is separate from the worktree toggle.

Mobile can control a connected computer or cloud task; worktrees do not execute on the phone. Cloud tasks have their own files and services. Local files, processes, browser sessions, and VPN access do not automatically transfer into Cloud. Published Cloud environments are reusable starting configurations; task files remain task-specific.

Official:
- https://learn.chatgpt.com/docs/developer-settings
- https://learn.chatgpt.com/docs/cli/reference
- https://learn.chatgpt.com/docs/environments/modes
- https://learn.chatgpt.com/docs/environments/git-worktrees
- https://learn.chatgpt.com/docs/environments/cloud-environments

### 2.4 Do not conflate Codex Local, Codex Cloud, and Work Cloud

ChatGPT Work chats run in a managed environment and do not read local Codex configuration files. Local computer access with Work Cloud is a different hybrid model: cloud coordination can use approved resources on a connected local computer, with separate policy scopes for the orchestrator and local executor. Codex Cloud and Work Cloud are distinct execution environments; Codex Cloud policy does not automatically apply to Work Cloud. This separation matters when evaluating where prompts, files, credentials, network requests and tool calls actually execute.

Official references:
- https://learn.chatgpt.com/docs/developer-settings
- https://help.openai.com/en/articles/20001548-agent-security-and-local-work-sync-in-chatgpt
- https://learn.chatgpt.com/docs/config-file/config-reference

## 3. Configuration and settings

### Configuration locations and precedence
User config: `~/.codex/config.toml` or `$CODEX_HOME/config.toml`. Trusted project overrides: `.codex/config.toml`, layered from repository root down to current directory (closest wins). Profiles: `$CODEX_HOME/<profile>.config.toml`. Unix system config: `/etc/codex/config.toml`. Cloud-managed defaults and managed requirements add enterprise layers.

Ordinary config resolution is documented as:
1. CLI flags and `--config` overrides.
2. Trusted project config layers.
3. Selected profile file.
4. User config.
5. Cloud-managed defaults, when delivered.
6. System config.
7. Built-in defaults.

Requirements are constraints, not preferences. A higher-priority enforced policy can override a lower-layer value even if the latter is more specific. Untrusted projects do not load project .codex config, hooks, or rules.

### Major settings families
- Model/provider: default model, provider, model catalog, reasoning effort, verbosity/summary, custom providers, model instructions.
- Approval/permissions: approval policy, permission profiles, sandbox mode, writable roots, network settings, command rules, managed requirements.
- Agents: enabled state, concurrency cap, default subagent model/reasoning effort, interruption behavior.
- MCP: server definitions, stdio command/args/env/cwd, HTTP URL/auth, enablement, startup and tool timeouts.
- Hooks: lifecycle event declarations and execution behavior.
- Skills/plugins: discovery, enablement, marketplaces, capability configuration.
- Filesystem/state: CODEX_HOME, SQLite state, logs, history, caches, sessions.
- Web search: disabled/cached/live modes; behavior depends on client release and sandbox.
- TUI/app: terminal, notifications, editor, output, session and workspace preferences.
- Telemetry: analytics and optional OTLP, subject to client and enterprise policy.

The complete live key reference is authoritative: https://learn.chatgpt.com/docs/config-file/config-reference

### Profiles and environment variables
Modern profiles use separate files selected with `--profile`; do not rely on legacy profile tables. CLI `-c/--config` supplies one-off overrides. Project config cannot redirect host-local authentication/provider or certain machine-owned settings.

`CODEX_HOME` selects configuration, auth, logs, sessions, skills and package metadata. `CODEX_SQLITE_HOME` affects CLI/app-server SQLite state unless a higher-priority setting applies. Environment variables are scoped runtime overrides, not a replacement for versioned policy.

Official:
- https://learn.chatgpt.com/docs/config-file/config-basic
- https://learn.chatgpt.com/docs/config-file/config-advanced
- https://learn.chatgpt.com/docs/config-file/environment-variables

## 4. Models, providers, and reasoning

Codex supports OpenAI models and configurable alternative providers/gateways. Model choice and reasoning effort can be configured in user/profile/project contexts where allowed. Provider configuration may include endpoint, model list, environment-variable key name, and provider-specific options. Host-owned authentication/provider-routing values are restricted from project-local overrides.

Reasoning effort, verbosity, token use, latency, and provider selection affect quality/resource behavior; they do not grant permissions. Model catalog and valid effort levels vary by model, provider, account, workspace, and client version. Apex must log model/provider/version and cost metadata while separating model proposals from policy authorization.

## 5. Workers and subagents

Current local Codex releases support parallel subagent workflows. Built-in roles include `default`, `worker`, and `explorer`. Custom agents are standalone TOML files in user `~/.codex/agents/` or project `.codex/agents/`. Required fields include name, description, and developer instructions; model/reasoning may be customized.

Subagents inherit parent permissions, provider, and MCP servers; custom agent files cannot override those inherited permissions. Global settings include enabled state, max concurrent threads, default subagent model, default reasoning effort, and interruption messages. Each subagent does its own model/tool work and consumes additional tokens. The parent can inspect agent activity and aggregate results.

Apex should extend this with stable worker identities, signed task envelopes, explicit capability manifests, data scopes, environment bindings, budgets, deadlines, parent-child lineage, and independent verification. Workers must not mint approvals or widen permissions. Parallel outputs require contradiction resolution and evidence-based review.

Official: https://learn.chatgpt.com/docs/agent-configuration/subagents

## 6. Sandboxes, approvals, and network

Codex local sandboxing is OS-enforced. The sandbox limits filesystem and network access; approval policy separately controls when to pause for permission. OpenAI describes conservative defaults: writes inside workspace, broad reads subject to OS permissions, and network disabled unless enabled. Broad reads may still expose sensitive files readable by the host OS account. A malicious change to ignored dependencies can execute later outside the sandbox; defense in depth is required.

Platform notes:
- **macOS:** native sandbox using Seatbelt profiles and network proxy.
- **Linux:** Linux sandbox mechanisms; current documentation describes bubblewrap.
- **Windows native:** sandbox implementations include MXC and legacy/elevated fallback paths depending on compatibility/release.
- **WSL2:** Codex runs inside Linux and uses Linux sandbox rather than native Windows sandbox. WSL1 is no longer supported in current documented releases after the bubblewrap transition.
- **Codex Cloud:** separate OpenAI-managed execution environment; local policy guarantees must not be assumed to apply there.

Sandbox and approval are separate controls. Current docs describe `on-request` and `never` approval policies and granular categories; the old `untrusted` approval-policy value is retired. Project trust level is separate. Managed requirements can constrain allowed modes and policies.

Network can be disabled, allowed under configured conditions, or constrained by enterprise policy. Apex must enforce egress below the model process and validate DNS, redirects, IP literals, IPv6, localhost, metadata endpoints, proxy bypass and certificates. Exact hostname string matching alone is insufficient.

Official:
- https://learn.chatgpt.com/docs/agent-approvals-security
- https://openai.com/index/inside-the-codex-sandbox/
- https://learn.chatgpt.com/docs/windows/windows-sandbox
- https://learn.chatgpt.com/docs/windows/wsl
- https://openai.com/index/running-codex-safely/

## 7. Worktrees and environments

Git worktrees provide parallel isolated checkouts sharing Git metadata. Codex-managed worktrees are commonly chat-specific, use detached HEAD, and default under `$CODEX_HOME/worktrees`. `.worktreeinclude` can specify ignored local files needed by new worktrees. Worktree setup scripts and actions live in project .codex local-environment config. Setup scripts run at worktree creation; actions expose common run/build/test commands in the integrated terminal.

Cloud environments are separately prepared, tested, published and reused. Setup can define repositories, dependencies, install scripts, startup checks, services, environment variables, resources and network settings. Task state is distinct from the published environment template.

Apex should make environments reproducible/attestable: immutable base image, package lock, SBOM, toolchain versions, source commit, setup script digest, policy bundle and health check.

Official:
- https://learn.chatgpt.com/docs/environments/git-worktrees
- https://learn.chatgpt.com/docs/environments/local-environment
- https://learn.chatgpt.com/docs/environments/cloud-environments

## 8. Instructions, skills, rules, plugins

**AGENTS.md:** layered global/project instructions; supports AGENTS.override.md, fallback filenames and bounded aggregate size. Instructions are context, not authorization. Project guidance loads only for trusted projects.

**Skills:** reusable workflow packages around SKILL.md with optional scripts and references. Progressive disclosure loads metadata first, then instructions/assets when selected. Skills can be user, repository, admin or system scoped. A matching skill is not automatically a trusted executable.

**Rules:** command rules can allow, prompt or forbid command patterns outside sandbox depending on context. Some rules are experimental; local rules must not be assumed to govern cloud orchestration. Apex should maintain its own stable, typed, versioned, testable, deny-by-default policy language.

**Plugins:** extend capabilities/marketplaces. Review publisher, version, provenance, tools, scopes, permissions and update policy.

Official:
- https://learn.chatgpt.com/docs/agent-configuration/agents-md
- https://learn.chatgpt.com/docs/build-skills
- https://learn.chatgpt.com/docs/agent-configuration/rules
- https://learn.chatgpt.com/docs/customization/overview
- https://learn.chatgpt.com/docs/cli/reference

## 9. MCP and external tools

Codex local supports MCP servers through shared configuration:
- **STDIO:** local process with command, args, environment and working directory.
- **Streamable HTTP:** remote URL with supported bearer-token and OAuth-related authentication, plus trusted first-party session authentication where applicable.

MCP server instructions guide cross-tool workflows/rate limits. Tool annotations influence confirmation behavior. Destructive tools are privileged operations. MCP config is shared among desktop, CLI and IDE on the same host.

Apex should add per-server trust review, signed/versioned manifests, tool-level capabilities, argument schemas, data classification, egress policy, timeouts, idempotency keys, correlation IDs and explicit approval for consequential connector writes. Tool descriptions do not prove implementation safety.

Official: https://learn.chatgpt.com/docs/extend/mcp

## 10. Hooks and lifecycle automation

Codex hooks run scripts or MCP tools at lifecycle points including session start/end, prompt submission, pre/post tool use, permission requests, model requests, compaction, subagent start/stop, interruption and turn stop. Matching hooks from multiple sources may all run; matching command hooks can run concurrently. Non-managed hooks require review/trust. Hook ordering/failure behavior must be tested; hooks alone are not a complete compliance audit trail.

Apex should use a policy-enforced event bus with signed hook manifests, deterministic ordering, explicit fail-open/fail-closed behavior, bounded runtime, sandboxed hook execution, schema validation and durable external event capture.

Official: https://learn.chatgpt.com/docs/hooks

## 11. Authentication, credentials, and identity

Codex local supports ChatGPT sign-in and API-key sign-in for OpenAI models. Authentication determines applicable workspace controls/data handling. ChatGPT sign-in follows workspace permissions, RBAC, Enterprise retention and residency; API-key use follows API organization retention/data-sharing settings. Credentials may be stored in OS credential stores or `auth.json` under CODEX_HOME; file-based auth is a password-equivalent. Device-code and enterprise access-token workflows also exist.

Apex should use a vault/workload identity, short-lived scoped credentials, per-worker identity, rotation/revocation and redaction. Never put secrets in Git, prompts, logs, artifacts or audit payloads.

Official: https://learn.chatgpt.com/docs/auth

## 12. CLI, sessions, Git, and review

Documented CLI commands include interactive TUI, `codex exec`, login/logout/status, resume/fork, queue, review, doctor, feature flags, MCP, plugin/marketplace commands, sandbox, remote control, cloud tasks and shell completion. Stability varies; some commands are experimental. `codex doctor` diagnoses installation, config, auth, runtime, Git, terminal, app-server and thread inventory.

The desktop app includes Git diff review, inline comments, stage/revert by file or hunk, commit, push and pull-request creation. These do not replace branch protection, signed commits, CI, secret scanning, review or release approvals.

Apex should separate builder, reviewer and release authority. Signed release attestations bind reviewed artifacts to source commit and CI evidence.

Official:
- https://learn.chatgpt.com/docs/cli/reference
- https://learn.chatgpt.com/docs/developer-commands
- https://learn.chatgpt.com/docs/environments/local-environment

## 12.1 Desktop settings, scheduled tasks, and remote connections

The desktop settings surface extends beyond agent config.toml:
- General app settings include profile, keyboard shortcuts, notifications, appearance, personalization, memories, and archived chats.
- Project/terminal settings control where files open, how much command output appears in chats, and default terminal-tab locations.
- Git settings include branch naming, whether Codex may force-push, commit-message and PR-description prompts, and review delivery (inline or detached).
- IDE settings distinguish Codex agent behavior (shared config.toml) from editor-specific extension settings. IDE context can expose open editor files to the agent and can be disabled.
- Browser/Computer Use and remote-connection settings manage site access, connected devices, SSH hosts, and remote control. Feature availability varies by platform, workspace and rollout.

### Scheduled tasks and automations
Scheduled tasks can run recurring work in the background. In the desktop app, project-scoped tasks can run in the local project or a dedicated worktree. Local project tasks can modify the live checkout; worktree tasks isolate changes. Local scheduled tasks require the computer to remain powered on, the desktop app running, and the project available on disk. Scheduled runs use the task's default sandbox settings, so the narrowest possible permissions should be configured before enabling unattended execution.

The Scheduled management interface is in the desktop app/web, not the CLI or IDE extension. Web/mobile event-triggered tasks support documented Gmail, Slack and GitHub events; those event triggers are not available in the desktop app, Codex CLI or IDE extension. This is an important distinction between local scheduled tasks and cloud event-triggered automation. Skills/plugins may be used by eligible scheduled tasks.

### Remote connections
Codex mobile can access work on a connected macOS or Windows desktop host; the desktop app can also connect to projects on SSH hosts. Remote access uses the connected host's projects, chats, files, credentials, permissions, plugins, Computer Use/browser setup and local tools. The host must be awake, online and signed into the correct account/workspace; MFA/SSO or admin enablement may be required. A mobile controller is not itself the execution host.

Official references:
- Developer settings: https://learn.chatgpt.com/docs/developer-settings
- Scheduled tasks: https://learn.chatgpt.com/docs/automations
- Remote connections: https://learn.chatgpt.com/docs/remote-connections
- Desktop commands/settings: https://learn.chatgpt.com/docs/app/commands
- Settings reference: https://learn.chatgpt.com/docs/reference/settings

## 13. Observability and enterprise controls

Codex exposes status/usage and diagnostic surfaces, configuration, hooks and agent-native telemetry concepts. OpenAI emphasizes managed configuration, sandboxing, network policies, identity/credentials, rules and audit trails. Documentation cautions that hooks are not a complete compliance audit trail in some cloud orchestration scenarios.

Apex audit should capture sequence, actor, task/parent/worker IDs, environment/image digest, model/provider metadata, policy decision, approval ID, tool and normalized argument digest, result, artifact hashes and previous-event hash. Add external signing and immutable replication. The v0.1 SQLite chain is only a local prototype.

Enterprise settings may have separate scopes for local execution, Codex Cloud and Work Cloud. Do not assume a setting for one execution domain applies to another. Test allowed and blocked actions separately in every environment.

Official:
- https://openai.com/index/running-codex-safely/
- https://help.openai.com/en/articles/20001548-agent-security-and-local-work-sync-in-chatgpt
- https://learn.chatgpt.com/docs/config-file/config-reference

## 14. Feature comparison

| Area | Codex Local | Apex v0.1 / planned |
|---|---|---|
| Desktop/CLI/IDE | Shared config and local workflows | Architecture target; no UI yet |
| Local execution | OS sandbox + approval | No command execution; policy primitives |
| Environments | Local, worktree, Cloud | Registry/attestation planned |
| Worktrees | Isolated Git checkouts | Adapter planned |
| Agents | Built-in/custom subagents | Worker identity/capability/budget model planned |
| Models/providers | OpenAI and configured providers | Adapter planned; no model calls |
| Skills/MCP/hooks | Supported extensibility | Signed registry/broker/event bus planned |
| Network | Off/restricted/approved modes | Exact-host prototype; no proxy |
| Auth | ChatGPT/API key/keychain/file | Vault/workload identity planned |
| Audit | Logs/agent-native telemetry | SQLite hash-linked journal; no signature/WORM |
| Git/review | Diff/stage/commit/push/PR | Signed release gate planned |
| Compliance | Managed requirements/RBAC/telemetry | Controls specified; no certification |

## 15.1 Compliance-source version watch (checked 2026-12-10)

The control crosswalk must track standards revisions. NIST reports that AI RMF 1.0 is being revised and announced a draft Super Intelligence Risk Management Framework 2.0 on 2026-12-09 with comments due 2027-02-08. This is a draft, not a finalized standard. NIST SP 800-53 Release 5.2.0 was issued 2025-08-27. NIST SP 800-218 Rev. 1 / SSDF v1.2 remains an initial public draft in the NIST publication record; SP 800-218 v1.1 is the cited final version, and SP 800-218A is a final generative-AI/dual-use foundation-model community profile. Recheck status before implementation or compliance claims.

Official references:
- NIST AI RMF status: https://www.nist.gov/itl/ai-risk-management-framework
- NIST SP 800-53 Release 5.2.0: https://csrc.nist.gov/pubs/sp/800/53/r5/upd1/final
- NIST SP 800-207 Zero Trust: https://csrc.nist.gov/pubs/sp/800/207/final
- NIST SSDF publications: https://csrc.nist.gov/Projects/ssdf/publications
- ISO/IEC 42001:2023: https://www.iso.org/standard/42001
- ISO/IEC 27001:2022: https://www.iso.org/standard/27001

## 15. Research limitations

This captures official documentation available 2026-12-10. Not every account, workspace, OS, client build, plan or rollout exposes every feature. Some features are experimental. Recheck exact docs, version, platform, availability and managed-policy behavior before implementation. This Apex asset uses portable design principles, not undocumented Codex internals.
