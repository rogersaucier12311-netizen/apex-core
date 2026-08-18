#!/usr/bin/env python3
import json
import os
import sys
import urllib.request

base = os.environ.get("OLLAMA_HOST", "http://172.30.0.1:11434").rstrip("/")
url = f"{base}/api/tags"

try:
    with urllib.request.urlopen(url, timeout=10) as response:
        payload = json.load(response)
except Exception as exc:
    print(f"OLLAMA_UNREACHABLE: {exc}", file=sys.stderr)
    sys.exit(1)

print("OLLAMA_ONLINE")
print(f"HOST={base}")
for model in payload.get("models", []):
    details = model.get("details", {})
    print(
        f"- {model['name']} | "
        f"{details.get('parameter_size', 'unknown')} | "
        f"{details.get('quantization_level', 'unknown')}"
    )
