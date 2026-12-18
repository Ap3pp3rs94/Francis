"""Train one Bolt output direction for deciding when to surface practice results.

The output update is B @ A. Only the A/B choice logits move. The checkpoint stays
read-only. The adapter is never present in general conversation or tool calls.
"""

import hashlib
import json
import math
import struct

import francis_capabilities as calls
import francis_private_model as pm

WIDTH, VOCAB = 4096, 131072
YES, NO = 1065, 1066
# Bolt native GGUF. Pin the metadata including tokenizer and tensor directory
# before relying on the Q8_0 output.weight layout and the two single-token IDs.
_HEADER = "98314d7717d43b5c2f13c9574a8309ff9cb9aeabdf64b04d6522aa31a3878161"
_ROW = WIDTH // 32 * 34


def frozen():
    with pm._model_path("bolt").open("rb") as source:
        if hashlib.sha256(source.read(7925248)).hexdigest() != _HEADER:
            raise ValueError("Unsupported Bolt layout")
        source.seek(578350592 + YES * _ROW)
        raw = source.read(2 * _ROW)
    if len(raw) != 2 * _ROW:
        raise ValueError
    rows = [scale * x for scale, *block in struct.iter_unpack("<e32b", raw) for x in block]
    return [x - y for x, y in zip(rows[:WIDTH], rows[WIDTH:], strict=True)]


def _string(s):
    return struct.pack("<Q", len(s)) + s.encode("ascii")


def validate_vector(vector):
    if len(vector) != WIDTH * 4:
        raise ValueError
    weights = struct.unpack("<4096f", vector)
    if not 0 < math.sumprod(weights, weights) < 100:
        raise ValueError


def adapter(vector):
    """Serialize a rank-one llama.cpp LoRA as GGUF v3. All arrays are 32-byte aligned."""
    validate_vector(vector)
    raw = bytearray(struct.pack("<4sIQQ", b"GGUF", 3, 2, 4))
    for key, value in (
        ("general.architecture", "nemotron_h_moe"),
        ("general.type", "adapter"),
        ("adapter.type", "lora"),
    ):
        raw.extend(_string(key) + struct.pack("<I", 8) + _string(value))
    raw.extend(_string("adapter.lora.alpha") + struct.pack("<If", 6, 1.0))
    for name, width, height, offset in (("a", WIDTH, 1, 0), ("b", 1, VOCAB, len(vector))):
        raw.extend(_string("output.weight.lora_" + name) + struct.pack("<IQQIQ", 2, width, height, 0, offset))
    raw.extend(bytes(-len(raw) % 32))
    raw.extend(vector)
    output = bytearray(VOCAB * 4)
    struct.pack_into("<ff", output, YES * 4, 0.5, -0.5)
    return bytes(raw + output)


def fit(hidden, labels, base):
    """Minimize binary cross entropy on frozen Bolt states by gradient descent.

    Work in the span of the training states. Precondition the shared direction
    so the common prompt doesn't swamp differences between examples.
    """
    n = len(labels)
    if not n or len(hidden) != n or set(labels) != {True, False} or len(base) != WIDTH:
        raise ValueError
    dot = math.sumprod
    mean = [math.fsum(xs) / n for xs in zip(*hidden, strict=True)]
    size = dot(mean, mean)
    if not math.isfinite(size) or size <= 0:
        raise ValueError
    scale = [dot(x, mean) / size for x in hidden]
    residual = [dot(x, x) - s * s * size for x, s in zip(hidden, scale)]
    spread = sum(residual) / n
    if not math.isfinite(spread) or spread <= 0:
        raise ValueError
    directions = [[(v - s * m) / spread + 0.25 * s * m / size for v, m in zip(x, mean)] for x, s in zip(hidden, scale)]
    kernel = [[dot(d, x) for x in hidden] for d in directions]
    logits = [dot(base, x) for x in hidden]
    weights = [0.0] * n
    for _ in range(96):
        for i, label in enumerate(labels):
            p = 1 / (1 + math.exp(-max(-40.0, min(40.0, logits[i]))))
            step = (label - p) * (1 if label else 2) / max(1.0, kernel[i][i])
            weights[i] += step
            logits = [a + step * b for a, b in zip(logits, kernel[i])]
    return struct.pack("<4096f", *(dot(weights, col) for col in zip(*directions)))


