"""Integration contract for the future retriever, judge and answer generator."""
from dataclasses import asdict, dataclass, field
from typing import Protocol

from . import thesis_data as data

METHODS = ("vector", "graph", "hybrid")
OFFLINE = "Arama yöntemi henüz bağlanmadı."


@dataclass(frozen=True)
class Options:
    method: str
    k: int
    generator: str
    judge_model: str
    use_judge: bool


@dataclass
class Chunk:
    node_id: str
    text: str
    score: float | None = None


@dataclass
class Judgment:
    label: str
    action: str


@dataclass
class Answer:
    text: str
    sources: list[str] = field(default_factory=list)
    abstained: bool = False


class RagBackend(Protocol):
    def available(self, method: str) -> bool: ...
    def retrieve(self, question: str, method: str, k: int) -> list[Chunk]: ...
    def judge(self, question: str, chunk: Chunk, model: str) -> Judgment: ...
    def answer(self, question: str, chunks: list[Chunk], judgments: list[Judgment], model: str) -> Answer: ...


class DisconnectedBackend:
    def available(self, method):
        return False

    def retrieve(self, question, method, k):
        raise NotImplementedError(OFFLINE)

    def judge(self, question, chunk, model):
        raise NotImplementedError(OFFLINE)

    def answer(self, question, chunks, judgments, model):
        raise NotImplementedError(OFFLINE)


backend: RagBackend = DisconnectedBackend()


def query(question, opt):
    chunks = backend.retrieve(question, opt.method, opt.k)[:opt.k]
    judgments = [backend.judge(question, chunk, opt.judge_model) for chunk in chunks] if opt.use_judge else []
    answer = backend.answer(question, chunks, judgments, opt.generator)
    return {"chunks": [asdict(c) for c in chunks], "judgments": [asdict(j) for j in judgments],
            "answer": asdict(answer)}


def article(node_id):
    parts = node_id.split(":")
    for i in range(2, len(parts), 2):
        if parts[i] in ("FIKRA", "BENT", "ALT_BENT"):
            return ":".join(parts[:i])
    return node_id


def measurements(rows, opt):
    """Mean query-level metrics. Only questions with multiple gold articles enter any/all."""
    buckets = {"total": {}}
    for row in rows:
        category = row["category"]
        group = buckets.setdefault(category, {})
        result = query(row["question"], opt)
        gold = {article(node) for node in row.get("gold_node_ids", [])}
        values = {}
        if row.get("must_abstain") or category == "abstention":
            values["abstention"] = int(result["answer"]["abstained"])
        elif gold:
            ranked = [article(c["node_id"]) for c in result["chunks"]]
            matched = gold.intersection(ranked)
            rank = next((i for i, a in enumerate(ranked, 1) if a in gold), None)
            values.update(hit=int(bool(matched)), mrr=1/rank if rank else 0, recall=len(matched)/len(gold))
            if len(gold) > 1:
                values.update(any=int(bool(matched)), all=int(matched == gold))
        for target in (buckets["total"], group):
            for metric, value in values.items():
                target.setdefault(metric, []).append(value)
    return {key: {metric: sum(v)/len(v) for metric, v in group.items()} for key, group in buckets.items()}


def execute(task, body):
    method = body.get("method", "vector")
    k = body.get("k", 5)
    if method not in METHODS or type(k) is not int or not 1 <= k <= 50:
        raise ValueError
    methods = ["vector", "graph"] if task == "compare" else [method]
    if any(not backend.available(m) for m in methods):
        return {"connected": False, "message": OFFLINE}
    def options(m):
        return Options(m, k, body.get("generator", ""), body.get("judge_model", ""), body.get("use_judge") is True)
    if task == "query":
        question = body.get("question", "").strip()
        if not question or len(question) > 5000:
            raise ValueError
        return {"connected": True, **query(question, options(method))}
    rows = data.read_source(data.DATA / data.FILES["questions"])
    if rows is None:
        return {"error": "Test soru seti henüz bağlanmadı."}
    selected = [r for r in rows if r.get("split") == "test" and
                (not body.get("category") or r["category"] == body["category"])]
    return {"connected": True, "count": len(selected),
            "results": {m: measurements(selected, options(m)) for m in methods}}
