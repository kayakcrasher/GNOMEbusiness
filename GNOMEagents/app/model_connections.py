"""Model connections: presets, a saved list, failover and local discovery.

Connections live in .gnome/models.json (git-ignored) and are tried in
order. API keys are never stored there: each connection names the
environment variable that holds its key (put it in .env).

If a connection is rate-limited, out of credit, unreachable or rejects
the request, the router moves to the next one. A connection that failed
for a lasting reason (rate limit, bad key, no credit, offline) is skipped
for a cooldown period instead of being retried on every call.
"""

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.tools.model_client import USER_AGENT, ModelClient, ModelError
from app.tools.registry import ToolError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = ROOT / ".gnome" / "models.json"

# Hosted presets have a fixed URL and a key; local presets take a host.
PRESETS = {
    "groq": {
        "url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model": "qwen/qwen3.8-27b",
        "note": "free tier: console.groq.com",
    },
    "openrouter": {
        "url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "note": "free models end in ':free'",
    },
    "huggingface": {
        "url": "https://router.huggingface.co/v1",
        "key_env": "HF_TOKEN",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
        "note": "needs inference credits",
    },
    "openai": {
        "url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
    },
    "ollama": {
        "local": True,
        "port": 11434,
        "note": "ollama.com; for other devices start it with OLLAMA_HOST=0.0.0.0",
    },
    "lmstudio": {
        "local": True,
        "port": 1234,
        "json_mode": False,
        "note": "LM Studio: Developer tab > Start Server",
    },
    "llamacpp": {
        "local": True,
        "port": 8080,
        "note": "llama.cpp: llama-server -m model.gguf",
    },
}

# Seconds to skip a connection after a lasting failure.
COOLDOWNS = {
    429: 60,     # rate limited (Retry-After is used when given)
    401: 600,    # bad key
    403: 600,    # forbidden
    402: 600,    # out of credit
    None: 30,    # unreachable
}


def cooldown_for(error):
    """Seconds to skip a connection after this error (0 = retry next call)."""
    if error.status in COOLDOWNS:
        return error.retry_after or COOLDOWNS[error.status]
    if error.status and error.status >= 500:
        return 30
    return 0


class ConnectionSettingsError(ValueError):
    """Invalid connection settings."""


@dataclass
class Connection:
    name: str
    url: str
    model: str
    key_env: str = ""
    json_mode: bool = True
    enabled: bool = True

    @property
    def key_configured(self):
        return bool(self.key_env and os.environ.get(self.key_env))

    def client(self, timeout=60):
        return ModelClient(
            base_url=self.url,
            model=self.model,
            api_key=os.environ.get(self.key_env, "") if self.key_env else "",
            timeout=timeout,
            json_mode=self.json_mode,
        )

    def describe(self):
        return {
            "name": self.name,
            "url": self.url,
            "model": self.model,
            "key": (
                "not needed" if not self.key_env
                else f"{self.key_env} ({'set' if self.key_configured else 'MISSING'})"
            ),
            "enabled": self.enabled,
        }


def local_url(port, host="127.0.0.1"):
    return f"http://{host}:{port}/v1"


def from_preset(preset, model=None, name=None, host=None, port=None, key_env=None):
    if preset not in PRESETS:
        raise ConnectionSettingsError(
            f"Unknown preset '{preset}'. Choose from: {', '.join(PRESETS)}"
        )

    spec = PRESETS[preset]

    if spec.get("local"):
        url = local_url(port or spec["port"], host or "127.0.0.1")
    else:
        if host or port:
            raise ConnectionSettingsError(f"{preset} is hosted; --host/--port do not apply")
        url = spec["url"]

    model = model or spec.get("model")

    if not model:
        raise ConnectionSettingsError(f"{preset} needs --model")

    return Connection(
        name=name or preset,
        url=url,
        model=model,
        key_env=key_env if key_env is not None else spec.get("key_env", ""),
        json_mode=spec.get("json_mode", True),
    )


