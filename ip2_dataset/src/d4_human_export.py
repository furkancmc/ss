"""Adım D4 – İnsan Doğrulama Paketi (500 Gold Test + 200 Train Spot) ve Nihai İP2 Özet Raporu.

Çıktılar:
  - `ip2_dataset/data/d4_human_audit_gold_test_500.csv` (Excel/Sheets uyumlu UTF-8-BOM)
  - `ip2_dataset/data/d4_human_audit_train_spot_200.csv` (%5 rastgele Train spot-kontrol)
  - `ip2_dataset/data/_ip2_summary.json`
"""

from __future__ import annotations

import csv
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

from ip2_dataset.src.evren_async import DATA_DIR, StateTracker

FINAL_QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
D2_REPORT_PATH = DATA_DIR / "d2_validation_report.json"
D3_REPORT_PATH = DATA_DIR / "d3_robustness_report.json"
SUMMARY_PATH = DATA_DIR / "_ip2_summary.json"
CSV_TEST_PATH = DATA_DIR / "d4_human_audit_gold_test_500.csv"
CSV_SPOT_PATH = DATA_DIR / "d4_human_audit_train_spot_200.csv"


def export_csv(rows: list[dict[str, Any]], path: Path) -> None:
    fields = [
        "no",
        "id",
        "split",
        "category",
        "must_abstain",
        "hop_count",
        "generator_model",
        "gemma_score",
        "qwen_score",
        "question",
        "expected_answer",
        "gold_node_ids",
        "evidence_quote",
        "insan_karari",
        "insan_notu",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for idx, r in enumerate(rows, 1):
            w.writerow(
                {
                    "no": idx,
                    "id": r["id"],
                    "split": r["split"],
                    "category": r["category"],
                    "must_abstain": r["must_abstain"],
                    "hop_count": r.get("hop_count", 0),
                    "generator_model": r.get("generator_model", ""),
                    "gemma_score": r.get("gemma_score", ""),
                    "qwen_score": r.get("qwen_score", ""),
                    "question": r["question"],
                    "expected_answer": r["expected_answer"],
                    "gold_node_ids": " | ".join(r.get("gold_node_ids", [])),
                    "evidence_quote": r.get("evidence_quote", ""),
                    "insan_karari": "",
                    "insan_notu": "",
                }
            )


def main() -> None:
    tracker = StateTracker()
    tracker.set_phase("D4", "running", "İnsan kontrol CSV paketleri ve nihai İP2 özeti hazırlanıyor...", 50.0)

    qa = [json.loads(ln) for ln in FINAL_QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    test_rows = [r for r in qa if r["split"] == "test"]
    train_rows = [r for r in qa if r["split"] == "train"]

    rng = random.Random(2026)
    spot_rows = rng.sample(train_rows, min(200, len(train_rows)))

    export_csv(test_rows, CSV_TEST_PATH)
    export_csv(spot_rows, CSV_SPOT_PATH)

    d2_rep = json.loads(D2_REPORT_PATH.read_text(encoding="utf-8")) if D2_REPORT_PATH.exists() else {}
    d3_rep = json.loads(D3_REPORT_PATH.read_text(encoding="utf-8")) if D3_REPORT_PATH.exists() else {}

    summary = {
        "dataset_version": "ip2_v1.1_clean",
        "qa_total": len(qa),
        "qa_by_split": dict(Counter(r["split"] for r in qa)),
        "qa_by_category": dict(Counter(r["category"] for r in qa)),
        "qa_by_model": dict(Counter(r["generator_model"] for r in qa)),
        "abstain_total": sum(1 for r in qa if r["must_abstain"]),
        "abstain_pct": round(100.0 * sum(1 for r in qa if r["must_abstain"]) / max(1, len(qa)), 2),
        "human_audit_gold_test_csv": str(CSV_TEST_PATH.relative_to(DATA_DIR.parent.parent)),
        "human_audit_train_spot_csv": str(CSV_SPOT_PATH.relative_to(DATA_DIR.parent.parent)),
        "d2_validation": d2_rep,
        "d3_robustness": d3_rep,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    tracker.mark_phase_done(
        "D4",
        f"D4 tamamlandı: {len(test_rows)} Gold Test + {len(spot_rows)} Train Spot insan doğrulama paketi hazır (http://localhost:8765 üzerinden de onaylanabilir).",
    )
    print("[D4 TAMAMLANDI]", json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
