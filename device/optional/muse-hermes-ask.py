#!/usr/bin/env python3
"""Muse gadget drop-in command: ask Hermes about this home.

Muse (the cloud assistant behind the gadget) invokes this through
`musegadget`'s commands.d mechanism. The parameters arrive as one JSON object
on stdin:

    {"question": "is anyone home?", "spoken": true}

and a JSON object on stdout becomes the tool result Muse sees. The answer
comes from Hermes, reached through Home Assistant's `Hermes` conversation
agent (`extended_openai_conversation`), so it carries the household's
knowledge: who is home, sensor state, history, and the agent's own memory
and tools.

Credentials come from an env file readable only by the account the gadget
runs as:

    HASS_URL=https://ha.example.com
    HASS_TOKEN=<long-lived token>
    HA_HERMES_AGENT=conversation.extended_openai_conversation   # optional
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

CONF_PATH = os.environ.get("MUSE_HOME_CONF", "/etc/musegadget/hermes.env")
DEFAULT_AGENT = "conversation.extended_openai_conversation"
HTTP_TIMEOUT = 150


def load_conf(path: str) -> dict:
    conf = {}
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                conf[key.strip()] = value.strip().strip('"').strip("'")
    except OSError as exc:
        raise SystemExit(json.dumps({
            "error": f"cannot read {path}: {type(exc).__name__}",
        }))
    return conf


def fail(message: str, code: int = 1) -> None:
    print(json.dumps({"error": message}))
    raise SystemExit(code)


def ask(hass: str, token: str, agent: str, question: str, spoken: bool) -> dict:
    if spoken:
        question += " Answer in no more than two short spoken sentences."
    body = json.dumps({
        "text": question,
        "language": "en",
        "agent_id": agent,
    }).encode()
    req = urllib.request.Request(hass + "/api/conversation/process", data=body, method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        return {"error": f"home assistant HTTP {exc.code}", "detail": detail}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"error": f"home assistant unreachable: {type(exc).__name__}"}

    response = payload.get("response") or {}
    speech = ((response.get("speech") or {}).get("plain") or {}).get("speech")
    if not speech:
        return {
            "error": "hermes returned no answer",
            "response_type": response.get("response_type"),
            "data": response.get("data"),
        }
    return {
        "answer": speech,
        "source": "hermes",
        "response_type": response.get("response_type"),
        "conversation_id": payload.get("conversation_id"),
    }


def main() -> None:
    raw = sys.stdin.read().strip() or "{}"
    try:
        params = json.loads(raw)
    except ValueError:
        fail("parameters must be a JSON object")
    question = params.get("question")
    if not isinstance(question, str) or not question.strip():
        fail("question is required")
    spoken = params.get("spoken", True)
    if not isinstance(spoken, bool):
        fail("spoken must be a boolean")

    conf = load_conf(CONF_PATH)
    hass = (conf.get("HASS_URL") or "").rstrip("/")
    token = conf.get("HASS_TOKEN")
    if not hass or not token:
        fail(f"HASS_URL and HASS_TOKEN must be set in {CONF_PATH}")

    result = ask(hass, token, conf.get("HA_HERMES_AGENT") or DEFAULT_AGENT,
                 question.strip(), spoken)
    print(json.dumps(result))
    if "error" in result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
