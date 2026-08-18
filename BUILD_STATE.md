# AGIOS Build State

## Confirmed working
- Ubuntu WSL is installed and operational.
- Windows-host Ollama is reachable from WSL at http://172.30.0.1:11434.
- Available Lenovo models:
  - qwen2.5:7b
  - qwen2.5-coder:7b
  - gemma4:12b
- `ollama_healthcheck.py` verifies model availability.
- Aider 0.86.2 is installed and can reach Qwen Coder.

## Current rules
- Do not commit secrets, `.env` files, models, raw archives, databases, logs, or generated artifacts.
- Do not push to GitHub without explicit approval and a secret scan.
- Aider may inspect files and create new Markdown documentation only.
- Aider may not edit existing code, run shell commands, commit, push, install packages, use Docker, or call external services.
- Docker Desktop is installed but its WSL proxy integration is currently unresolved.

## Next phase
Create source-controlled architecture and operational rules documents manually,
then use Aider only to review them before allowing limited new-file creation.
