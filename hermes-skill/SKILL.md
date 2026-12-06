---
name: muse-gadget-hermes-bridge
description: Use when a Muse gadget needs Hermes home knowledge.
---

# Muse gadget → Hermes bridge

> **Proof of concept.** The device side has never run on a paired gadget; only
> the host-side scripts and the Home Assistant path are exercised. See the
> repository README for what is and is not tested.

Gives a Muse gadget (Meta's open-source Muse Gadgets SDK, Linux/Raspberry Pi
client) the household's knowledge, while Muse keeps its own personality, avatar
and fast answers. The ESP32 SDK has no equivalent of `commands.d`, so
everything here targets the Linux client. The gadget's `musegadget` daemon is the
bridge: Muse's cloud model is the brain for conversation, and it reaches Hermes
only through drop-in commands registered on the device.

The implementation is `device/` in this repository:
`muse-hermes-job.py`, `muse-home-state.py`, `commands.d/*.json`, `guide.md`,
`install.sh`, `install-guide.sh`, with the architecture in `README.md` and the
reasoning in `docs/hand-off-design.md`.

## When to use

- A Muse gadget (kitchen counter, wall panel, phone in a dock) should answer
  questions about this house, not just general knowledge.
- The user asks for a *hand-off* between Muse and Hermes rather than one
  replacing the other.
- Debugging why Muse does not use a custom command that is clearly installed.

## The three-command contract (this is the whole design)

| Command | Purpose | Latency |
|---|---|---|
| `home.state` | Read entities straight from Home Assistant, no LLM. Muse phrases the answer itself. | 0.3–0.6 s |
| `hermes.escalate` | Returns `{"status":"started","say_now":"…"}` in ~0.5 s and starts a **detached worker** that asks Hermes. | 0.5 s |
| `hermes.collect` | Blocks until the worker's answer exists, then returns it. | Hermes' think time |

**Why two beats instead of one blocking call:** the acknowledgement must come
from a tool result, not from the model's willingness. With a single blocking
command Muse goes silent for the whole think; with escalate + collect it gets a
phrase to speak within half a second, then waits. Never collapse these back
into one command for a voice device — that regression is the whole point of
the split.

Tiering keeps Muse's personality intact: general knowledge, chat, maths and
timers are answered by Muse itself; plain house facts come from `home.state`
and Muse words them; only history, judgement, memory and actions escalate.

## Where the Muse-side instructions go

A Muse gadget has no SOUL.md. The equivalent channel is **`device.guide`**:
`musegadget run` reads `musegadget/data/guide.md` from the installed package
(`device_guide.default_guide()`), registers it in `link.register`'s device
model and serves it as the `device.guide` command. That text is what tells
Muse what the device is and how to behave on it — put the routing rules,
"never go quiet" and the house's cast there (`guide.md` in the kit).

- Hard cap **4096 bytes**, UTF-8 (`device_guide.check`); aim under 3 KB.
- There is **no config/env override** — it is replaced in the installed venv,
  so **an upgrade rebuilds the venv and silently reverts it**. Re-run
  `install-guide.sh` after every `install.sh` upgrade.
- Tool descriptions are the other half of the instruction surface, and they
  live in `/etc/musegadget/commands.d/*.json`, which upgrades do not touch.
  Prefer mechanics there and persona/routing in the guide.

## Procedure

1. Confirm the HA side first — the bridge rides an agent that already exists:
   `python3 <ha-ws-helper> call assist_pipeline/pipeline/list '{}'` (any Home
   Assistant WebSocket client)
   Look for a `conversation_engine` of `conversation.extended_openai_conversation`
   (title "Hermes") and its `id` being `preferred_pipeline`.
2. Test the agent before writing any gadget code: `POST {HASS_URL}/api/conversation/process`
   with `{"text": …, "language": "en", "agent_id": "conversation.extended_openai_conversation"}`
   and read `response.speech.plain.speech`. Verified working on a test install.
3. Install on the Pi: `sudo bash install.sh --hass-url … --token-file …`.
   It writes `/etc/musegadget/hermes.env` (root:<gadget-user> 0640), the
   programs in `/usr/local/bin`, the specs in `/etc/musegadget/commands.d`,
   creates `/var/lib/muse-hermes/jobs`, restarts the service.
4. Optionally `sudo bash install-guide.sh` for the persona/routing guide.
5. Validate the specs with `scripts/validate_commands.py` (the SDK's own
   parser) — `musegadget` only *warns* on a bad file, so a typo is a tool that
   silently never appears.
6. On the paired gadget, watch `journalctl -u musegadget -f` for
   `invoke hermes.escalate` followed by `invoke hermes.collect`.

## Pitfalls

- **A detached worker must not inherit the command's pipes.** `musegadget`
  reads the command's stdout to EOF; a `Popen` child that inherits stdout keeps
  the pipe open and the tool call hangs until the timeout. Pass
  `stdin/stdout/stderr=DEVNULL`, `start_new_session=True`, `close_fds=True`.
  Verify by piping the command through `cat` — it must still return in ~0.5 s.
- **`emit()` must exit.** A helper that prints an error and returns keeps
  running and prints a second JSON object; Muse then reads two results. Every
  emit ends the process.
- **Command files must be root-owned and not group/world-writable**, and the
  directory too — the service silently skips the whole directory otherwise.
- **Names**: `lowercase.dotted`, and `system.`, `file.`, `device.`, `link.` are
  reserved. The file name *is* the command name.
- **`timeout_ms` caps at 600000**, and the Muse waits 5 s longer than declared;
  a collect that can wait 280 s needs a 300000 timeout, not 30000.
- **HA conversation `agent_id` is the domain** —
  `conversation.extended_openai_conversation`, not `conversation.<entry_id>`,
  which returns `invalid agent ID`.
- **REST `/api/conversation/process` without `agent_id` uses HA's built-in
  agent**, not the preferred pipeline; it answers about areas and intents and
  looks like Hermes is broken.
- **Muse's own tool choice is not enforceable from the device.** The result can
  carry an `instruction` and the description can say "call collect next", but
  whether it does is the cloud model's decision — test on hardware instead of
  assuming, and keep `home.state` as the always-fast path.
- **10–20 s is Hermes thinking, not the bridge**: measured on a test install, trivial 2.2 s,
  house question 28 s straight at the gateway, 10–18 s through HA's agent. If
  that is too slow the lever is a leaner Hermes lane (fewer tools, smaller
  prompt), not the bridge.

## References

- `references/tool-contract.md` — the exact JSON specs and parameter shapes.
- `references/verification.md` — measured latencies, the smoke tests, and what
  each result proves.
- `scripts/validate_commands.py` — validate a commands.d directory with the
  SDK's real parser (exit 1 if the service would skip a file).
