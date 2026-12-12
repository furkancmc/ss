"""Soru değişim kaydı: eski ham sorular ile mevcut durum karşılaştırılır, panelin "Soru Değişimi" sayfasını besler.

Çıktı: ops/question_changes.jsonl, her satır bir soru:
  status: korunan | elenen | yeni
  reason: elenme sebebi (d0_dropped_tasks.json) ya da boş
  in_final: dataset_qa_5000.jsonl içinde mi (D2 sonrası)
Kaynaklar: ops/backup/d1_raw_qa.pre_incremental.jsonl (eski), ip2_dataset/data/d1_raw_qa.jsonl (güncel).
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA = ROOT_DIR / "ip2_dataset" / "data"
OLD_RAW = ROOT_DIR / "ops" / "backup" / "d1_raw_qa.pre_incremental.jsonl"
OUT = ROOT_DIR / "ops" / "question_changes.jsonl"


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                pass  # yazılmakta olan son satır
    return rows


def build() -> int:
    old = _read(OLD_RAW)
    cur = {q["id"]: q for q in _read(DATA / "d1_raw_qa.jsonl")}
    final_ids = {q["id"] for q in _read(DATA / "dataset_qa_5000.jsonl")}
    dropped = {}
    dp = DATA / "d0_dropped_tasks.json"
    if dp.exists():
        dropped = {d["task_id"]: d["reason"] for d in json.loads(dp.read_text(encoding="utf-8"))}

    def row(q: dict, status: str, reason: str = "") -> dict:
        return {
            "id": q["id"], "status": status, "reason": reason, "task_id": q.get("task_id", ""),
            "category": q.get("category", ""), "split": q.get("split", ""),
            "model": q.get("generator_model", ""), "in_final": q["id"] in final_ids,
            "question": (q.get("question") or "")[:400], "expected_answer": (q.get("expected_answer") or "")[:400],
        }

    out: list[dict] = []
    old_ids = set()
    for q in old:
        old_ids.add(q["id"])
        if q.get("task_id") in dropped:
            out.append(row(q, "elenen", dropped[q["task_id"]]))
        else:
            out.append(row(cur.get(q["id"], q), "korunan"))
    for qid, q in cur.items():
        if qid not in old_ids:
            out.append(row(q, "yeni"))
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n", encoding="utf-8")
    tmp.replace(OUT)
    return len(out)


if __name__ == "__main__":
    print(build(), "satır")
