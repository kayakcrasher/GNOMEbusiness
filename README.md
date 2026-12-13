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
