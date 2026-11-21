"""Route concurrent ephemeral benchmark threads through one Codex App Server."""

import json
from queue import Empty, Queue
from threading import Lock, local
import time

from codex_repair_backend import CodexServer, CodexUnavailable


class BenchmarkCodexServer(CodexServer):
    def __init__(self, executable, idle_seconds):
        super().__init__(executable)
        self.idle_seconds = idle_seconds
        self.routes = {}
        self.responses = {}
        self.lock = Lock()
        self.write_lock = Lock()
        self.local = local()
        self.closed = False

    def send(self, message):
        with self.write_lock:
            super().send(message)

    def _read(self):
        try:
            for line in self.process.stdout:
                event = json.loads(line)
                params = event.get("params") or {}
                thread_id = params.get("threadId")
                if "id" in event and "method" in event:
                    self.send({"id": event["id"],
                               "error": {"code": -32601, "message": "No host tools available"}})
                    continue
                with self.lock:
                    if "id" in event:
                        queue = self.responses.get(event["id"])
                        if queue is not None:
                            queue.put(event)
                    elif thread_id in self.routes:
                        events, _ = self.routes[thread_id]
                        if event["method"] == "turn/started":
                            self.routes[thread_id] = (events, params["turn"]["id"])
                        events.put(event)
        finally:
            with self.lock:
                self.closed = True
                for queue in self.responses.values():
                    queue.put(None)
                for queue, _ in self.routes.values():
                    queue.put(None)

    def _wait(self, queue, deadline):
        try:
            event = queue.get(timeout=max(0, min(self.idle_seconds, deadline - time.monotonic())))
        except Empty:
            raise CodexUnavailable("Codex App Server did not complete within the turn budget") from None
        if event is None:
            raise CodexUnavailable("Codex App Server exited before returning a response")
        return event

    def receive(self, deadline):
        return self._wait(self.local.events, deadline)

    def request(self, method, params, deadline):
        with self.lock:
            if self.closed:
                raise CodexUnavailable("Codex App Server exited before returning a response")
            self.request_id += 1
            request_id = self.request_id
            queue = self.responses[request_id] = Queue()
        try:
            self.send({"id": request_id, "method": method, "params": params})
            result = self._wait(queue, deadline)
            if "error" in result:
                raise CodexUnavailable(f"Codex {method}: {result['error'].get('message', 'unknown error')}")
            return result["result"]
        finally:
            with self.lock:
                self.responses.pop(request_id, None)
                if method == "thread/unsubscribe":
                    self.routes.pop(params["threadId"], None)

    def start(self, deadline):
        thread_id = super().start(deadline)
        with self.lock:
            self.routes[thread_id] = (Queue(), None)
        return thread_id

    def turn(self, thread_id, text, deadline):
        with self.lock:
            self.local.events = self.routes[thread_id][0]
        try:
            return super().turn(thread_id, text, deadline)
        finally:
            del self.local.events

    def discard(self, thread_id):
        if thread_id is None:
            return
        with self.lock:
            _, turn_id = self.routes.get(thread_id, (None, None))
        try:
            if turn_id:
                self.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id}, time.monotonic() + 5)
        except CodexUnavailable:
            pass
        try:
            self.request("thread/unsubscribe", {"threadId": thread_id}, time.monotonic() + 5)
        except CodexUnavailable:
            pass
