# GNOMEbusiness
A modular, AI-ready business platform for lead management, outreach, appointment scheduling, and sales automation. Powered by Python and FastAPI.

## Run the local stack

Install the shared dependencies in a Python virtual environment, then start
all three services from the root of this checkout.

```bash
python -m pip install -r requirements.txt
python stack.py test
python stack.py run
```

| Service | Directory | Local address |
|---|---|---|
| GNOMEbusiness dashboard and API | Root | http://127.0.0.1:8000 |
| GNOMEdata document API | `GNOMEdata/` | http://127.0.0.1:8001 |
| GNOMEagents Leadkeeper API | `GNOMEagents/` | http://127.0.0.1:8002 |

Use Ctrl+C to stop the stack. Each service runs from its own directory so its
Python imports and local database paths resolve within that service.
If a port is already in use, `python stack.py run --base-port 18000` starts
the services on ports 18000, 18001 and 18002.

### Run GNOMEagents independently or as a stack worker

GNOMEagents has its own dependencies, test suite, API and command-line entry
point. Follow its [standalone setup](GNOMEagents/README.md#setup) from the
imported directory or the [standalone repository](https://github.com/kayakcrasher/GNOMEagents).

For integrated queue work, issue a development agent token from the root
using the `dev-setup` command below. Set `GNOME_AGENT_TOKEN` in the environment
of the launcher, then start with `python stack.py run --worker`. In PowerShell,
use `$env:GNOME_ENV = 'development'` before issuing the token and assign the
token to `$env:GNOME_AGENT_TOKEN` before launching. This worker claims CRM jobs
and can use GNOMEdata for lead processing.

## Run GNOMEbusiness by itself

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
