# The hand-off design

Notes on the routing and thinking method, so it can be reused or argued with.

## The problem

Two assistants, each better at half the job:

- **Muse** — a conversational model in a consumer app, with an avatar, a voice,
  a phone's camera and speaker, and no knowledge of the house.
- **Hermes** — an agent with tools, memory and a Home Assistant integration,
  with no personality worth putting on a bench.

The obvious wiring is one tool: Muse asks Hermes, gets an answer, says it. It
is also the wrong wiring for a voice device. The tool call blocks, Muse has
nothing to say while it waits, and fifteen seconds of silence in a kitchen
reads as a broken device. Users do not measure latency; they measure whether it
answered.

## The method: make the wait part of the conversation

1. **Acknowledge out loud, immediately.** The first tool returns in half a
   second carrying the sentence to say. The acknowledgement arrives as a *tool
   result* rather than being left to the model to compose, so it cannot be
   skipped for being impolite or for the model deciding it already knows the
   answer. What it cannot control is the runtime: whether that text is voiced
   before the next tool call, or held back for one final utterance, is a model
   and speech-runtime decision. That is the design's load-bearing assumption and
   the experiment at the end of this document tests it.
2. **Do the work somewhere else.** The tool detaches a worker, so the device can
   return to Muse while the answer is being computed.
3. **Collect, then speak.** The second tool blocks on the worker's result file
   and returns the answer as data. Muse rephrases it.

The two beats are the whole design. Collapsing them back into one blocking
command is the regression to watch for in review.

## Tiers, so most questions never wait

| Tier | Who answers | Latency | Examples |
|---|---|---|---|
| 1 | Muse itself | instant | general knowledge, chat, arithmetic, timers, "what's this?" over the camera |
| 2 | `home.state` + Muse's wording | <1 s | who is home, is the garage open, how warm is it, is the car charged |
| 3 | Hermes via escalate/collect | 15–20 s, announced | why, when, what happened, habits, anything acted on |

The tiers are enforced by **description**, not by code. Each tool's description
says when it is appropriate, and the tier-2 description says to try it first —
because the cheapest answer is the one that does not leave the device. In
practice tier 2 absorbs the questions people ask constantly, which is what
keeps the 20-second path rare enough to tolerate.

## Two instruction channels, and why they are split

A Muse gadget has no `SOUL.md`. The equivalent is `device.guide`: the Linux SDK
reads `musegadget/data/guide.md` from the installed package, registers it in
`link.register`, and serves it as a `device.guide` command. That text travels
with the device and tells the model what the device is and how to behave on it
— the persona and routing channel.

| Channel | Lives in | Survives an SDK upgrade | Use it for |
|---|---|---|---|
| Device guide | inside the installed package | **no** — rebuilt venv | persona, routing order, house's cast, "never go quiet" |
| Tool descriptions | `/etc/musegadget/commands.d/*.json` | yes | mechanics: what a tool does, when to call it, what to do next |

So: mechanics in the descriptions, personality in the guide, and re-run
`install-guide.sh` after every upgrade.

On the Hermes side the mirror is a block in `SOUL.md` (`hermes-kitchen-soul.md`):
one sentence of answer, no entity ids or ISO timestamps, name a stale sensor
rather than quoting it, check before asserting, and describe an action as you
take it.

## Failure paths are part of the design

| What happened | What the device says |
|---|---|
| Hermes still working at the collection deadline | "Hermes is still working on that one" + offer to try again |
| Hermes unreachable, or the agent returns nothing | "I couldn't reach Hermes just now", and Muse answers from its own knowledge, flagged as a guess |
| No escalation in progress | "I haven't asked Hermes anything yet" |
| Worker died, or never started | "I couldn't reach Hermes just now" |
| Job id unknown, or the job file was pruned | "That check went missing" |

Every one of those is a `say` field in the tool result. A bare error string
gets read aloud verbatim and sounds like a malfunction; a written line sounds
like an assistant.

## The experiment that would kill this design

Half a day, almost all of it pairing the SDK; the trials take about 30 minutes.
The Pi is not the risk here, so any Linux host will do.

Install two stub commands: `escalate` returns the real `say_now` payload
immediately, and `collect` sleeps 15 seconds and returns a sentinel string. Ask
ten spoken questions that route to `escalate`, recording the room audio against
the journal timestamps.

**The design is dead if either happens in three or more of the ten trials:**

- no speech starts within about 3 seconds of the `escalate` invoke, while
  `collect` is still blocking; or
- `collect` is not invoked in the same turn.

Add two controls, because both could make a passing result meaningless:

1. A single blocking 15-second tool whose description says "say 'let me check'
   before calling it". If that speaks first just as reliably, the two-beat split
   is not what produces the acknowledgement.
2. A stub that prints `{"say": ...}` and exits 1, to see whether `musegadget`
   drops stdout on a non-zero exit — the error paths depend on it.

## Deliberate non-goals

- **Not a private voice path.** Audio still goes to the cloud. If that is the
  requirement, the answer is a local pipeline (Home Assistant Assist with Whisper
  and Piper, conversation engine already the local agent), and you give up the
  personality that motivated this build.
- **Not a replacement for the agent's own UI.** The gadget is a doorway, not a
  dashboard.
- **Not a way to make the deep answers fast.** They are not fast. They are
  announced.

## Open questions

1. Will Muse call `collect` in the same turn as `escalate`? If it does not, the
   design needs a follow-up phrasing ("ask me again in a moment") or a
   different mechanism entirely.
2. Does Muse speak the acknowledgement *before* the second tool call, or does it
   batch everything into one final utterance? The second behaviour would make the
   wait silent again.
3. Is two sentences enough for Hermes' answers in practice, or does the useful
   part land in sentence three?
4. Could the gadget push the answer back into the conversation itself (rather
   than Muse pulling it), removing the model's scheduling from the critical path?
   The SDK can send device→chat messages and subscribe to chat replies; whether
   that composes into an unsolicited spoken reply is untested.
