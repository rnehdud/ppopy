"""Opt-in local GGUF selector for the development member app (CPU, finite choices)."""

import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

from .dialogue import messages, validate_selection, VERSION

MODEL_FILE = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
MODEL_SHA256 = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
GGUF_REVISION = "a06e946bb6b655725eafa393f4a9745d460374c9"
SERVER_TAG = "b12224"
RESOURCE_POLICY = json.loads((Path(__file__).parents[1] / "config/kb_choice_gguf_candidate.json").read_bytes())
if RESOURCE_POLICY["production_enabled"] is not False:
    raise ValueError("Unreviewed GGUF production activation")
SERVER_DIGESTS = {
    "e7e3c60a5e612460d095bfd219047040d6bb9d0b56466aae30a480980b676959",
    "0f05ef3b86fb88629e55242c0dc8596753d5cb33fcbc9df2f67f8cfbaf6eeaf2",
}


def prompt_for(packet):
    if packet.get("phase") != "select" or packet.get("data_kind") not in ("synthetic", "local_review"):
        raise ValueError("Only local finite-choice reviews are supported")
    rows = messages(packet)
    if any("<|" in row["content"] for row in rows):
        raise ValueError("Reserved tokenizer delimiter in review")
    # Pinned checkpoint template for the only supported system + user turn.
    text = "".join(f'<|im_start|>{row["role"]}\n{row["content"]}<|im_end|>\n' for row in rows)
    return text + "<|im_start|>assistant\n"


class UnixConnection(HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def local_request(path, route, deadline, body=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Local model deadline")
    connection = UnixConnection(path, remaining)
    try:
        payload = None if body is None else json.dumps(body).encode()
        connection.request("GET" if body is None else "POST", route, payload, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Local inference returned HTTP {response.status}")
        limit = RESOURCE_POLICY["maximum_response_bytes"]
        raw = response.read(limit + 1)
        if len(raw) > limit or time.monotonic() > deadline:
            raise ValueError("Local inference exceeded its response limit")
        return json.loads(raw)
    finally:
        connection.close()


class LocalGgufChoice:
    mode = "local_llm"
    execution_location = "local_arm64_cpu_gguf"

    def __init__(self, server, model):
        self.server = Path(server).resolve(strict=True)
        self.model = Path(model).resolve(strict=True)
        for path, pins in [(self.server, SERVER_DIGESTS), (self.model, {MODEL_SHA256})]:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() not in pins:
                    raise ValueError("Unrecognized local llama.cpp binary or Qwen model")
        self.model_identity = {"revision": GGUF_REVISION, "weights_sha256": MODEL_SHA256,
                               "runtime": SERVER_TAG, "prompt_version": VERSION, "adapters_loaded": False}
        self.calls = 0
        self.trace = threading.local()
        self.lock = threading.Lock()

    @property
    def inference_attempts(self):
        return getattr(self.trace, "attempts", 0)

    @property
    def last_run(self):
        return getattr(self.trace, "generation", {})

    def generate_choice(self, packet):
        self.trace.generation = {}
        text = prompt_for(packet)
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Local inference slot in use")
        try:
            try:
                return self._generate(packet, text)
            except OSError as error:
                raise RuntimeError("Local inference unavailable") from error
        finally:
            self.lock.release()

    def _generate(self, packet, text):
        started = time.monotonic()
        # Leave time within the app's 35-second request for the member DB and receipt.
        deadline = started + RESOURCE_POLICY["selection_deadline_seconds"]
        with TemporaryDirectory(prefix="ppopy-qwen-", dir="/tmp") as folder:
            path = Path(folder) / "model.sock"
            command = [str(self.server), "--model", str(self.model), "--host", str(path), "--offline",
                       "-c", str(RESOURCE_POLICY["context_tokens"]), "-np", "1",
                       "-t", str(RESOURCE_POLICY["cpu_threads"]), "-tb", str(RESOURCE_POLICY["cpu_threads"]), "-ngl", "0",
                       "--cache-ram", "0", "--no-webui", "--log-disable"]
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, cwd=folder,
                                       env={"LD_LIBRARY_PATH": str(self.server.parent), "OMP_NUM_THREADS": str(RESOURCE_POLICY["cpu_threads"])})
            try:
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("Local inference process exited")
                    try:
                        if local_request(path, "/health", deadline).get("status") == "ok":
                            break
                    except (FileNotFoundError, ConnectionRefusedError, RuntimeError):
                        time.sleep(0.05)
                tokens = local_request(path, "/tokenize", deadline,
                                       {"content": text, "add_special": False, "parse_special": True})["tokens"]
                if not 0 < len(tokens) <= RESOURCE_POLICY["context_tokens"] - RESOURCE_POLICY["output_tokens"]:
                    raise ValueError("Selection exceeds context limit")
                self.trace.attempts = self.inference_attempts + 1
                self.calls += 1
                reply = local_request(path, "/completion", deadline, {
                    "prompt": tokens, "temperature": 0, "seed": 0, "id_slot": 0,
                    "cache_prompt": False, "n_predict": RESOURCE_POLICY["output_tokens"],
                })
                self.trace.generation = {"elapsed_seconds": round(time.monotonic() - started, 3),
                                 "prompt_tokens": len(tokens), "external_calls": 0}
                if reply.get("stop_type") == "limit":
                    raise ValueError("Incomplete model response")
                return validate_selection(packet, json.loads(reply["content"]))
            finally:
                process.kill()
                process.wait()
