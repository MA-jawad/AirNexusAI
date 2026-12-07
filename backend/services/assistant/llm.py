"""Language models for "Ask AP Air" (docs/assistant.md), behind one interface:

    reply = llm.chat(system, messages, tools)   # -> Reply(content, tool_calls, tokens, seconds)

Messages use one internal shape: {"role": "user"|"assistant"|"tool", "content": str,
"tool_calls": [{"id", "name", "arguments"}] (assistant), "tool_call_id", "name" (tool)}.

- OllamaLLM: our own Ollama (scripts/llm.sh, 127.0.0.1:11435; never the system one on
  11434). The GPU is shared: before a model is loaded we check the free GPU memory and say
  "busy" when it is short; Ollama unloads the model after KEEP_ALIVE without questions.
  Models with native tool calling get the tools as such; others (e.g. Gemma 3) get them
  described in the system prompt and answer with a JSON object (the "JSON protocol").
- AnthropicLLM: the Claude API (key ANTHROPIC_API_KEY in .env, read by the app; never
  printed). Off unless AIRQ_ASSISTANT_PROVIDER=anthropic.
- ScriptedLLM: fixed replies, for the tests.
"""

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field

import httpx

KEEP_ALIVE = "10m"
NUM_CTX = 8192
HEADROOM_MB = 1800  # KV cache and buffers on top of the model file (num_ctx 8192)
MAX_TOKENS = (
    1024  # one reply at most (a model can get stuck repeating itself, seen in Telugu)
)
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"


class AssistantBusy(RuntimeError):
    """The GPU has no room for the model now (another job uses it)."""


class AssistantUnavailable(RuntimeError):
    """No model server or no key."""


@dataclass
class Reply:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


