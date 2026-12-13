"""`smash models ...`: manage model connections."""

import argparse
import json
import urllib.error

from app.model_connections import (
    PRESETS,
    Connection,
    ConnectionSettingsError,
    ConnectionStore,
    configured_connections,
    detect_local,
    from_preset,
    list_models,
    local_url,
    test_connection,
)

HELP = """examples:
  smash models presets                      show built-in providers
  smash models add groq                     Groq free tier (key: GROQ_API_KEY in .env)
  smash models add ollama                   Ollama on this machine (picks a model it has)
  smash models add ollama --host 192.168.1.20 --model qwen2.5:14b --name pc
  smash models add custom --url http://host:8000/v1 --model my-model
  smash models detect [--host 192.168.1.20] find local AI servers
  smash models list                         connections, in the order they are tried
  smash models order pc groq                try pc first, then groq
  smash models test                         check every connection
"""


def add_parser(commands):
    models = commands.add_parser(
        "models",
        help="manage AI model connections",
        epilog=HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = models.add_subparsers(dest="models_command", required=True)

    sub.add_parser("list", help="show connections in the order they are tried")
    sub.add_parser("presets", help="show built-in providers")

    add = sub.add_parser("add", help="add a connection from a preset, or 'custom'")
    add.add_argument("preset", choices=sorted(PRESETS) + ["custom"])
    add.add_argument("--model", help="model id (optional for presets with a default or local servers)")
    add.add_argument("--name", help="connection name (default: the preset name)")
    add.add_argument("--host", help="local servers: machine running it (default 127.0.0.1)")
    add.add_argument("--port", type=int, help="local servers: port if not the default")
    add.add_argument("--url", help="custom: OpenAI-compatible base URL ending in /v1")
    add.add_argument("--key-env", help="environment variable holding the API key")
    add.add_argument("--first", action="store_true", help="try this connection first")
    add.add_argument("--no-json-mode", action="store_true", help="server rejects response_format")

    remove = sub.add_parser("remove", help="delete a connection")
    remove.add_argument("name")

    order = sub.add_parser("order", help="set the order connections are tried in")
    order.add_argument("names", nargs="+")

    for verb in ("enable", "disable"):
        toggle = sub.add_parser(verb, help=f"{verb} a connection")
        toggle.add_argument("name")

    test = sub.add_parser("test", help="send a tiny request to each connection")
    test.add_argument("name", nargs="?")

    detect = sub.add_parser("detect", help="find local AI servers and their models")
    detect.add_argument("--host", default="127.0.0.1")


def output(data):
    print(json.dumps(data, indent=2))


def run(args, store=None):
    store = store or ConnectionStore()
    command = args.models_command

    try:
        if command == "presets":
            output({
                name: {
                    "where": "local" if spec.get("local") else spec["url"],
                    **({"port": spec["port"]} if spec.get("local") else {}),
                    **({"key_env": spec["key_env"]} if spec.get("key_env") else {}),
                    **({"default_model": spec["model"]} if spec.get("model") else {}),
                    **({"note": spec["note"]} if spec.get("note") else {}),
                }
                for name, spec in PRESETS.items()
            })
            return 0

        if command == "list":
            saved = store.load()
            if saved:
                output({"file": str(store.path), "connections": [c.describe() for c in saved]})
            else:
                active = configured_connections(store)
                output({
                    "file": str(store.path),
                    "connections": [c.describe() for c in active],
                    "note": (
                        "using GNOME_MODEL_URL from .env" if active
                        else "none: gnomes use keyword rules. Try: smash models add groq"
                    ),
                })
            return 0

        if command == "add":
            connection = build(args)
            connections = store.add(connection, first=args.first)
            output({
                "added": connection.describe(),
                "order": [c.name for c in connections],
            })
            if connection.key_env and not connection.key_configured:
                print(f"\nNext: put {connection.key_env}=<your key> in .env")
            return 0

        if command == "remove":
            output({"order": [c.name for c in store.remove(args.name)]})
            return 0

        if command == "order":
            output({"order": [c.name for c in store.reorder(args.names)]})
            return 0

        if command in ("enable", "disable"):
            connections = store.set_enabled(args.name, command == "enable")
            output({"connections": [c.describe() for c in connections]})
            return 0

        if command == "test":
            targets = configured_connections(store)
            if args.name:
                targets = [c for c in store.load() if c.name == args.name]
                if not targets:
                    raise ConnectionSettingsError(f"No connection named '{args.name}'")
            if not targets:
                raise ConnectionSettingsError("No connections. Try: smash models add groq")
            results = [test_connection(c) for c in targets]
            output(results)
            return 0 if all(r["ok"] for r in results) else 1

        if command == "detect":
            found = detect_local(args.host)
            if not found:
                print(
                    f"No local AI server answered on {args.host}. "
                    "Checked Ollama (11434), LM Studio (1234), llama.cpp (8080).\n"
                    "For another machine, its server must listen on the network "
                    "(Ollama: OLLAMA_HOST=0.0.0.0)."
                )
                return 1
            for item in found:
                host_flag = "" if args.host == "127.0.0.1" else f" --host {args.host}"
                item["add"] = [
                    f"smash models add {item['preset']}{host_flag} --model {m}"
                    for m in item["models"][:5]
                ]
            output(found)
            return 0

    except ConnectionSettingsError as error:
        print(f"SMASH ERROR: {error}")
        return 1

    return 1


def build(args):
    if args.preset == "custom":
        if not args.url or not args.model:
            raise ConnectionSettingsError("custom needs --url and --model")
        return Connection(
            name=args.name or "custom",
            url=args.url.rstrip("/"),
            model=args.model,
            key_env=args.key_env or "",
            json_mode=not args.no_json_mode,
        )

    spec = PRESETS[args.preset]
    model = args.model

    if not model and spec.get("local"):
        model = first_local_model(args.preset, args.host, args.port)

    connection = from_preset(
        args.preset,
        model=model,
        name=args.name,
        host=args.host,
        port=args.port,
        key_env=args.key_env,
    )
    if args.no_json_mode:
        connection.json_mode = False
    return connection


def first_local_model(preset, host, port):
    url = local_url(port or PRESETS[preset]["port"], host or "127.0.0.1")
    try:
        models = list_models(url)
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise ConnectionSettingsError(
            f"No {preset} server answered at {url} ({error}). "
            "Start it, or pass --model to add it anyway."
        ) from error
    if not models:
        raise ConnectionSettingsError(
            f"{preset} at {url} has no models yet "
            "(Ollama: ollama pull qwen2.5:14b)."
        )
    return models[0]
