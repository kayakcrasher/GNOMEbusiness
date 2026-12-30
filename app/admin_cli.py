"""Operator command line for GNOMEbusiness.

    python -m app.admin_cli dev-setup --name "Demo Co" --email you@example.com
    python -m app.admin_cli issue-token --business-id 1 --operator you

dev-setup is a local-development shortcut: it creates a pilot workspace,
marks every activation check verified, activates it and issues an agent
token. It refuses to run unless GNOME_ENV is development or test.

issue-token goes through the normal credential lifecycle, so the
business's workspace must already be active.
"""

import argparse
import json
import os
import sys

from app.agent_gateway import SCOPES
from app.credential_lifecycle import issue_agent_token
from app.database import initialize
from app.pilot_activation import (
    CHECKS,
    activate_workspace,
    verify_check,
)
from app.pilot_onboarding import PLANS, PilotApplication
from app.workspace_provisioning import provision_workspace

DEFAULT_SCOPES = (
    "jobs:work", "proposals:create", "leads:read", "board:read", "board:write",
)
DEV_ENVIRONMENTS = {"development", "test"}
DEV_OPERATOR = "dev-setup"


def environment():
    return os.getenv("GNOME_ENV", "production").strip().lower()


def dev_setup(name, email, plan, agent_name, scopes):
    if environment() not in DEV_ENVIRONMENTS:
        raise ValueError(
            "dev-setup only runs with GNOME_ENV=development or test"
        )

    initialize()

    workspace = provision_workspace(
        PilotApplication(
            business_name=name,
            contact_email=email,
            plan=plan,
        )
    )

    for check in CHECKS:
        verify_check(workspace.business_id, check, DEV_OPERATOR)

    activate_workspace(workspace.business_id)

    credential = issue_agent_token(
        workspace.business_id,
        agent_name,
        scopes,
        DEV_OPERATOR,
    )

    return {
        "business_id": workspace.business_id,
        "business_name": workspace.business_name,
        **credential,
    }


def issue_token(business_id, agent_name, scopes, operator):
    initialize()

    credential = issue_agent_token(
        business_id, agent_name, scopes, operator
    )

    return {"business_id": business_id, **credential}


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m app.admin_cli",
        description="GNOMEbusiness operator tools",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def agent_options(command):
        command.add_argument("--agent-name", default="gnome-worker")
        command.add_argument(
            "--scope",
            action="append",
            choices=sorted(SCOPES),
            help="repeatable; default: " + ", ".join(DEFAULT_SCOPES),
        )

    setup = commands.add_parser(
        "dev-setup",
        help="create an active demo business and an agent token",
    )
    setup.add_argument("--name", default="Demo Gnome Co")
    setup.add_argument("--email", default="owner@example.com")
    setup.add_argument("--plan", default="basic", choices=sorted(PLANS))
    agent_options(setup)

    token = commands.add_parser(
        "issue-token",
        help="issue an agent token for an active business",
    )
    token.add_argument("--business-id", type=int, required=True)
    token.add_argument("--operator", required=True)
    agent_options(token)

    args = parser.parse_args(argv)
    scopes = args.scope or list(DEFAULT_SCOPES)

    try:
        if args.command == "dev-setup":
            result = dev_setup(
                args.name, args.email, args.plan,
                args.agent_name, scopes,
            )
        else:
            result = issue_token(
                args.business_id, args.agent_name,
                scopes, args.operator,
            )
    except (ValueError, PermissionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        "\nThe token is shown once. Give it to the worker as "
        "GNOME_AGENT_TOKEN.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
