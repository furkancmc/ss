"""Read-only data views shared by the thesis screens and the live dashboard."""
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from threading import Lock

ROOT = Path(os.environ.get("MEVZUAT_DATA_ROOT") or Path(__file__).resolve().parents[2]).resolve()
DATA = ROOT / "ip2_dataset" / "data"
FILES = {"questions": "dataset_qa_5000.jsonl", "robustness": "dataset_robustness_test_500.jsonl"}
FILTERS = {
    "questions": ("category", "split", "must_abstain", "difficulty", "generator_model"),
    "robustness": ("robustness_scenario", "gold_crag_label", "gold_action"),
}
_cache = {}
_lock = Lock()


def read_source(path):
    """Replace the cached snapshot only after a successful read."""
    with _lock:
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if path in _cache and _cache[path][0] == stamp:
                return _cache[path][1]
            with path.open(encoding="utf-8-sig") as stream:
                if path.suffix == ".jsonl":
                    data = []
                    for line in stream:
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(row, dict):
                            data.append(row)
                else:
                    data = json.load(stream)
            _cache[path] = stamp, data
            return data
        except (OSError, ValueError):
            return None


def overview():
    rows = read_source(DATA / FILES["questions"])
    robust = read_source(DATA / FILES["robustness"])
    matrix = defaultdict(Counter)
    for row in rows or ():
        matrix[row["category"]][row["split"]] += 1
    quality = []
    for filename, key, label in (
        ("d2_validation_report.json", "final_dual_consensus_pct", "Çift jüri uzlaşısı (%)"),
        ("d3_robustness_report.json", "robustness_test_total", "Dayanıklılık örneği"),
        ("d5_quality_report.json", "qa_total", "Kalite raporundaki soru"),
        ("d5_layer1_audit.json", "total_flagged_qa", "İlk denetimde işaretlenen"),
        ("d5_layer2_summary.json", "rerank_scored", "Yeniden sıralanan örnek"),
    ):
        report = read_source(DATA / filename) or {}
        quality.append({"label": label, "value": report.get(key), "source": filename})
    return {"graph": read_source(ROOT / "data" / "step6_graph_inventory.json") or {},
            "matrix": matrix, "questions": len(rows) if rows is not None else None,
            "robustness": len(robust) if robust is not None else None, "quality": quality}


def browse(kind, params):
    rows = read_source(DATA / FILES[kind])
    if rows is None:
        return {"error": "Veri dosyası henüz bağlanmadı."}
    if params.get("id"):
        return {"item": next((r for r in rows if r["id"] == params["id"]), None)}
    fields = FILTERS[kind]
    facets = {key: sorted({str(r[key]) for r in rows if r.get(key) is not None}) for key in fields}
    query = params.get("q", "").casefold()
    selected = [r for r in rows if all(not params.get(k) or str(r.get(k)) == params[k] for k in fields)
                and query in (r["id"] + " " + r["question"]).casefold()]
    size = 16
    page = min(max(1, int(params.get("page", 1))), max(1, (len(selected) + size - 1) // size))
    return {"total": len(selected), "page": page, "size": size, "filters": facets,
            "items": [{k: r.get(k) for k in ("id", "question", *fields)}
                      for r in selected[(page - 1) * size:page * size]]}
