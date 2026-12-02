"""Run the bundled local vision model for the lifetime of a development task."""

import json
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic, sleep

import httpx


BUNDLED_MODEL = "qwen3-vl-8b-local"
DEFAULT_BASE_URL = "http://127.0.0.1:8081/v1"
LAUNCHER = Path(__file__).resolve().parents[1] / "tools" / "start_local_model.ps1"


@contextmanager
def local_endpoint(base_url: str | None, model: str) -> Iterator[str]:
    if base_url is not None or model != BUNDLED_MODEL:
        yield base_url or DEFAULT_BASE_URL
        return

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    launch = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
            "-File", str(LAUNCHER), "-Port", str(port), "-PrintCommand",
        ],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    if launch.returncode:
        raise OSError(f"Could not prepare the bundled local model.\n{launch.stderr.strip()}")

    address = f"http://127.0.0.1:{port}"
    print(f"Loading {model} at {address} for this run.", file=sys.stderr, flush=True)
    with TemporaryFile() as log, httpx.Client(timeout=1, trust_env=False) as client:
        process = subprocess.Popen(json.loads(launch.stdout), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            deadline = monotonic() + 120
            while monotonic() < deadline and process.poll() is None:
                try:
                    response = client.get(f"{address}/health")
                    if response.status_code == 200 and process.poll() is None:
                        break
                except httpx.RequestError:
                    pass
                sleep(0.25)
            else:
                log.seek(0, 2)
                log.seek(max(0, log.tell() - 4096))
                detail = log.read().decode("utf-8", errors="replace").strip()
                raise OSError(f"Bundled local model did not become ready at {address}.\n{detail}")

            yield f"{address}/v1"
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
