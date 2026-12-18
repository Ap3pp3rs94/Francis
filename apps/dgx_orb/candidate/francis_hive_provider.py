"""Local Hermes worker for one confirmed, categorical Bolt opinion only."""

import contextlib
import json
import os
from pathlib import Path
import resource
import sys

HERE = Path(__file__).resolve().parent


def opinion(facts, *, resident=False):
    from francis_hive_advice import CHOICES, TIMEOUT, choices
    import francis_bolt as bolt

    options = choices(facts)
    descriptions = {key: CHOICES[key] for key in sorted(options)}
    system = (
        "You are the independent continuity specialist in Francis. Assess a 30-day absence. "
        "Pick the single most useful first step among the allowed options. "
        "A deadline later than 30 days does not rule out earlier preparation. "
        "Owner self means the person will be absent. A delegate is a label, not proof of acceptance. "
        "Follow ups means open items whose last prerequisite would be met by finishing this one. "
        'Return only a JSON object with exactly one key "choice" and one allowed option name as its value.'
    )
    prompt = json.dumps(dict(record=facts, options=descriptions), sort_keys=True)
    answer = bolt.answer(
        [dict(role="system", content=system), dict(role="user", content=prompt)],
        max_tokens=100,
        timeout=2.4 if resident else TIMEOUT,
        resident=resident,
        temperature=0,
        response_format={"type": "json_object"},
    )
    if (
        type(answer) is not dict
        or answer.get("model") != bolt.MODEL
        or type(answer.get("choices")) is not list
        or len(answer["choices"]) != 1
    ):
        raise ValueError
    reply = answer["choices"][0]
    if type(reply) is not dict or reply.get("finish_reason") != "stop":
        raise ValueError
    message = reply.get("message")
    if (
        type(message) is not dict
        or message.get("role") != "assistant"
        or message.get("tool_calls")
        or message.get("function_call")
        or message.get("refusal")
    ):
        raise ValueError
    body = message.get("content")
    if type(body) is not str or len(body) > 120:
        raise ValueError
    parsed = json.loads(body, object_pairs_hook=lambda p: p)
    if not body.strip().startswith("{") or len(parsed) != 1 or parsed[0][0] != "choice" or parsed[0][1] not in options:
        raise ValueError
    return dict(choice=parsed[0][1], model=bolt.MODEL)


def main():
    # No conversation, session metadata or user text enters this worker.
    if not sys.flags.isolated or sys.argv[1:] not in (["--opinion"], ["--resident"]):
        raise ValueError
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    sys.path.insert(0, str(HERE))
    import orb_francis_chat as chat
    import francis_bolt as bolt
    import francis_hive_advice as advice

    if any(Path(m.__file__).resolve().parent != HERE for m in (chat, bolt, advice)):
        raise RuntimeError
    bolt.confine()
    chat.bootstrap()
    print("READY", file=sys.__stdout__, flush=True)
    line = sys.stdin.buffer.readline(256)
    if not line.endswith(b"\n"):
        raise ValueError
    return opinion(json.loads(line), resident=sys.argv[1:] == ["--resident"])


if __name__ == "__main__":
    try:
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
            result = main()
    except Exception as exc:
        bolt_module = sys.modules.get("francis_bolt")
        if isinstance(exc, getattr(bolt_module, "RateLimited", ())):
            result = dict(state="limit")
        else:
            result = dict(state="invalid_answer" if isinstance(exc, ValueError) else "offline")
    print(json.dumps(result), flush=True)
