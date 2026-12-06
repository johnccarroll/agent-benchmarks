#!/usr/bin/env python3
"""Stands in for `claude -p` in tests: prints canned stream-json, optionally 'solves' the task."""
import json
import os
import shutil
import sys

CANARY = "canary7f3a"
session = "fake-session-0001"


def emit(event):
    print(json.dumps(event), flush=True)


emit({"type": "system", "subtype": "hook_started", "hook_name": CANARY})
for line in sys.stdin:
    json.loads(line)
    if os.environ.get("FAKE_SOLVE"):
        shutil.copytree(os.environ["FAKE_SOLVE"], os.getcwd(), dirs_exist_ok=True)
    emit({"type": "system", "subtype": "init", "session_id": session, "model": "claude-opus-5-5",
          "apiKeySource": os.environ.get("FAKE_KEY_SOURCE", "none"), "permissionMode": "acceptEdits",
          "claude_code_version": "2.1.337", "cwd": CANARY, "mcp_servers": [{"name": CANARY}], "tools": ["Read"]})
    emit({"type": "stream_event", "event": {"type": "message_start"}})
    emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"text": CANARY}}})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": CANARY}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": CANARY, "session_id": session,
          "duration_ms": 1200, "duration_api_ms": 1000, "ttft_ms": 400, "num_turns": 3, "total_cost_usd": 0.01,
          "stop_reason": "end_turn", "terminal_reason": "completed", "permission_denials": [{"tool": CANARY}],
          "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 50, "service_tier": CANARY,
                    "cache_creation": {"ephemeral_1h_input_tokens": 50, "ephemeral_5m_input_tokens": 0}},
          "modelUsage": {"claude-opus-5-5": {}, CANARY: {}}})
