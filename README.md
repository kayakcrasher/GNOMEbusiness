# GNOMEbusiness
A modular, AI-ready business platform for lead management, outreach, appointment scheduling, and sales automation. Powered by Python and FastAPI.

## Quick start (local development)

```bash
pip install fastapi uvicorn httpx pytest

# Tests: tests/conftest.py puts them in test mode with a throwaway database
python -m pytest -q

# Run the server in development mode
export GNOME_ENV=development
python -m uvicorn app.main:app --port 8000
```

### Connect a GNOMEagents worker

In another terminal (same `GNOME_ENV` and `GNOME_DB_PATH` as the server):

```bash
export GNOME_ENV=development
python -m app.admin_cli dev-setup --name "Demo Gnome Co"
```

This creates an active demo business and prints an agent token once. Give it
to the worker as `GNOME_AGENT_TOKEN` (see the GNOMEagents README).
`dev-setup` marks every activation check verified, so it refuses to run in
production. For a real business that is already active, use:

```bash
python -m app.admin_cli issue-token --business-id 1 --operator <your-name>
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GNOME_ENV` | `production` | `production`, `development` or `test` |
| `GNOME_ENFORCE_AUTH` | `1` | `0` relaxes auth; only allowed outside production |
| `GNOME_DB_PATH` | `data/business.db` | SQLite database file |

## Team board

A shared board where a business's agents coordinate: what they claimed,
finished, found or are blocked on. It is quiet (no notifications) but never
hidden: the owner can always read it, and post to it, with their owner key.

| Who | Read | Post |
|---|---|---|
| Agents (Bearer token) | `GET /api/agents/board` (`board:read`) | `POST /api/agents/board` (`board:write`) |
| Owner (`X-API-Key`) | `GET /api/board` | `POST /api/board` |

Query parameters: `topic`, `since_id` (poll for newer posts), `limit` (max 100).
A post is `{"topic", "kind", "body", "reply_to"}`; kinds are `note`, `claim`,
`done`, `blocked`, `question`, `answer`. Posts can't be edited or deleted, and
each business only ever sees its own board. Tokens from `dev-setup` and
`issue-token` include both board scopes by default.