def gpu_free_mb() -> int | None:
    """Free memory of GPU 0 in MiB (None: no nvidia-smi)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True)  # fmt: skip
        return int(out.stdout.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


JSON_PROTOCOL = """
You can call tools. To call one or more tools, reply with ONLY a JSON object, nothing else:
{"tool_calls": [{"name": "<tool name>", "arguments": {...}}]}
When you have the tool results you need, reply with ONLY: {"answer": "<your answer to the user>"}
Tools:
"""


def parse_json_reply(text: str) -> Reply:
    """A JSON-protocol reply: tool calls or the answer (plain text if no JSON is found)."""
    t = strip_thinking(text)
    m = re.search(r"\{.*\}", t, flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(
                m.group(0), strict=False
            )  # models put raw line breaks in strings
            if isinstance(obj, dict) and obj.get("tool_calls"):
                calls = [{"id": f"call_{i}", "name": c.get("name", ""), "arguments": c.get("arguments") or {}}
                         for i, c in enumerate(obj["tool_calls"]) if isinstance(c, dict)]  # fmt: skip
                return Reply(tool_calls=calls)
            if isinstance(obj, dict) and isinstance(obj.get("answer"), str):
                return Reply(content=obj["answer"])
        except json.JSONDecodeError:
            pass
    return Reply(content=t)


class OllamaLLM:
    def __init__(
        self, url: str, model: str, timeout: float = 240, temperature: float = 0.2
    ):
        if ":11434" in url:
            raise ValueError(
                "11434 is the system Ollama of another project: use ours (11435)"
            )
        self.url, self.model, self.timeout, self.temperature = (
            url.rstrip("/"),
            model,
            timeout,
            temperature,
        )
        self._show: dict | None = None
        self.name = f"ollama:{model}"

    def _post(self, path: str, body: dict) -> dict:
        try:
            r = httpx.post(f"{self.url}{path}", json=body, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise AssistantUnavailable(
                f"model server not reachable ({exc.__class__.__name__})"
            ) from exc
        if r.status_code >= 400:
            raise AssistantUnavailable(
                f"model server error {r.status_code}: {r.text[:200]}"
            )
        return r.json()

    def show(self) -> dict:
        if self._show is None:
            self._show = self._post("/api/show", {"model": self.model})
        return self._show

    @property
    def native_tools(self) -> bool:
        return "tools" in self.show().get("capabilities", [])

    def loaded(self) -> bool:
        """True when the model is in memory now (an answer starts without loading)."""
        try:
            ps = httpx.get(f"{self.url}/api/ps", timeout=10).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return False
        return any(
            m.get("name") == self.model or m.get("model") == self.model for m in ps
        )

    def ensure_room(self) -> None:
        """Raise AssistantBusy when the model is not loaded and the GPU lacks the room."""
        try:
            loaded = (
                httpx.get(f"{self.url}/api/ps", timeout=10).json().get("models", [])
            )
            tags = (
                httpx.get(f"{self.url}/api/tags", timeout=10).json().get("models", [])
            )
        except (httpx.HTTPError, ValueError) as exc:
            raise AssistantUnavailable("model server not reachable") from exc
        if any(
            m.get("name") == self.model or m.get("model") == self.model for m in loaded
        ):
            return
        size = next(
            (
                m["size"]
                for m in tags
                if m.get("name") == self.model or m.get("model") == self.model
            ),
            None,
        )
        if size is None:
            raise AssistantUnavailable(
                f"model {self.model} is not installed (scripts/llm.sh pull {self.model})"
            )
        free = gpu_free_mb()
        # Our own loaded models (e.g. the 8B while the 14B is asked for) count as free:
        # Ollama unloads them to make room. Other projects' memory does not.
        ours = sum(m.get("size_vram", 0) for m in loaded) / 2**20
        if free is not None and free + ours < size / 2**20 + HEADROOM_MB:
            raise AssistantBusy(
                f"GPU has {free} MiB free; the model needs about {size // 2**20 + HEADROOM_MB}"
            )

    def _messages(self, system: str, messages: list[dict], native: bool) -> list[dict]:
        out = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                if native:
                    out.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": [
                        {"function": {"name": c["name"], "arguments": c["arguments"]}} for c in m["tool_calls"]]})  # fmt: skip
                else:
                    out.append({"role": "assistant", "content": json.dumps(
                        {"tool_calls": [{"name": c["name"], "arguments": c["arguments"]} for c in m["tool_calls"]]},
                        ensure_ascii=False)})  # fmt: skip
            elif m["role"] == "tool":
                if native:
                    out.append(
                        {
                            "role": "tool",
                            "content": m["content"],
                            "tool_name": m.get("name", ""),
                        }
                    )
                else:
                    out.append(
                        {
                            "role": "user",
                            "content": f"Tool result ({m.get('name', '')}): {m['content']}",
                        }
                    )
            else:
                out.append({"role": m["role"], "content": m["content"]})
        if not native:
            # Some chat templates (e.g. Sarvam-M) need user and assistant turns to alternate:
            # two tool results in a row become one user message.
            merged: list[dict] = []
            for m in out:
                if (
                    merged
                    and m["role"] == merged[-1]["role"]
                    and m["role"] in ("user", "assistant")
                ):
                    merged[-1] = {
                        **merged[-1],
                        "content": merged[-1]["content"] + "\n\n" + m["content"],
                    }
                else:
                    merged.append(m)
            out = merged
        return out

    def chat(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        self.ensure_room()
        native = self.native_tools
        caps = self.show().get("capabilities", [])
        sys_text = (
            system
            if native or not tools
            else system + JSON_PROTOCOL + json.dumps(tools, ensure_ascii=False)
        )
        body = {"model": self.model, "messages": self._messages(sys_text, messages, native), "stream": False,
                "keep_alive": KEEP_ALIVE, "options": {"temperature": self.temperature, "num_ctx": NUM_CTX,
                "num_predict": MAX_TOKENS, "repeat_penalty": 1.1}}  # fmt: skip
        if native and tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        if "thinking" in caps:
            body["think"] = False  # faster; the answers are short and tool-based
        t0 = time.time()
        d = self._post("/api/chat", body)
        msg = d.get("message", {})
        if native:
            calls = [{"id": f"call_{i}", "name": c["function"]["name"], "arguments": c["function"].get("arguments") or {}}
                     for i, c in enumerate(msg.get("tool_calls") or [])]  # fmt: skip
            reply = Reply(
                content=strip_thinking(msg.get("content", "")), tool_calls=calls
            )
        else:
            reply = (
                parse_json_reply(msg.get("content", ""))
                if tools
                else Reply(content=strip_thinking(msg.get("content", "")))
            )
        reply.tokens_in, reply.tokens_out = (
            d.get("prompt_eval_count", 0),
            d.get("eval_count", 0),
        )
        reply.seconds = time.time() - t0
        return reply


class AnthropicLLM:
    """Claude through the Messages API (httpx; no SDK needed). Off by default."""

    def __init__(self, model: str, timeout: float = 120, api_key: str | None = None):
        if api_key is None:
            from dotenv import dotenv_values

            api_key = os.environ.get("ANTHROPIC_API_KEY") or dotenv_values(
                os.path.join(os.path.dirname(__file__), "..", "..", "..", ".env")).get("ANTHROPIC_API_KEY")  # fmt: skip
        if not api_key:
            raise AssistantUnavailable("no ANTHROPIC_API_KEY in .env")
        self.model, self.timeout, self._key = model, timeout, api_key
        self.name = f"anthropic:{model}"

    @staticmethod
    def _messages(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                blocks = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in m["tool_calls"]]  # fmt: skip
                out.append({"role": "assistant", "content": blocks})
            elif m["role"] == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": m["tool_call_id"],
                    "content": m["content"],
                }
                if (
                    out
                    and out[-1]["role"] == "user"
                    and isinstance(out[-1]["content"], list)
                ):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def chat(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        body = {"model": self.model, "max_tokens": 1024, "system": [{"type": "text", "text": system,
                "cache_control": {"type": "ephemeral"}}], "messages": self._messages(messages),
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                          for t in tools]}  # fmt: skip
        t0 = time.time()
        try:
            r = httpx.post(ANTHROPIC_URL, json=body, timeout=self.timeout, headers={
                "x-api-key": self._key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"})  # fmt: skip
        except httpx.HTTPError as exc:
            raise AssistantUnavailable(
                f"Claude API not reachable ({exc.__class__.__name__})"
            ) from exc
        if r.status_code == 529 or r.status_code == 429:
            raise AssistantBusy("Claude API busy")
        if r.status_code >= 400:
            raise AssistantUnavailable(f"Claude API error {r.status_code}")
        d = r.json()
        text = "".join(b.get("text", "") for b in d["content"] if b["type"] == "text")
        calls = [
            {"id": b["id"], "name": b["name"], "arguments": b["input"]}
            for b in d["content"]
            if b["type"] == "tool_use"
        ]
        u = d.get("usage", {})
        tokens_in = (
            u.get("input_tokens", 0)
            + u.get("cache_read_input_tokens", 0)
            + u.get("cache_creation_input_tokens", 0)
        )
        return Reply(content=text.strip(), tool_calls=calls, tokens_in=tokens_in,
                     tokens_out=u.get("output_tokens", 0), seconds=time.time() - t0)  # fmt: skip


class ScriptedLLM:
    """Replies from a list (tests): each item a Reply, or a function of (system, messages)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []
        self.name = "scripted"

    def chat(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        self.seen.append([dict(m) for m in messages])
        r = self.replies.pop(0)
        return r(system, messages) if callable(r) else r


def make_llm(provider: str, model: str, ollama_url: str, anthropic_model: str):
    if provider == "ollama":
        return OllamaLLM(ollama_url, model)
    if provider == "anthropic":
        return AnthropicLLM(anthropic_model)
    raise AssistantUnavailable("the assistant is switched off")
