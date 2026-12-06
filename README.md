# Muse gadget ↔ Hermes: a two-tier hand-off

> **Status: proof of concept / design write-up. Not a finished product.**
> The device-side glue here has **never been run on a paired gadget**. The
> scripts have been exercised on a desktop host against a real Home Assistant
> instance, and the latencies below are measured — but nothing in this repo has
> been through a Muse app pairing, a Raspberry Pi install, or a spoken turn on
> hardware. Treat it as a worked-out theory with working parts, not a thing you
> can `git clone` and rely on.

A design for a kitchen counter device that keeps a conversational assistant's
personality, avatar and instant answers, and hands the hard questions to a
second, more knowledgeable agent — audibly, and without a 20-second silence.

The two assistants are Meta's **Muse** (open-source [Muse Gadgets SDK][sdk],
running on a Raspberry Pi) and a local **Hermes** agent reached through Home
Assistant. Muse stays the voice. Hermes supplies the memory of the house.

[sdk]: https://github.com/facebookincubator/muse-gadget-sdk

## The idea in one paragraph

Muse is good at conversation, general knowledge and being pleasant to have in
a kitchen. It is not connected to your house. Hermes knows the house deeply but
is not a personality. Bolting them together naively — one blocking tool call —
gives you a device that goes silent for twenty seconds whenever it is asked
something real. So the hand-off is **announced rather than hidden**: Muse says
"let me check with Hermes on that", and only then waits. The acknowledgement
comes back from the tool in half a second, so the words exist before the model
is asked to say anything — the phrase is not left to the model's good manners.
Whether Muse voices it *before* the next tool call, rather than saving it for one
final utterance, is a runtime behaviour we have not tested. See the experiment in
`docs/hand-off-design.md`; if it fails, this design collapses back to a single
blocking call.

## Three commands, two tiers

