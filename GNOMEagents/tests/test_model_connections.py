import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import model_connections as mc
from app.smash import main
from app.tools.model_client import ModelClient, ModelError
from app.tools.registry import ToolError


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "models.json"
    monkeypatch.setenv("GNOME_MODELS_FILE", str(path))
    monkeypatch.delenv("GNOME_MODEL_URL", raising=False)
    return mc.ConnectionStore(path)


def conn(name, **extra):
    return mc.Connection(name=name, url=f"http://{name}/v1", model="m", **extra)


# --- presets and store -----------------------------------------------------

def test_hosted_preset_uses_default_model_and_key_env():
    c = mc.from_preset("groq")
    assert c.url == "https://api.groq.com/openai/v1"
    assert c.model == "qwen/qwen3.8-27b"
    assert c.key_env == "GROQ_API_KEY"


def test_local_preset_takes_host_and_port():
    c = mc.from_preset("ollama", model="qwen2.5:14b", host="192.168.1.20", name="pc")
    assert c.url == "http://192.168.1.20:11434/v1"
    assert c.key_env == ""
    assert mc.from_preset("lmstudio", model="x").json_mode is False


@pytest.mark.parametrize("kwargs", [
    {"preset": "nope", "model": "x"},
    {"preset": "openai"},  # no default model
    {"preset": "groq", "host": "10.0.0.1"},
])
def test_bad_preset_settings(kwargs):
    with pytest.raises(mc.ConnectionSettingsError):
        mc.from_preset(**kwargs)


def test_store_add_order_disable_remove(store):
    store.add(conn("a"))
    store.add(conn("b"))
    store.add(conn("c"), first=True)
    assert [c.name for c in store.load()] == ["c", "a", "b"]

    store.reorder(["b"])
    assert [c.name for c in store.load()] == ["b", "c", "a"]

    store.set_enabled("c", False)
    assert [c.name for c in mc.configured_connections(store)] == ["b", "a"]

    store.remove("b")
    assert [c.name for c in store.load()] == ["c", "a"]

    with pytest.raises(mc.ConnectionSettingsError):
        store.remove("zzz")