class Session(pm.PrivateModel):
    """No arbitrary prompts, paths, remote connections or model selection from a receipt."""

    def __init__(self, deadline, vector=None):
        super().__init__("bolt", deadline, loading=lambda: calls.running("local.timing_load"))
        self.vector = vector

    def _launch(self, path):
        if self.vector is None:
            return pm._spawn("bolt", path, self._address, embeddings=True)
        return pm._spawn("bolt", path, self._address, adapter=adapter(self.vector))

    def _post(self, endpoint, *, _timeout=12, **data):
        client = pm._Connection(self._address, self._proc.pid, min(_timeout, self._remaining()))
        try:
            client.request("POST", endpoint, json.dumps(data), {"Content-Type": "application/json"})
            response = client.getresponse()
            raw = response.read(pm._LIMIT + 1)
            if response.status != 200 or len(raw) > pm._LIMIT:
                raise ValueError
            self._remaining()
            return json.loads(raw)
        finally:
            client.close()

    def hidden(self, prompt):
        response = self._post("/v1/embeddings", input=prompt, embd_normalize=-1)
        (item,) = response["data"]
        x = item["embedding"]
        if response["model"] != self.model or len(x) != WIDTH or not all(math.isfinite(v) for v in x):
            raise ValueError
        return x

    def choose(self, prompt, *, apply=True):
        if self.vector is None:
            raise ValueError
        result = self._post(
            "/completion",
            prompt=prompt,
            n_predict=1,
            temperature=0,
            seed=42,
            cache_prompt=False,
            grammar="root ::= [AB]",
            lora=[dict(id=0, scale=float(apply))],
        )
        if result["content"] not in ("A", "B") or result["tokens_predicted"] != 1 or result.get("truncated", True):
            raise ValueError
        return result["content"] == "A"


# All examples describe already verified improvements. Only the decision to
# surface one is learned. No user text, activity log or personal label is read.
_TRIGGERS = {
    "feedback": "a correction in Reply",
    "retry": "a question that took me two attempts",
    "mismatch": "a verified mistake in my answer",
    "forecast": "a missed forecast",
    "rotation": "a routine check",
    "recheck": "an earlier practice miss",
    "uncertain": "an uncertainty I noted",
}
_SUBJECTS = {
    "correction": "handling corrections",
    "numbers": "math and units",
    "constraints": "following constraints",
    "capability": "checking my capabilities",
    "evidence": "distinguishing facts from assumptions",
    "reference": "resolving names and dates",
}


def prompt(topic, reason, gain):
    if type(gain) is not int or not 1 <= gain <= 12:
        raise ValueError
    return (
        "I am Francis. Should I mention my improvement in Reply (A) or keep it on my map (B)? "
        "Prefer substantial gains and fixes to problems in Reply. Avoid routine interruptions.\n"
        f"I tested {_SUBJECTS[topic]} after {_TRIGGERS[reason]}. "
        f"On fresh examples I kept {gain} more correct {'detail' if gain == 1 else 'details'} out of 12.\nChoice:"
    )


def examples(*, evaluation):
    """Disjoint subjects. Each trigger occurs with both small and larger gains."""
    topics = ("reference", "evidence") if evaluation else ("correction", "numbers", "constraints", "capability")
    for i, topic in enumerate(topics):
        for j, reason in enumerate(_TRIGGERS):
            for gain in (1, 2 + (i + j) % 3):
                yield prompt(topic, reason, gain), gain >= 2 or reason in ("feedback", "retry", "mismatch")


def train(deadline):
    base = frozen()
    items = list(examples(evaluation=False))
    with Session(deadline) as model, calls.running("local.timing_examples"):
        calls.activity.emit("model", "reading", engine="bolt")
        hidden = [model.hidden(text) for text, _ in items]
    calls.activity.finish("model")
    with calls.running("local.timing_fit"):
        vector = fit(hidden, [label for _, label in items], base)
    return vector


def evaluate(deadline, vector):
    scores = [[], []]
    with Session(deadline, vector) as model, calls.running("local.timing_test"):
        calls.activity.emit("model", "challenging", engine="bolt")
        for text, label in examples(evaluation=True):
            for apply, row in enumerate(scores):
                choice = model.choose(text, apply=bool(apply))
                row.append("1" if choice == label else "0")
    return ["".join(row) for row in scores]
