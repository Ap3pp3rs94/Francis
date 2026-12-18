"""Francis's one local model. Uses the existing owner-verified Hermes engine.

No endpoint from model output, environment or client configuration. No internet
transport, proxy, redirects, external provider, fallback or automatic retries.
"""

from pathlib import Path
import pwd
import os
import http.client
import json


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

MODEL = "NVIDIA-Nemotron-3.5-Bolt-74B-A9B-24GB"
HOST = "127.0.0.1"
PORT = 18434
ROOT = "http://127.0.0.1:18434"
READY = ("loaded", "ready")
BUSY_EXIT = 75  # Dedicated empty temporary failure from our one-shot adapter.


class Unavailable(RuntimeError):
    pass


class RateLimited(Unavailable):
    """Local capacity response, with no response body or automatic retry."""


def require(ok):
    if not ok:
        raise Unavailable("The DGX could not verify local Nemotron. No cloud fallback.")


def request(path, payload=None, timeout=4):
    from hermes_cli.local_runtime.endpoint import managed_root

    route = managed_root()
    require(route and route[0] == ROOT and route[1])
    require(path in ("/models", "/v1/chat/completions", "/v1/chat/completions?autoload=false") and 0 < timeout <= 130)
    if payload is not None:
        require(path.startswith("/v1/chat/completions") and payload["model"] == MODEL and not payload.get("stream"))
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        body = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else None
        require(not body or len(body) <= 524288)
        conn.connect()
        require(conn.sock.getpeername()[:2] == (HOST, PORT) and managed_root() == route)
        conn.request(
            "POST" if body else "GET",
            path,
            body=body,
            headers={"Authorization": "Bearer " + route[1], "Content-Type": "application/json"},
        )
        reply = conn.getresponse()
        if reply.status == 429:
            raise RateLimited("Local model is busy.")
        require(reply.status == 200)
        raw = reply.read(524289)
        require(len(raw) <= 524288)
        return json.loads(raw)
    finally:
        conn.close()


def status():
    all_models = request("/models")["data"]
    states = {r["id"]: r["status"]["value"] for r in all_models}
    require(MODEL in states and len(all_models) == len(states))
    return states


def available():
    for row in Path("/proc/meminfo").read_text().splitlines():
        if row.startswith("MemAvailable:"):
            return int(row.split()[1]) // 1024
    raise Unavailable


def answer(messages, *, max_tokens, timeout=100, resident=False, **settings):
    states = status()
    require(not resident or states[MODEL] in READY)
    if states[MODEL] not in READY:
        # A cold start must not evict another person's active model.
        require(
            states[MODEL] in ("unloaded", "loading")
            and all(s == "unloaded" for m, s in states.items() if m != MODEL)
            and available() >= 49152
        )
    require(
        1 <= max_tokens <= 4096 and set(settings) <= {"tools", "tool_choice", "response_format", "temperature", "seed"}
    )
    payload = dict(
        model=MODEL,
        messages=messages,
        max_tokens=max_tokens,
        stream=False,
        chat_template_kwargs={"enable_thinking": False},
        **settings,
    )
    reply = request("/v1/chat/completions" + ("?autoload=false" if resident else ""), payload, timeout=timeout)
    require(reply.get("model") == MODEL and len(reply["choices"]) == 1 and status()[MODEL] in READY)
    return reply


def confine():
    # Defense in depth in the single-use model process. No calls to DNS
    # services, proxy servers or any hosted helper during bootstrap either.
    import sys

    def check(event, args):
        if event == "socket.connect":
            require(args[1] == (HOST, PORT))
        if event == "socket.getaddrinfo":
            require(args[:2] == (HOST, PORT))

    sys.addaudithook(check)


def generate(messages, **params):
    """Run the model adapter in Hermes Python. The UI/tool client uses system GTK."""
    import subprocess

    python = str(ACCOUNT_HOME / ".hermes/tools/python-3.14.9+20261021-linux-arm64/bin/python3")
    payload = json.dumps(dict(messages=messages, **params), ensure_ascii=False).encode()
    require(len(payload) <= 524288)
    run = subprocess.run(
        [python, "-IB", str(Path(__file__).resolve()), "--generate"],
        cwd="/",
        capture_output=True,
        input=payload,
        timeout=params["timeout"] + 3,
        env=dict(HOME=str(ACCOUNT_HOME), LANG="C.UTF-8", PATH="/usr/bin:/bin"),
    )
    if run.returncode == BUSY_EXIT and run.stdout == b"":
        raise RateLimited("Local model is busy.")
    require(run.returncode == 0 and 0 < len(run.stdout) <= 524288)
    answer = json.loads(run.stdout)
    require(answer["model"] == MODEL and len(answer["choices"]) == 1)
    return answer


if __name__ == "__main__":
    import sys
    import os
    import resource
    import contextlib

    require(sys.flags.isolated and sys.dont_write_bytecode and sys.argv[1:] == ["--generate"])
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    confine()
    try:
        with open(os.devnull, "w") as sink, contextlib.redirect_stderr(sink), contextlib.redirect_stdout(sink):
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import orb_francis_chat

            orb_francis_chat.bootstrap()
            raw = sys.stdin.buffer.read(524289)
            require(len(raw) <= 524288)
            reply = answer(**json.loads(raw))
            row = reply["choices"][0]
            row["message"].pop("reasoning_content", None)
        print(json.dumps(dict(model=MODEL, choices=[row]), ensure_ascii=False))
    except RateLimited:
        sys.exit(BUSY_EXIT)
    except Exception:
        sys.exit(1)