| Command | What it returns | Measured on a desktop host |
|---|---|---|
| `home.state` | Raw Home Assistant entity state. No model in the path; Muse phrases the answer itself. | 0.3–0.6 s |
| `hermes.escalate` | `{"status":"started","say_now":"Let me check with Hermes on that.","job":"…"}` and starts Hermes in a **detached background worker**. | 0.5 s |
| `hermes.collect` | Blocks until the worker has the answer, then returns it. | 15–18 s (Hermes' think time) |

**Tier 1 — Muse answers.** General knowledge, chat, arithmetic, timers, what is
in front of the camera. No tool call, no latency, personality intact.

**Tier 2 — facts, fast.** `home.state` reads entities in under a second and
Muse words the result itself. Most kitchen questions live here: who is home, is
the garage open, how warm is it.

**Tier 3 — escalate.** History, judgement, memory, actions. The answer comes
from Hermes, and the wait is prefaced out loud.

## How the pieces join up

```
    phone / panel        Pi (musegadget)              Home Assistant
 ┌──────────────┐ Wi-Fi ┌────────────────────┐ HTTPS ┌──────────────────────┐
 │  Muse app    │──────▶│ home.state         │──────▶│ /api/conversation/   │
 │  UI, mic,    │ cloud │ hermes.escalate ─┐ │       │   process            │
 │  speaker,    │◀──────│ hermes.collect ◀─┘ │◀──────│ agent: Hermes        │
 │  avatar      │ audio └────────────────────┘       └──────────┬───────────┘
 └──────────────┘         detached worker                      │
                          writes a job file                   Hermes
```

The gadget's `musegadget` daemon is the bridge. Commands are declared as JSON
files in `/etc/musegadget/commands.d/`; Muse calls them as tools. Credentials
sit in one file readable only by the gadget's account.

## What is tested and what is not

| Claim | State |
|---|---|
| Home Assistant's Hermes conversation agent answers over REST | **Tested** against a live instance |
| `home.state` returns entity state in under a second | **Tested** |
| `escalate` returns in ~0.5 s and starts a detached worker | **Tested**, including that the worker does not hold the command's stdout open |
| `collect` returns the worker's answer | **Tested**, 15–18 s |
| Command JSON validates against the SDK's own parser | **Tested** with the parser from the SDK repo |
| Guide fits the SDK's 4096-byte `device.guide` limit | **Tested** with the SDK's `device_guide.check` |
| Installation on a Raspberry Pi | **Not tested** — no Pi in the loop |
| `musegadget` registers the commands with Muse | **Not tested** |
| Muse calls escalate, then collect, in one turn | **Not tested** — a cloud-model decision we cannot enforce |
| Muse voices the acknowledgement before the second call | **Not tested** — the design's whole premise; see the falsifying experiment |
| Muse speaks the acknowledgement before the answer | **Not tested** |
| Two-way audio, wake word, video | Out of scope entirely |

The last four rows are the interesting ones, and they are exactly why this is
published as a theory rather than a release.

## Layout

```
device/                    the gadget side
  muse-hermes-job.py       escalate + collect (one program, two modes)
  muse-home-state.py       instant entity reads
  commands.d/              the three tool declarations Muse registers
  guide.md                 what the gadget tells Muse about itself (its "SOUL")
  hermes-kitchen-soul.md   the receiving half: a block for Hermes' own SOUL.md
  install.sh               credentials, programs, commands, service restart
  install-guide.sh         installs guide.md over the SDK default
  optional/                the older single blocking call, superseded
hermes-skill/              the same procedure as a Hermes skill, for reuse
docs/hand-off-design.md    the routing and thinking method, in prose
.env.example               the four settings, none of them real
```

## Installing (as designed, not yet validated)

1. Install and pair the Muse Linux SDK on the Pi, per its own README.
2. `sudo bash device/install.sh --hass-url https://ha.example.com --token-file hass.token`
   — needs a long-lived Home Assistant token.
3. `sudo bash device/install-guide.sh` — installs the personalisation guide.
4. On the gadget: `journalctl -u musegadget -f`, then ask something only the
   house knows, and watch for `invoke hermes.escalate` then `invoke hermes.collect`.

## Things that bit us, worth knowing

- **A detached worker must not inherit the command's pipes.** `musegadget` reads
  a command's stdout to EOF, so a `Popen` child that inherits it keeps the tool
  call open until timeout. `start_new_session=True` plus `DEVNULL` on all three
  descriptors, and test by piping the command through something that waits for
  EOF.
- **A helper that prints an error must also exit.** Returning instead of raising
  gets you a second JSON object on stdout, and the model reads both.
- **`musegadget` only warns on a bad command file** — it logs and skips. A typo
  is a tool that silently never appears. `hermes-skill/scripts/validate_commands.py`
  runs the SDK's real parser and exits non-zero instead.
- **The device guide has no config override.** It lives inside the installed
  package, so an upgrade rebuilds the venv and reverts it. The command
  descriptions live in `/etc/musegadget/commands.d` and survive upgrades — so
  mechanics belong there, persona in the guide.

## Limits and open questions

- **The escalation decision belongs to Muse's model.** The tool descriptions and
  the returned `instruction` push hard, but nothing on the device can force a
  second tool call. Whether this design works at all depends on that behaviour.
- **15–18 s is the local agent thinking**, not the bridge: the same question
  answered directly by the agent's HTTP API took 28 s, and a trivial one 2 s.
  The next lever is a leaner agent lane (fewer tools, smaller prompt), not more
  glue.
- **The microphone and audio still go to Meta's cloud.** This design gives Muse
  reach into the house; it does not give the house a private voice path.
- **A long-lived Home Assistant token sits on the device**, readable by the
  account the gadget runs as. Scope it to its own low-privilege HA user.

## Credits and licence

Not affiliated with Meta. The Muse Gadgets SDK is Apache-2.0; this repository is
MIT-licensed glue and prose. `device/guide.md` is written from scratch, not copied from the SDK.
