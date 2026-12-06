# Command specs, verbatim

The three files that go in `/etc/musegadget/commands.d/` (root-owned, mode
0644). Copy them as-is; the descriptions are load-bearing — they are how the
Muse cloud model learns the routing, so shortening them changes behaviour.

Note `exec` is an argv list, not a shell string: `musegadget` runs it with no
shell, as the gadget account, with the declared parameters as one JSON object
on stdin.

## home.state.json

```json
{
  "description": "Read the live state of the house directly and cheaply: who is home, the kitchen temperature, air conditioning, outside conditions, the garage door, the front lock and the car. No model sits in this path, so it answers immediately. ALWAYS try this first for a factual question — you can answer it yourself in your own words without bothering Hermes. Only escalate what this cannot answer.",
  "exec": ["/usr/bin/python3", "/usr/local/bin/muse-home-state.py"],
  "optional": {
    "groups": {"type": "array", "description": "Any of: presence, climate, outside, openings. Omit for all of them."},
    "entities": {"type": "array", "description": "Exact Home Assistant entity ids to read instead of a group."}
  },
  "timeout_ms": 15000
}
```

## hermes.escalate.json

```json
{
  "description": "Hand a question to Hermes, the household agent, when it needs the house's knowledge: who or where people are, sensor and appliance history, why something happened, what was said earlier, anything about the car, or any home-automation action. Returns immediately with a phrase to say out loud, and starts Hermes working in the background. Call hermes.collect straight after, in the same turn, to get the answer. Do not answer from your own knowledge once you have started an escalation.",
  "exec": ["/usr/bin/python3", "/usr/local/bin/muse-hermes-job.py", "escalate"],
  "required": {
    "question": {"type": "string", "description": "The user's question in their own words, unabridged, including any context they gave. Hermes cannot see your conversation, so restate who and what the question is about."}
  },
  "optional": {
    "spoken": {"type": "boolean", "description": "true (default) for an answer short enough to read aloud; false when the user wants detail on screen."}
  },
  "timeout_ms": 10000
}
```

## hermes.collect.json

```json
{
  "description": "Wait for the answer to a hermes.escalate you just started, and return it. Call this immediately after hermes.escalate, in the same turn, so the user hears the acknowledgement and then the answer. If it says Hermes is still working, tell the user that and offer to try again in a moment.",
  "exec": ["/usr/bin/python3", "/usr/local/bin/muse-hermes-job.py", "collect"],
  "optional": {
    "job": {"type": "string", "description": "The job id hermes.escalate returned. Omit to collect the most recent escalation."},
    "wait_seconds": {"type": "integer", "description": "How long to wait for Hermes, 1-280 seconds. Default 75. Use a smaller value when the user seems impatient."}
  },
  "timeout_ms": 300000
}
```

## Result shapes

| Command | Result |
|---|---|
| `home.state` | `{"presence": {"person.owner": {"state": "home", "name": "Owner", "updated": "…"}, …}, "climate": {…}, …}` |
| `hermes.escalate` | `{"status": "started", "job": "<12 hex>", "say_now": "Let me check with Hermes on that.", "instruction": "Speak say_now immediately, …"}` |
| `hermes.collect` | `{"status": "done", "job": "…", "answer": "…", "source": "hermes", "instruction": "Answer the user using this, do not read it out as a quote."}` |
| `hermes.collect` (slow) | `{"status": "still_working", "job": "…", "say": "Hermes is still working on that one."}` |
| any failure | `{"error": "…", "say": "I couldn't reach Hermes just now."}` — non-zero exit |

`say_now` and `say` exist so the model has something to say even on the sad
paths; a bare error string gets read out verbatim and sounds broken.

## Configuration file

`/etc/musegadget/hermes.env`, `root:<gadget-user>` mode 0640:

```
HASS_URL=https://ha.example.com
HASS_TOKEN=<long-lived token>
HA_HERMES_AGENT=conversation.extended_openai_conversation
HERMES_ACK=Let me check with Hermes on that.
```

`MUSE_HOME_CONF` overrides the path, `MUSE_JOB_DIR` the job directory
(default `/var/lib/muse-hermes/jobs`) — both are how the smoke tests run
without root.
