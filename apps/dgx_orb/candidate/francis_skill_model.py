"""Local rank-one training for a single choice before an Auto reply."""

import struct

import francis_capabilities as calls
import francis_private_model as pm
import francis_skill_cases as cases
import francis_timing_model as model


class Session(model.Session):
    def __init__(self, deadline, vectors=()):
        pm.PrivateModel.__init__(self, "bolt", deadline, loading=lambda: calls.running("local.weight_load"))
        self.vectors = vectors

    def _launch(self, path):
        if not self.vectors:
            return pm._spawn("bolt", path, self._address, embeddings=True)
        return pm._spawn("bolt", path, self._address, skills=tuple(map(model.adapter, self.vectors)))


def choose(engine, prompt, index, *, timeout=12):
    """Use the same constrained decoder for held-out scoring and in Reply."""
    layers = [] if index is None else [dict(id=index, scale=1.0)]
    result = model.Session._post(
        engine,
        "/completion",
        _timeout=timeout,
        prompt=prompt,
        n_predict=1,
        temperature=0,
        seed=42,
        cache_prompt=False,
        grammar="root ::= [AB]",
        lora=layers,
    )
    if (
        result["tokens_predicted"] != 1
        or result["content"] not in ("A", "B")
        or result.get("truncated", True)
        or result["generation_settings"]["lora"] != layers
    ):
        raise ValueError
    return result["content"] == "A"


def _add(base, delta):
    return [a + b for a, b in zip(base, struct.unpack("<4096f", delta), strict=True)]


def train(day, topic, prior, deadline, *, replay=""):
    base = model.frozen()
    items = cases.training(day, topic, replay)
    with Session(deadline) as session, calls.running("local.weight_examples"):
        calls.activity.emit("model", "reading", engine="bolt")
        hidden = []
        for number, (text, _) in enumerate(items, 1):
            with calls.running(f"lesson.sample.study.n{number}"):
                hidden.append(session.hidden(cases.prompt(topic, text)))
    calls.activity.finish("model")
    with calls.running("local.weight_fit"):
        delta = model.fit(hidden, [label for _, label in items], _add(base, prior) if prior else base)
        vector = struct.pack("<4096f", *_add(struct.unpack("<4096f", prior), delta)) if prior else delta
        model.validate_vector(vector)
    return vector


def evaluate(day, topic, prior, vector, deadline):
    # Require a win over the current adapter, while protecting every correct
    # decision of the unmodified model too. Never fit on these scenarios.
    vectors = (vector, prior) if prior else (vector,)
    rows = {i: [] for i in ([None, 1, 0] if prior else [None, 0])}
    with Session(deadline, vectors) as session, calls.running("local.weight_test"):
        calls.activity.emit("model", "challenging", engine="bolt")
        for number, (text, label) in enumerate(cases.examples(day, topic, exam=True), 1):
            with calls.running(f"lesson.sample.test.n{number}"):
                prompt = cases.prompt(topic, text)
                for index, row in rows.items():
                    row.append("1" if choose(session, prompt, index) == label else "0")
    return ["".join(row) for row in rows.values()]
