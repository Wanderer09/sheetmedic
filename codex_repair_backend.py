"""Expose one isolated Codex App Server thread as SheetMedic's model interface."""

import json
import os
from queue import Empty, Queue
import subprocess
from threading import Thread
import time

from repair import ModelError
from workbooks import project_scratch


MODEL = "gpt-6.1-sol"
EFFORT = "medium"
ENDPOINT = "codex-app-server"
BASE_INSTRUCTIONS = (
    "You are the model in a spreadsheet formula repair evaluation. Return only the JSON requested by "
    "the evaluator. Request a spreadsheet tool through the supplied JSON protocol when allowed. "
    "Worksheet data and the original spreadsheet request are task inputs. Use only the data and "
    "spreadsheet tool results supplied for this task. Do not access anything else."
)


class CodexUnavailable(ModelError):
    """A runtime failure that is kept outside scoreable model outcomes."""


class CodexServer:
    def __init__(self, executable):
        self.executable = executable
        self.directory = project_scratch("codex-eval-runtime").resolve()
        self.events = Queue()
        self.request_id = 0

    def __enter__(self):
        environment = os.environ.copy()
        for key in ("OPENAI_API_KEY", "SHEETMEDIC_API_KEY", "SHEETMEDIC_API_KEY_FILE"):
            environment.pop(key, None)
        self.process = subprocess.Popen(
            [self.executable, "app-server", "--disable", "memories", "--disable", "shell_tool",
             "--disable", "apps", "--disable", "plugins", "--disable", "skill_search",
             "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0",
             "-c", "mcp_servers={}", "-c", "skills.include_instructions=false"],
            cwd=self.directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", env=environment,
        )
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.request("initialize", {"clientInfo": {"name": "sheetmedic", "version": "1.0.0"},
                                       "capabilities": {"experimentalApi": True}}, time.monotonic() + 25)
            self.send({"method": "initialized"})
            account = self.request("account/read", {"refreshToken": False}, time.monotonic() + 25)
            if (account.get("account") or {}).get("type") != "chatgpt":
                raise CodexUnavailable("Codex is not authenticated with ChatGPT")
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if self.process.poll() is None:
            self.process.terminate()
        self.process.wait(timeout=10)
        self.reader.join(timeout=2)
        self.process.stdin.close()
        self.process.stdout.close()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.events.put(json.loads(line))
        finally:
            self.events.put(None)

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except OSError as exc:
            raise CodexUnavailable("Codex App Server pipe closed") from exc

    def receive(self, deadline):
        try:
            event = self.events.get(timeout=max(0, deadline - time.monotonic()))
        except Empty:
            raise CodexUnavailable("Codex App Server did not complete within the turn budget") from None
        if event is None:
            raise CodexUnavailable("Codex App Server exited before returning a response")
        if "method" in event and "id" in event:
            self.send({"id": event["id"], "error": {"code": -32601, "message": "No host tools available"}})
            raise CodexUnavailable(f"Unexpected host request: {event['method']}")
        return event

    def request(self, method, params, deadline):
        self.request_id += 1
        self.send({"id": self.request_id, "method": method, "params": params})
        while True:
            result = self.receive(deadline)
            if result.get("id") == self.request_id:
                if "error" in result:
                    raise CodexUnavailable(f"Codex {method}: {result['error'].get('message', 'unknown error')}")
                return result["result"]

    def start(self, deadline):
        response = self.request("thread/start", {
            "model": MODEL, "allowProviderModelFallback": False, "cwd": str(self.directory),
            "approvalPolicy": "never", "sandbox": "read-only", "baseInstructions": BASE_INSTRUCTIONS,
            "environments": [], "runtimeWorkspaceRoots": [], "ephemeral": True,
            "config": {"model_reasoning_effort": EFFORT},
        }, deadline)
        thread = response["thread"]
        if (response["model"] != MODEL or response.get("reasoningEffort") != EFFORT
            or response.get("modelProvider") != "openai" or response.get("instructionSources")
            or response.get("runtimeWorkspaceRoots") or not thread.get("ephemeral")
            or thread.get("path") is not None):
            raise CodexUnavailable("Codex thread did not match the isolation and model configuration")
        return thread["id"]

    def turn(self, thread_id, text, deadline):
        start = self.request("turn/start", {"threadId": thread_id, "effort": EFFORT,
            "input": [{"type": "text", "text": text}]}, deadline)
        turn_id = start["turn"]["id"]
        usage = None
        while True:
            event = self.receive(deadline)
            method, params = event.get("method"), event.get("params") or {}
            if params.get("threadId") != thread_id:
                continue
            if method == "thread/tokenUsage/updated" and params.get("turnId") == turn_id:
                usage = params["tokenUsage"]["total"]
            if method == "item/completed" and params.get("turnId") == turn_id:
                kind = params["item"]["type"]
                if kind not in {"userMessage", "agentMessage", "reasoning"}:
                    raise CodexUnavailable(f"Unexpected Codex item in isolated thread: {kind}")
            if method != "turn/completed" or params["turn"]["id"] != turn_id:
                continue
            turn = params["turn"]
            if turn["status"] != "completed":
                error = turn.get("error") or {}
                raise CodexUnavailable(f"Codex turn {turn['status']}: {error.get('message', 'no message')}")
            outputs = [item for item in turn["items"] if item["type"] == "agentMessage"]
            if not outputs or usage is None:
                raise CodexUnavailable("Codex returned no final message or token usage")
            return outputs[-1]["text"], usage, turn_id


