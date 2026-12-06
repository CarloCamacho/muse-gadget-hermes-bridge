#!/usr/bin/env python3
"""Two-beat hand-off between the Muse gadget and Hermes.

Muse keeps the personality and the fast answers; when a question needs the
house's memory, Hermes does the thinking. The hand-off is split in two so Muse
can tell the user it is escalating instead of going quiet for half a minute:

    muse-hermes-job.py escalate   # returns in ~0.1 s: "let me check"
    muse-hermes-job.py collect    # blocks for the answer

`escalate` starts the Hermes query in a detached worker and returns an
acknowledgement immediately. `collect` waits for that worker's answer.

Parameters arrive as one JSON object on stdin, per musegadget's commands.d
contract; a JSON object on stdout is the tool result.

Job files live in $MUSE_JOB_DIR (default /var/lib/muse-hermes/jobs), one JSON
per job, written by the worker and read by `collect`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

CONF_PATH = os.environ.get("MUSE_HOME_CONF", "/etc/musegadget/hermes.env")
JOB_DIR = os.environ.get("MUSE_JOB_DIR", "/var/lib/muse-hermes/jobs")
DEFAULT_AGENT = "conversation.extended_openai_conversation"
ASK_TIMEOUT = 150          # how long the worker may wait for Hermes
COLLECT_DEFAULT_WAIT = 75  # what collect waits by default
JOB_MAX_AGE = 900          # drop job files older than this
_JOB_ID = re.compile(r"[0-9a-f]{12}")
ACK = "Let me check with Hermes on that."


# --- shared helpers ---------------------------------------------------------

def load_conf(path: str) -> dict:
    conf = {}
    with open(path, errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            conf[key.strip()] = value.strip().strip('"').strip("'")
    return conf


def emit(payload: dict, code: int = 0) -> None:
    print(json.dumps(payload), flush=True)
    raise SystemExit(code)


def read_params() -> dict:
    raw = sys.stdin.read().strip() or "{}"
    try:
        params = json.loads(raw)
    except ValueError:
        emit({"error": "parameters must be a JSON object"}, 1)
    if not isinstance(params, dict):
        emit({"error": "parameters must be a JSON object"}, 1)
    return params


def job_path(job_id: str) -> str:
    return os.path.join(JOB_DIR, job_id + ".json")


def valid_job_id(job_id: object) -> bool:
    """Job ids are our own 12 hex digits; anything else is not a path."""
    return isinstance(job_id, str) and bool(_JOB_ID.fullmatch(job_id))


def write_job(job_id: str, payload: dict) -> None:
    os.makedirs(JOB_DIR, exist_ok=True)
    tmp = job_path(job_id) + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh)
    os.replace(tmp, job_path(job_id))


def read_job(job_id: str) -> dict | None:
    try:
        with open(job_path(job_id)) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def prune_jobs() -> None:
    cutoff = time.time() - JOB_MAX_AGE
    try:
        names = os.listdir(JOB_DIR)
    except OSError:
        return
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(JOB_DIR, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.unlink(path)
        except OSError:
            pass


def newest_pending() -> str | None:
    """The newest *running* job, or None.

    Deliberately does not fall back to a finished job: collecting an answer to
    a question nobody just asked is worse than saying nothing.
    """
    try:
        entries = os.listdir(JOB_DIR)
    except OSError:
        return None
    stamped = []
    for name in entries:
        if not name.endswith(".json"):
            continue
        try:
            stamped.append((os.path.getmtime(os.path.join(JOB_DIR, name)), name))
        except OSError:
            continue  # pruned under us; look at the rest
    if not stamped:
        return None
    stamped.sort(reverse=True)
    for _, name in stamped:
        job = read_job(name[:-5])
        if job and job.get("status") == "pending":
            return name[:-5]
    return None


# --- the worker -------------------------------------------------------------

def worker(job_id: str) -> None:
    """Ask Hermes, then record the answer against the job."""
    job = read_job(job_id) or {}
    question = job.get("question", "")
    spoken = job.get("spoken", True)
    if spoken:
        question += " Answer in no more than two short spoken sentences."
    try:
        conf = load_conf(CONF_PATH)
        hass = (conf.get("HASS_URL") or "").rstrip("/")
        token = conf.get("HASS_TOKEN")
        if not hass or not token:
            raise RuntimeError("HASS_URL and HASS_TOKEN must be set in " + CONF_PATH)
        body = json.dumps({
            "text": question,
            "language": "en",
            "agent_id": conf.get("HA_HERMES_AGENT") or DEFAULT_AGENT,
        }).encode()
        req = urllib.request.Request(hass + "/api/conversation/process",
                                     data=body, method="POST")
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=ASK_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
        response = payload.get("response") or {}
        answer = ((response.get("speech") or {}).get("plain") or {}).get("speech")
        if answer:
            job.update(status="done", answer=answer,
                       response_type=response.get("response_type"),
                       finished=time.time())
        else:
            job.update(status="error",
                       error="hermes returned no answer",
                       response_type=response.get("response_type"),
                       finished=time.time())
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode(errors="replace")[:200]
        except Exception:  # noqa: BLE001 - the detail is optional, the report is not
            detail = ""
        job.update(status="error", error=f"home assistant HTTP {exc.code}",
                   detail=detail, finished=time.time())
    except Exception as exc:  # noqa: BLE001 - the report is the point
        job.update(status="error", error=f"{type(exc).__name__}: {exc}"[:300],
                   finished=time.time())
    write_job(job_id, job)


# --- the two commands -------------------------------------------------------

def cmd_escalate() -> None:
    params = read_params()
    question = params.get("question")
    if not isinstance(question, str) or not question.strip():
        emit({"error": "question is required", "say": "I didn't catch that."}, 1)
    spoken = params.get("spoken", True)
    if not isinstance(spoken, bool):
        emit({"error": "spoken must be a boolean"}, 1)

    prune_jobs()
    try:
        ack = load_conf(CONF_PATH).get("HERMES_ACK") or ACK
    except OSError:
        ack = ACK
    job_id = uuid.uuid4().hex[:12]
    write_job(job_id, {"status": "pending", "question": question.strip(),
                       "spoken": spoken, "created": time.time()})

    # Detached worker: own session, no inherited pipes, so the command's
    # stdout closes immediately and musegadget returns at once.
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "worker", job_id],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
        )
    except OSError as exc:
        write_job(job_id, {"status": "error",
                           "error": f"worker did not start: {type(exc).__name__}",
                           "question": question.strip(), "finished": time.time()})
        emit({"error": "could not start the worker",
              "say": "I couldn't reach Hermes just now."}, 1)

    emit({
        "status": "started",
        "job": job_id,
        "say_now": ack,
        "instruction": ("Speak say_now immediately, in your own voice, then call "
                        "hermes.collect with this job to get the answer."),
    })


def cmd_collect() -> None:
    params = read_params()
    wait = params.get("wait_seconds", COLLECT_DEFAULT_WAIT)
    if not isinstance(wait, int) or isinstance(wait, bool) or not 1 <= wait <= 280:
        emit({"error": "wait_seconds must be an integer from 1 to 280"}, 1)

    job_id = params.get("job")
    if job_id is not None and not valid_job_id(job_id):
        emit({"error": "job must be a job id from hermes.escalate"}, 1)
    if job_id is None:
        job_id = newest_pending()
        if job_id is None:
            emit({"error": "no escalation is in progress",
                  "say": "I haven't asked Hermes anything just now."})

    job = read_job(job_id)
    if job is None:
        emit({"error": "unknown job", "job": job_id,
              "say": "That check went missing."})

    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        job = read_job(job_id)
        if job and job.get("status") != "pending":
            break
        # A worker that died (killed, OOM) leaves the job pending forever; stop
        # waiting once it is older than any answer could legitimately take.
        if job and time.time() - job.get("created", 0) > ASK_TIMEOUT + 15:
            job = dict(job, status="error",
                       error="the worker stopped before answering")
            break
        time.sleep(0.25)
    if job.get("status") == "pending":
        emit({"status": "still_working", "job": job_id,
              "say": "Hermes is still working on that one.",
              "instruction": "Say that, and offer to try again in a moment."})
    if job.get("status") == "error":
        emit({"error": job.get("error", "escalation failed"), "job": job_id,
              "say": "I couldn't reach Hermes just now."})
    emit({"status": "done", "job": job_id, "answer": job.get("answer"),
          "source": "hermes",
          "instruction": "Answer the user using this, do not read it out as a quote."})


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "worker":
        worker(sys.argv[2])
    elif mode == "escalate":
        cmd_escalate()
    elif mode == "collect":
        cmd_collect()
    else:
        emit({"error": "usage: muse-hermes-job.py escalate|collect"}, 2)


if __name__ == "__main__":
    main()
