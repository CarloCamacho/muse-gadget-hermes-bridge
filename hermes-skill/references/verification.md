# Verification — measured, and what each result proves

## Latency, measured on a test install

| Path | Result |
|---|---|
| `home.state` end to end | 0.3–0.6 s |
| `hermes.escalate` (including Python start-up) | 0.48–0.50 s |
| `hermes.collect` | 15.8 s, 18.3 s on two runs |
| HA `conversation/process` with the Hermes agent, direct | 10.2 s |
| Hermes gateway `/v1/chat/completions`, "reply pong" | 2.2 s streamed, 4.3 s blocked |
| Hermes gateway, one house question | 28.5 s blocked |

Conclusion used in the design: the bridge adds under a second; the 10–30 s is
Hermes' own agent loop (full toolset + system prompt). Escalation is announced
rather than accelerated, and `home.state` carries the questions asked every
day.

## Smoke tests on the gadget host

```sh
C=/etc/musegadget/hermes.env; J=/var/lib/muse-hermes/jobs

echo '{}' | MUSE_HOME_CONF=$C MUSE_JOB_DIR=$J python3 /usr/local/bin/muse-home-state.py
echo '{"question":"who is home?"}' | MUSE_HOME_CONF=$C MUSE_JOB_DIR=$J python3 /usr/local/bin/muse-hermes-job.py escalate
echo '{}' | MUSE_HOME_CONF=$C MUSE_JOB_DIR=$J python3 /usr/local/bin/muse-hermes-job.py collect
```

Expected: one JSON object each; escalate under a second; collect returns
`"status": "done"` with an `answer`.

## The pipe test that catches the hang

```sh
echo '{"question":"who is home?"}' | python3 muse-hermes-job.py escalate | cat
```

Must return in ~0.5 s. If it waits, the detached worker inherited stdout and
`musegadget` will hang the tool call until its timeout. Fix by passing
`stdin=stdout=stderr=DEVNULL`, `start_new_session=True`, `close_fds=True`.

## Regression tests worth keeping

- `echo '{}' | … collect` with no job at all → `"no escalation is in progress"`,
  exit 0, still with a `say`.
- `collect` against a job whose worker died → `"unknown job"`.
- `escalate` twice, then `collect` with no `job` id → collects the **newest**,
  not the oldest (this was a real bug: `sorted()` left the loop variable on the
  oldest entry).
- `home.state` with `{"groups":["bogus"]}` → error listing the known groups,
  exit 1.
- Every error path must print exactly one JSON object — a second result means
  an `emit()` returned instead of exiting.

## What still needs hardware

Whether Muse calls `escalate` and then `collect` in the same turn, and whether
it speaks `say_now`, are cloud-model decisions. The device side cannot enforce
them. Verify on the paired gadget with `journalctl -u musegadget -f`: two
`invoke` lines, one per command, in the same turn.