def test_store_never_saves_key_values(store, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret")
    store.add(mc.from_preset("groq"))
    assert "gsk_secret" not in store.path.read_text()
    assert store.load()[0].key_configured


def test_env_connection_used_when_nothing_saved(store, monkeypatch):
    assert mc.configured_connections(store) == []
    monkeypatch.setenv("GNOME_MODEL_URL", "http://box:11434/v1")
    [c] = mc.configured_connections(store)
    assert (c.name, c.url, c.key_env) == ("env", "http://box:11434/v1", "GNOME_MODEL_KEY")

    store.add(conn("saved"))
    assert [c.name for c in mc.configured_connections(store)] == ["saved"]


# --- router ----------------------------------------------------------------

class FakeClient:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def chat_json(self, system_prompt, request, max_tokens=512):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else {"ok": True}
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def router_with(*clients, clock=lambda: 0.0):
    router = mc.ModelRouter([conn(f"c{i}") for i in range(len(clients))], clock=clock)
    router.entries = [(c, client) for (c, _), client in zip(router.entries, clients)]
    return router


def test_router_fails_over_and_reports_which_model_answered():
    first = FakeClient(ModelError("slow down", status=429, retry_after=5))
    second = FakeClient({"action": "finish"})
    router = router_with(first, second)

    assert router.chat_json("s", {}) == {"action": "finish"}
    assert router.last_used == "c1:m"


def test_router_cools_down_rate_limited_connection():
    now = [0.0]
    first = FakeClient(ModelError("slow down", status=429, retry_after=5))
    router = router_with(first, FakeClient(), clock=lambda: now[0])

    router.chat_json("s", {})
    router.chat_json("s", {})
    assert first.calls == 1  # skipped while cooling down

    now[0] = 6.0
    router.chat_json("s", {})
    assert first.calls == 2


def test_bad_request_fails_over_without_cooldown():
    first = FakeClient(ModelError("bad", status=400), {"ok": 1})
    router = router_with(first, FakeClient())

    router.chat_json("s", {})
    router.chat_json("s", {})
    assert first.calls == 2


def test_router_raises_when_all_fail():
    router = router_with(
        FakeClient(ModelError("down")),
        FakeClient(ToolError("Model returned invalid decision JSON")),
    )
    with pytest.raises(ToolError, match="All model connections failed: c0: .*c1: "):
        router.chat_json("s", {})


@pytest.mark.parametrize("status,expected", [
    (429, 60), (401, 600), (402, 600), (None, 30), (503, 30), (400, 0),
])
def test_cooldowns(status, expected):
    assert mc.cooldown_for(ModelError("x", status=status)) == expected


# --- client JSON-mode fallback (real HTTP) ----------------------------------

class ModelServer(BaseHTTPRequestHandler):
    reject_json_mode = True
    models = ["qwen2.5:14b", "llama3.1:8b"]
    bodies = []

    def do_GET(self):
        self.reply(200, {"data": [{"id": m} for m in self.models]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ModelServer.bodies.append(body)
        if self.reject_json_mode and "response_format" in body:
            return self.reply(400, {"error": "response_format not supported"})
        content = json.dumps({"ok": True})
        self.reply(200, {"choices": [{"message": {"content": content}}]})

    def reply(self, status, data):
        out = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    ModelServer.bodies = []
    httpd = HTTPServer(("127.0.0.1", 0), ModelServer)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()


def test_client_retries_without_json_mode(server):
    client = ModelClient(base_url=f"http://127.0.0.1:{server}/v1", model="m", api_key="")

    assert client.chat_json("s", {}) == {"ok": True}
    assert client.json_mode is False
    assert ["response_format" in b for b in ModelServer.bodies] == [True, False]


def test_client_reports_http_status(server, monkeypatch):
    monkeypatch.setattr(ModelServer, "reject_json_mode", True)
    client = ModelClient(base_url=f"http://127.0.0.1:{server}/v1", model="m",
                         api_key="", json_mode=False)
    monkeypatch.setattr(ModelServer, "do_POST", lambda self: self.reply(429, {}))

    with pytest.raises(ModelError) as error:
        client.chat_json("s", {})
    assert error.value.status == 429


def test_detect_local_finds_server(server, monkeypatch):
    monkeypatch.setitem(mc.PRESETS, "ollama", {**mc.PRESETS["ollama"], "port": server})

    found = mc.detect_local("127.0.0.1")

    assert {"preset": "ollama", "url": f"http://127.0.0.1:{server}/v1",
            "models": ["llama3.1:8b", "qwen2.5:14b"]} in found


def test_connection_test_reports_ok(server):
    c = mc.Connection("local", f"http://127.0.0.1:{server}/v1", "m")
    assert mc.test_connection(c)["ok"] is True


# --- CLI -------------------------------------------------------------------

def test_cli_add_local_picks_served_model(store, server, monkeypatch, capsys):
    monkeypatch.setitem(mc.PRESETS, "ollama", {**mc.PRESETS["ollama"], "port": server})

    assert main(["models", "add", "ollama", "--name", "pc", "--first"]) == 0
    [c] = store.load()
    assert (c.name, c.model) == ("pc", "llama3.1:8b")


def test_cli_add_groq_reminds_about_key(store, monkeypatch, capsys):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    assert main(["models", "add", "groq"]) == 0
    assert "GROQ_API_KEY=<your key> in .env" in capsys.readouterr().out


def test_cli_custom_needs_url_and_model(store, capsys):
    assert main(["models", "add", "custom", "--model", "x"]) == 1
    assert main(["models", "add", "custom", "--url", "http://h:1/v1/",
                 "--model", "x", "--no-json-mode"]) == 0
    [c] = store.load()
    assert (c.url, c.json_mode) == ("http://h:1/v1", False)


def test_cli_local_without_server_explains(store, monkeypatch, capsys):
    monkeypatch.setitem(mc.PRESETS, "ollama", {**mc.PRESETS["ollama"], "port": 9})

    assert main(["models", "add", "ollama"]) == 1
    assert "No ollama server answered" in capsys.readouterr().out