class ConnectionStore:
    """The ordered list of connections in .gnome/models.json."""

    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("GNOME_MODELS_FILE") or DEFAULT_FILE)

    def load(self):
        if not self.path.exists():
            return []

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [Connection(**item) for item in data["connections"]]
        except (ValueError, KeyError, TypeError) as error:
            raise ConnectionSettingsError(f"Cannot read {self.path}: {error}") from error

    def save(self, connections):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"connections": [asdict(c) for c in connections]},
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def add(self, connection, first=False):
        connections = [c for c in self.load() if c.name != connection.name]
        if first:
            connections.insert(0, connection)
        else:
            connections.append(connection)
        self.save(connections)
        return connections

    def remove(self, name):
        connections = self.load()
        kept = [c for c in connections if c.name != name]
        if len(kept) == len(connections):
            raise ConnectionSettingsError(f"No connection named '{name}'")
        self.save(kept)
        return kept

    def reorder(self, names):
        by_name = {c.name: c for c in self.load()}
        unknown = [n for n in names if n not in by_name]
        if unknown:
            raise ConnectionSettingsError(f"Unknown connection(s): {', '.join(unknown)}")
        ordered = [by_name[n] for n in names]
        ordered += [c for c in by_name.values() if c.name not in names]
        self.save(ordered)
        return ordered

    def set_enabled(self, name, enabled):
        connections = self.load()
        for c in connections:
            if c.name == name:
                c.enabled = enabled
                self.save(connections)
                return connections
        raise ConnectionSettingsError(f"No connection named '{name}'")


def env_connection():
    """The single-connection setup from GNOME_MODEL_URL, if set."""
    url = os.environ.get("GNOME_MODEL_URL", "").strip()
    if not url:
        return None
    return Connection(
        name="env",
        url=url,
        model=os.environ.get("GNOME_MODEL_NAME", "qwen2.5-coder:7b"),
        key_env="GNOME_MODEL_KEY",
    )


def configured_connections(store=None):
    """Saved connections, or the .env connection when none are saved."""
    saved = [c for c in (store or ConnectionStore()).load() if c.enabled]
    if saved:
        return saved
    env = env_connection()
    return [env] if env else []


class ModelRouter:
    """Try connections in order; skip ones cooling down after failures."""

    def __init__(self, connections, timeout=60, clock=time.monotonic):
        if not connections:
            raise ConnectionSettingsError("No model connections configured")
        self.entries = [(c, c.client(timeout)) for c in connections]
        self.cooldown_until = {}
        self.clock = clock
        self.last_used = None

    def chat_json(self, system_prompt, request, max_tokens=512):
        failures = []
        now = self.clock()

        for connection, client in self.entries:
            if self.cooldown_until.get(connection.name, 0) > now:
                failures.append(f"{connection.name}: cooling down")
                continue

            try:
                result = client.chat_json(system_prompt, request, max_tokens)
            except ModelError as error:
                failures.append(f"{connection.name}: {error}")
                wait = cooldown_for(error)
                if wait:
                    self.cooldown_until[connection.name] = now + wait
                continue
            except ToolError as error:
                # The model answered but not with usable JSON.
                failures.append(f"{connection.name}: {error}")
                continue

            self.last_used = f"{connection.name}:{connection.model}"
            return result

        raise ToolError("All model connections failed: " + "; ".join(failures))


def list_models(url, key=None, timeout=3):
    """Return model ids served at an OpenAI-compatible base URL."""
    headers = {"User-Agent": USER_AGENT}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url.rstrip("/") + "/models", headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    return sorted(
        item["id"] for item in data.get("data", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    )


def detect_local(host="127.0.0.1", timeout=1.5):
    """Find local AI servers (Ollama, LM Studio, llama.cpp) on a host."""
    found = []
    for preset, spec in PRESETS.items():
        if not spec.get("local"):
            continue
        url = local_url(spec["port"], host)
        try:
            models = list_models(url, timeout=timeout)
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            continue
        found.append({"preset": preset, "url": url, "models": models})
    return found


def test_connection(connection, timeout=60):
    """Send a tiny request; report whether the model answered in JSON."""
    started = time.monotonic()
    try:
        reply = connection.client(timeout).chat_json(
            "Reply with a JSON object only.",
            {"task": 'Return exactly {"ok": true}'},
            max_tokens=200,
        )
        ok = reply.get("ok") is True
        detail = "ok" if ok else f"unexpected reply: {json.dumps(reply)[:120]}"
    except ModelError as error:
        ok, detail = False, str(error)
    except ToolError as error:
        ok, detail = False, str(error)
    return {
        "name": connection.name,
        "ok": ok,
        "detail": detail,
        "seconds": round(time.monotonic() - started, 1),
    }
