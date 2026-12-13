"""Keep a gnome working: poll for jobs until stopped.

After a job, the gnome looks for the next one right away. When idle or
when a service is unreachable, it waits longer between checks (up to
max_interval) and speeds up again as soon as work appears.
"""

import json
import time
from datetime import datetime, timezone

import httpx


def log_line(event, **fields):
    print(
        json.dumps({
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event,
            **fields,
        }, default=str),
        flush=True,
    )


def run_forever(
    worker,
    interval=5.0,
    max_interval=60.0,
    max_cycles=None,
    sleep=time.sleep,
    log=log_line,
):
    """Run worker.run_once() in a loop. Returns the number of jobs done."""

    if interval <= 0 or max_interval < interval:
        raise ValueError("Invalid polling intervals")

    wait = interval
    done = 0
    cycles = 0

    log("started", interval=interval, max_interval=max_interval)

    try:
        while max_cycles is None or cycles < max_cycles:
            cycles += 1

            try:
                outcome = worker.run_once()
            except (httpx.HTTPError, RuntimeError, ValueError) as error:
                log("error", error=f"{type(error).__name__}: {error}")
                outcome = None

            if outcome and outcome.get("status") == "completed":
                done += 1
                log(
                    "job_completed",
                    job_id=outcome.get("job_id"),
                    mode=(outcome.get("analysis") or {}).get("mode"),
                )
                wait = interval
                continue

            sleep(wait)
            wait = min(wait * 2, max_interval)

    except KeyboardInterrupt:
        log("stopping", reason="interrupted")

    log("stopped", jobs_completed=done)
    return done