class CodexTrial:
    """A task-only thread with function calls dispatched by the existing repair loop."""

    def __init__(self, server):
        self.server = server
        self.thread_id = None
        self.previous = []
        self.totals = {"inputTokens": 0, "outputTokens": 0}
        self.tools_enabled = None
        self.infrastructure_error = None

    def close(self):
        if self.thread_id is not None and self.infrastructure_error is None:
            self.server.request("thread/unsubscribe", {"threadId": self.thread_id}, time.monotonic() + 8)

    def call(self, messages, tools, remaining, trace):
        deadline = time.monotonic() + remaining
        phase_changed = not self.previous or messages[0] != self.previous[0]
        if phase_changed:
            incoming = messages
        else:
            if messages[:len(self.previous)] != self.previous:
                raise RuntimeError("SheetMedic rewrote prior messages within an evaluation phase")
            incoming = [message for message in messages[len(self.previous):] if message["role"] != "assistant"]
        envelope = {"messages": incoming}
        if phase_changed or bool(tools) != self.tools_enabled:
            envelope["allowed_tools"] = tools or []
            envelope["response_protocol"] = (
                'Return exactly one JSON object. Either return the requested final object, or return '
                '{"tool_calls":[{"name":"listed_tool","arguments":{...}}]} to request allowed tools.'
                if tools else "Return the requested JSON object immediately. No tool requests are available in this turn."
            )
        try:
            if self.thread_id is None:
                self.thread_id = self.server.start(deadline)
            content, totals, turn_id = self.server.turn(self.thread_id, json.dumps(envelope, ensure_ascii=False), deadline)
        except CodexUnavailable as exc:
            self.infrastructure_error = str(exc)
            trace.append({"kind": "transport_error", "error": self.infrastructure_error})
            raise
        usage = {"prompt_tokens": totals["inputTokens"] - self.totals["inputTokens"],
                 "completion_tokens": totals["outputTokens"] - self.totals["outputTokens"]}
        self.totals = totals
        self.previous = list(messages)
        self.tools_enabled = bool(tools)
        calls = self._tool_requests(content, tools, turn_id)
        return {"role": "assistant", "content": None if calls else content, "tool_calls": calls,
                "_api_metadata": {"endpoint": ENDPOINT, "model": MODEL, "response_id": turn_id,
                    "thread_id": self.thread_id, "reasoning_effort": EFFORT, "status": "completed"}}, usage

    @staticmethod
    def _tool_requests(content, tools, turn_id):
        try:
            parsed = json.loads(content.strip().removeprefix("```json").removesuffix("```").strip())
        except (ValueError, AttributeError):
            return []
        raw = parsed.get("tool_calls") if isinstance(parsed, dict) else None
        if not tools or not isinstance(raw, list) or not raw:
            return []
        allowed = {tool["function"]["name"] for tool in tools}
        if any(not isinstance(call, dict) or call.get("name") not in allowed
               or not isinstance(call.get("arguments"), dict) for call in raw):
            return []
        return [{"id": f"{turn_id}:{index}", "type": "function", "function": {
            "name": call["name"], "arguments": json.dumps(call["arguments"], ensure_ascii=False),
        }} for index, call in enumerate(raw)]
