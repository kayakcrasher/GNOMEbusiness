"""OpenAI-compatible inference adapter for GNOMEagents."""

import json
import os
import urllib.error
import urllib.request

from app.tools.registry import ToolError

USER_AGENT = "GNOMEagents/0.2"


class ModelError(ToolError):
    """A model call failed. status is the HTTP status, or None for
    network errors; retry_after is the server's wait hint in seconds."""

    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _retry_after(headers):
    try:
        return float(headers.get("Retry-After"))
    except (TypeError, ValueError):
        return None


SYSTEM_PROMPT = """
You are GNOME Codekeeper, an autonomous Python
repository investigation agent.

Your job is to investigate coding objectives using
the available workspace tools.

Return exactly one JSON object per decision.

Tool decision:
{
  "action": "tool",
  "name": "files.list",
  "arguments": {"path": "."}
}

Finish decision:
{
  "action": "finish",
  "result": {
    "summary": "What you discovered",
    "findings": ["Evidence-based finding"],
    "recommendation": "Next action"
  }
}

Rules:
- Only request tools listed in available_tools.
- Use observations as evidence.
- Never invent file contents or test results.
- Inspect relevant files before drawing conclusions.
- Do not repeat failed tool calls without a reason.
- Never claim code was modified or verified unless
  observations prove it.
- Use files.list ONLY for directories.
- Use files.read ONLY for files.
- Paths ending in .py or .md are normally files, not directories.
- Never repeat a tool call already attempted, whether it succeeded or failed.
- When the requested file has been read, finish with a concise evidence-based answer.
- If the evidence is insufficient, say what is unknown instead of repeating tools.
- Finish when investigation is sufficient.
- Return JSON only, without markdown fences.
"""


class ModelClient:
    def __init__(
        self,
        base_url=None,
        model=None,
        api_key=None,
        timeout=180,
        json_mode=True,
    ):
        self.base_url = (
            base_url
            or os.environ.get(
                "GNOME_MODEL_URL",
                "http://127.0.0.1:11434/v1",
            )
        ).rstrip("/")

        self.model = (
            model
            or os.environ.get(
                "GNOME_MODEL_NAME",
                "qwen2.5-coder:7b",
            )
        )

        self.api_key = (
            api_key
            if api_key is not None
            else os.environ.get(
                "GNOME_MODEL_KEY", ""
            )
        )

        self.timeout = timeout
        # Ask for response_format=json_object. Turned off automatically
        # for servers that reject it.
        self.json_mode = json_mode

    def decide(self, request):
        coding = request.get("task") == "generate_code_patch"

        return self.chat_json(
            (
                "You are a Python coding assistant. "
                "Return JSON only: "
                "{\"action\":\"finish\","
                "\"result\":{\"new_content\":"
                "\"COMPLETE updated Python source\"}}. "
                "Preserve unrelated functionality. "
                "Do not claim tests were run."
                if coding else SYSTEM_PROMPT
            ),
            request,
            max_tokens=1536 if coding else 256,
        )

    def _post(self, payload, headers):
        if self.json_mode:
            payload = {
                **payload,
                "response_format": {"type": "json_object"},
            }

        http_request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(
                http_request,
                timeout=self.timeout,
            ) as response:
                return json.load(response)

        except urllib.error.HTTPError as error:
            raise ModelError(
                f"Model server returned HTTP {error.code}",
                status=error.code,
                retry_after=_retry_after(error.headers or {}),
            ) from error

        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
        ) as error:
            raise ModelError(
                "Model connection or response failed"
            ) from error

    def chat_json(self, system_prompt, request, max_tokens=512):
        """Send one system prompt and a JSON request; return a JSON object."""

        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": json.dumps(request),
                },
            ],
        }

        headers = {
            "Content-Type": "application/json",
            # Some hosted APIs (e.g. Groq behind Cloudflare) reject
            # Python's default urllib User-Agent with HTTP 403.
            "User-Agent": USER_AGENT,
        }

        if self.api_key:
            headers["Authorization"] = (
                f"Bearer {self.api_key}"
            )

        try:
            result = self._post(payload, headers)
        except ModelError as error:
            if error.status != 400 or not self.json_mode:
                raise
            # Some servers reject response_format; ask once without it.
            self.json_mode = False
            result = self._post(payload, headers)

        try:
            content = result["choices"][0][
                "message"
            ]["content"]

            if not isinstance(content, str):
                raise ValueError("Invalid content")

            content = content.strip()

            if content.startswith("```"):
                lines = content.splitlines()
                if len(lines) >= 3 and lines[-1].strip() == "```":
                    content = "\n".join(lines[1:-1])

            decision = json.loads(content)

            if not isinstance(decision, dict):
                raise ValueError("Decision must be object")

            return decision

        except (
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            raise ToolError(
                "Model returned invalid decision JSON"
            ) from error
