# GNOMEagents

Small helpers. Big business. GNOMEagents are the workers of the GNOME stack:

| Repo | Role | Default port |
|---|---|---|
| [GNOMEbusiness](https://github.com/kayakcrasher/GNOMEbusiness) | CRM, job queue, approvals: hands out work | 8000 |
| [GNOMEdata](https://github.com/kayakcrasher/GNOMEdata) | Business documents and question answering | 8001 |
| **GNOMEagents** (this repo) | Workers that claim jobs and do them; Leadkeeper API | 8002 |

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
python -m pytest -q
```

To run Leadkeeper on its own, start `python -m uvicorn app.main:app --port 8002`.
The `/leadkeeper/process` endpoint stores and classifies leads and drafts
replies. It uses GNOMEdata when reachable and falls back to rule-based drafts
when the knowledge service is offline. You can also run the API from the
[combined GNOMEbusiness checkout](https://github.com/kayakcrasher/GNOMEbusiness).

## Run the whole stack

Put the three repos side by side, then use one terminal per service.

**1. GNOMEbusiness**, which hands out jobs:

```bash
cd GNOMEbusiness
export GNOME_ENV=development
python -m uvicorn app.main:app --port 8000
```

**2. Get an agent token.** In another terminal, with the same `GNOME_ENV`:

```bash
cd GNOMEbusiness
export GNOME_ENV=development
python -m app.admin_cli dev-setup --name "Demo Gnome Co"
```

Put the printed `token` into `GNOME_AGENT_TOKEN` in this repo's `.env`.

**3. Run a gnome:**

```bash
bin/smash work        # keep running: claim and handle jobs until stopped (Ctrl+C)
bin/smash doctor      # checks settings, including the model
bin/smash status      # is GNOMEbusiness up?
bin/smash agents      # who am I?
bin/smash heartbeat   # report in
bin/smash run         # handle one queued job, then exit
bin/smash jobs        # list jobs and results
```

To give the gnome something to do, queue a job with the same token:

```bash
curl -X POST localhost:8000/api/workstation/jobs \
  -H "Authorization: Bearer $GNOME_AGENT_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"kind":"lead:analyze","instructions":{"message":"Can I get a quote for weekly lawn care?"}}'
```

The worker handles `lead:analyze` and `lead:process` jobs. `lead:process`
results go to human review.

## Autonomous gnomes

With a model connected (see [Model connections](#model-connections)),
Leadkeeper is a real agent. For each lead it decides its own steps:

1. searches the business's documents in GNOMEdata (`knowledge.search`),
   optionally checks its memory of earlier leads (`memory.recall`) and the
   keyword classifier (`lead.classify`)
2. finishes with an intent, priority, summary and a draft reply that may
   only use facts it found

**Safety stays on the server.** The model only has read-only tools. Its
final answer is checked in code (allowed values, length, and any cited
source must be one it actually retrieved), then filed in GNOMEbusiness as
a `lead:review` approval proposal. Nothing reaches a customer until a
person approves it, and the agent's token only allows its granted scopes.
The lead text is passed to the model as untrusted data.

**Without a model, or when it fails,** the gnome falls back to the keyword
rules (still using GNOMEdata for the draft), so it keeps working. Each
result says `"mode": "model"` or `"mode": "rules"` (with a
`fallback_reason`).

`bin/smash work` logs one JSON line per event. It polls every
`--interval` seconds (default 5), backs off to `--max-interval` (default
60) when idle or when a service is down, and stops cleanly on Ctrl+C or
SIGTERM. Run several gnomes by giving each its own token.

**4. Optional: knowledge-backed answers.** Start GNOMEdata, add documents
(see its README), then run this repo's Leadkeeper API:

```bash
cd GNOMEdata && python -m uvicorn app.main:app --port 8001
cd GNOMEagents && python -m uvicorn app.main:app --port 8002
curl -X POST 'localhost:8002/leadkeeper/process?collection_id=default' \
  -H 'content-type: application/json' \
  -d '{"name":"Sam","contact":"sam@example.com","message":"Do you install metal roofs?"}'
```

## Configuration

See `.env.example`. The main settings:

| Variable | Used for |
|---|---|
| `GNOMEBUSINESS_URL`, `GNOME_AGENT_TOKEN` | SMASH worker ↔ GNOMEbusiness |
| `GNOMEDATA_URL` | Leadkeeper ↔ GNOMEdata |
| `GROQ_API_KEY`, `OPENROUTER_API_KEY`, ... | Keys for model connections (see below) |
| `GNOME_MODEL_URL`, `GNOME_MODEL_NAME`, `GNOME_MODEL_KEY` | Single-model setup, used when no connections are saved; also the coding agents |

`bin/smash` works from any directory, on Termux or a regular shell, and loads `.env` itself.
To call it as plain `smash`, add `bin/` to your `PATH`.

## Model connections

Gnomes can use several AI models, tried in order. If one is rate-limited,
out of credit, offline or rejects a request, the next is used; if all
fail, the gnome falls back to keyword rules. A connection that failed for
a lasting reason is skipped for a while (rate limit: as the server asks or
60 s; bad key or no credit: 10 min; offline: 30 s).

```bash
bin/smash models presets          # built-in providers
bin/smash models add groq         # free tier; put GROQ_API_KEY=gsk_... in .env
bin/smash models test             # check every connection
bin/smash models list             # what is tried, in order
```

Connections are saved in `.gnome/models.json` (git-ignored). Keys are never
stored there, only the name of the `.env` variable that holds each one.

### Local AI (free, runs on your own computer)

Install [Ollama](https://ollama.com), LM Studio or llama.cpp's
`llama-server`, download a model (e.g. `ollama pull qwen2.5:14b`), then:

```bash
bin/smash models detect           # finds Ollama (11434), LM Studio (1234), llama.cpp (8080)
bin/smash models add ollama       # uses a model the server already has
```

To use a PC from your phone, start the server so the network can reach it
(Ollama: `OLLAMA_HOST=0.0.0.0 ollama serve`), find the PC's local IP, then:

```bash
bin/smash models detect --host 192.168.1.20
bin/smash models add ollama --host 192.168.1.20 --model qwen2.5:14b --name pc
```

### Order and fallbacks

```bash
bin/smash models order pc groq    # free local PC first, Groq when the PC is off
bin/smash models disable groq     # keep it saved but skip it
bin/smash models remove groq
```

Any other OpenAI-compatible server works too:

```bash
bin/smash models add custom --url http://host:8000/v1 --model my-model [--key-env MY_KEY]
```

Add `--no-json-mode` if a server rejects `response_format` (gnomes also
detect this and retry without it). Each job result records which
connection answered, e.g. `"model": "groq:qwen/qwen3.8-27b"`.

Tested with Groq's free tier: `qwen/qwen3.8-27b` (the preset default) works
well. Groq's `openai/gpt-oss-*` models do not: they insist on native tool
calling, which gnomes do not use yet.

