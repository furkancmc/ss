"""Adım 4B (LLM Atıf Çözümleme + Tür Doğrulama) kalite ve ablation doğrulama betiği."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP4A_DIR = ROOT_DIR / "data" / "step4a_citations"
STEP4B_DIR = ROOT_DIR / "data" / "step4b_citations"


def main() -> None:
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    real_norms = {n["norm_id"] for n in norms}
    valid_all: set[str] = set(real_norms)
    for n in norms:
        d2 = json.loads((STEP2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        for x in d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"]:
            valid_all.add(x["id"])

    metrics = json.loads((STEP4B_DIR / "_llm_metrics.json").read_text(encoding="utf-8"))
    invalid_real_targets = 0
    total = 0
    by_type_4a: dict[str, int] = {}
    by_type_4b: dict[str, int] = {}
    by_status_4b: dict[str, int] = {}

    for n in norms:
        fid = n["file_id"]
        d4a = json.loads((STEP4A_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d4b = json.loads((STEP4B_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        assert len(d4a["citations"]) == len(d4b["citations"]), f"Sayı uyuşmazlığı: {fid}"

        for c in d4a["citations"]:
            by_type_4a[c["atif_turu"]] = by_type_4a.get(c["atif_turu"], 0) + 1
        for c in d4b["citations"]:
            total += 1
            by_type_4b[c["atif_turu"]] = by_type_4b.get(c["atif_turu"], 0) + 1
            by_status_4b[c["resolution_status"]] = by_status_4b.get(c["resolution_status"], 0) + 1
            if (
                not c["target_is_stub"]
                and c["target_id"] not in ("UNRESOLVED", "GENERAL_NON_SPECIFIC")
                and c["target_id"] not in valid_all
            ):
                invalid_real_targets += 1
                print(f"[ERR] Halüsinasyon/geçersiz gerçek hedef: {c['id']} -> {c['target_id']}")

    print("=== ADIM 4B DOĞRULAMA & ABLATION KARŞILAŞTIRMASI ===")
    print(f"  Toplam atıf:                 {total}")
    print(f"  4A Atıf Türü Dağılımı:       {by_type_4a}")
    print(f"  4B Atıf Türü Dağılımı:       {by_type_4b}")
    print(f"  4B Çözümleme Durumu:         {by_status_4b}")
    print(f"  LLM Telemetri:               calls={metrics['calls']}, total_tokens={metrics['total_tokens']}, "
          f"reasoning={metrics['reasoning_tokens']}, wall={metrics['wall_clock_sec']}s, kredi={metrics['credits_charged']}")
    print(f"  Ablation Özeti:              {json.dumps(metrics['ablation'], ensure_ascii=False)}")
    print(f"  Geçersiz/halüsinasyon hedef: {invalid_real_targets}")

    if invalid_real_targets > 0:
        sys.exit(1)
    print("\n[OK] Adım 4B doğrulaması 0 halüsinasyon hedef ile geçti.")


if __name__ == "__main__":
    main()
