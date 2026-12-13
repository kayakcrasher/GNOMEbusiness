"""SMASH CLI — GNOMEagents command center."""

import argparse
import json
import os
import signal
import subprocess
import sys

import httpx

from app.agent_memory import AgentMemory
from app.daemon import run_forever
from app.gnomedata import GNOMEdataClient
from app import models_cli
from app.lead_agent import LeadAgent
from app.model_connections import (
    ConnectionSettingsError,
    ModelRouter,
    configured_connections,
)
from app.workstation_worker import WorkstationWorker


BANNER = """
╔══════════════════════════════════╗
║       GNOMEAGENTS // SMASH        ║
║       Agent Command Center       ║
╚══════════════════════════════════╝
"""


def lead_agent():
    """Saved connections (smash models), else GNOME_MODEL_URL, else rules."""
    connections = configured_connections()
    client = ModelRouter(connections) if connections else None

    return LeadAgent(
        client=client,
        knowledge=GNOMEdataClient(),
        memory=AgentMemory(),
    )


def worker():
    return WorkstationWorker(
        base_url=os.getenv(
            "GNOMEBUSINESS_URL",
            "http://127.0.0.1:8000",
        ),
        token=os.environ.get("GNOME_AGENT_TOKEN"),
    )


def stop_on_sigterm():
    def handler(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handler)


def models_summary():
    try:
        connections = configured_connections()
    except ConnectionSettingsError as error:
        return f"error: {error}"

    if not connections:
        return "none (keyword rules only): smash models add groq"

    return [c.describe() for c in connections]


def output(data):
    print(json.dumps(data, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="smash",
        description="GNOMEagents command center",
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    for name in (
        "status",
        "agents",
        "jobs",
        "run",
        "heartbeat",
        "doctor",
        "test",
    ):
        commands.add_parser(name)

    work = commands.add_parser(
        "work",
        help="keep running: claim and handle jobs until stopped",
    )
    work.add_argument("--interval", type=float, default=5.0)
    work.add_argument("--max-interval", type=float, default=60.0)

    models_cli.add_parser(commands)

    args = parser.parse_args(argv)

    print(BANNER)

    if args.command == "models":
        return models_cli.run(args)

    if args.command == "doctor":
        url = os.getenv(
            "GNOMEBUSINESS_URL",
            "http://127.0.0.1:8000",
        )
        token = os.getenv("GNOME_AGENT_TOKEN")

        output({
            "server": url,
            "token_configured": bool(token),
            "gnomedata": GNOMEdataClient().base_url,
            "models": models_summary(),
            "python": sys.version.split()[0],
        })
        return 0 if token else 1

    if args.command == "test":
        return subprocess.call([
            sys.executable,
            "-m",
            "pytest",
            "-q",
        ])

    try:
        agent = worker()

        if args.command in {"run", "work"}:
            agent.lead_agent = lead_agent()

        if args.command == "work":
            stop_on_sigterm()
            run_forever(
                agent,
                interval=args.interval,
                max_interval=args.max_interval,
            )
            return 0

        if args.command == "status":
            output(agent.request(
                "GET", "/api/health"
            ))

        elif args.command == "agents":
            output(agent.request(
                "GET", "/api/agents/me"
            ))

        elif args.command == "jobs":
            output(agent.request(
                "GET", "/api/workstation/jobs"
            ))

        elif args.command == "heartbeat":
            output(agent.request(
                "POST", "/api/agents/heartbeat"
            ))

        elif args.command == "run":
            output(agent.run_once())

        return 0

    except (
        httpx.HTTPError,
        ValueError,
    ) as error:
        print(
            f"SMASH ERROR: {error}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
