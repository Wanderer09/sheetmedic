"""Keep one headless LibreOffice process available for repeated recalculation."""

import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time


def child_environment(path):
    """Point native-process temp files at the run directory without changing the host."""
    env = {name: value for name, value in os.environ.items() if not name.endswith("API_KEY")}
    path = str(path.resolve())
    return env | {"TEMP": path, "TMP": path, "TMPDIR": path, "PYTHONIOENCODING": "utf-8"}


class LibreOfficeBridge:
    def __init__(self, executable, root):
        self.executable = Path(executable).resolve()
        self.root = Path(root)
        self.responses = queue.Queue()
        self.lock = threading.Lock()
        self.office = self.worker = None

    def __enter__(self):
        env = child_environment(self.root)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        profile = f"-env:UserInstallation={(self.root / 'profile').as_uri()}"
        self.version = subprocess.check_output(
            [str(self.executable), profile, "--version"], text=True, encoding="utf-8",
            errors="replace", timeout=20, env=env, creationflags=flags,
        ).strip()
        name = "sheetmedic_" + secrets.token_hex(10)
        try:
            self.office = subprocess.Popen(
                [str(self.executable), profile, "--headless", "--nologo", "--nodefault",
                 "--norestore", f"--accept=pipe,name={name};urp;StarOffice.ServiceManager"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, creationflags=flags,
            )
            self.worker = subprocess.Popen(
                [str(self.executable.with_name("python.exe")), "-B", str(Path(__file__).resolve()), name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=env, creationflags=flags, text=True, encoding="utf-8",
            )
            threading.Thread(target=self.read_responses, daemon=True).start()
            if self.receive(30) != {"ready": True}:
                raise RuntimeError("The LibreOffice worker did not initialize.")
        except Exception:
            self.__exit__()
            raise
        return self

    def read_responses(self):
        with self.worker.stdout as stream:
            for line in stream:
                try:
                    self.responses.put(json.loads(line))
                except ValueError:
                    self.responses.put({"error": "Invalid output from LibreOffice worker."})
        self.responses.put({"error": "The LibreOffice worker disconnected."})

    def receive(self, seconds):
        try:
            response = self.responses.get(timeout=seconds)
        except queue.Empty as exc:
            raise RuntimeError("The LibreOffice worker did not respond in time.") from exc
        if "error" in response:
            raise RuntimeError(response["error"])
        return response

    def calculate(self, path, locations, output=None):
        request = {"book": path.resolve().as_uri(), "locations": locations,
                   "output": output.resolve().as_uri() if output else None}
        with self.lock:
            self.worker.stdin.write(json.dumps(request) + "\n")
            self.worker.stdin.flush()
            return self.receive(45)["cells"]

    def __exit__(self, *_):
        if self.worker:
            try:
                self.worker.stdin.close()
                self.worker.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self.worker.kill()
                self.worker.wait()
        if self.office:
            try:
                self.office.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.office.terminate()
                self.office.wait()


def worker_main(pipe):
    import uno

    def prop(name, value):
        item = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
        item.Name, item.Value = name, value
        return item

    def send(data):
        print(json.dumps(data), flush=True)

    context = uno.getComponentContext()
    resolver = context.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", context)
    deadline = time.monotonic() + 25
    remote = None
    while time.monotonic() < deadline:
        try:
            remote = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
            break
        except Exception:
            time.sleep(0.15)
    if remote is None:
        send({"error": "Could not connect to the headless LibreOffice process."})
        return
    desktop = remote.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", remote)
    options = (
        prop("Hidden", True), prop("ReadOnly", True),
        prop("MacroExecutionMode", uno.getConstantByName("com.sun.star.document.MacroExecMode.NEVER_EXECUTE")),
        prop("UpdateDocMode", uno.getConstantByName("com.sun.star.document.UpdateDocMode.NO_UPDATE")),
    )
    send({"ready": True})
    try:
        for line in sys.stdin:
            document = None
            try:
                request = json.loads(line)
                document = desktop.loadComponentFromURL(request["book"], "_blank", 0, options)
                if document is None:
                    raise ValueError("LibreOffice could not open the workbook.")
                document.calculateAll()
                cells = []
                for sheet, address in request["locations"]:
                    cell = document.Sheets.getByName(sheet).getCellRangeByName(address)
                    error = cell.getError()
                    if error:
                        label = cell.String
                        cells.append({"value": None, "error": label if label.startswith("#") else f"Err:{error}"})
                    else:
                        kind = cell.FormulaResultType.value
                        if kind == "TEXT":
                            value = cell.String
                        elif kind == "EMPTY":
                            value = None
                        else:
                            value = cell.Value
                        cells.append({"value": value, "error": None})
                if request["output"]:
                    document.storeToURL(request["output"], (prop("FilterName", "Calc MS Excel 2007 XML"),))
                document.close(True)
                document = None
                send({"cells": cells})
            except Exception as exc:
                if document is not None:
                    document.dispose()
                send({"error": f"LibreOffice could not recalculate: {exc}"})
    finally:
        desktop.terminate()


if __name__ == "__main__":
    worker_main(sys.argv[1])
