"""Adım 3 (Dipnot & Değişiklik Metadata) otomatik kalite ve tutarlılık doğrulama betiği."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP3_DIR = ROOT_DIR / "data" / "step3_amendments"


def main() -> None:
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    assert len(norms) == 16

    invalid_targets = 0
    broken_aym = 0
    total_events = 0
    amendment_events = 0
    amendment_resolved = 0
    fn_total = 0
    fn_matched = 0
    by_action: dict[str, int] = {}

    for n in norms:
        fid = n["file_id"]
        d2 = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d3 = json.loads((STEP3_DIR / f"{fid}.json").read_text(encoding="utf-8"))

        valid_ids = {n["norm_id"]} | {
            x["id"]
            for x in (
                d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"]
            )
        }

        for e in d3["events"]:
            total_events += 1
            act = e["islem_turu"]
            by_action[act] = by_action.get(act, 0) + 1

            if e["target_node_id"] not in valid_ids:
                invalid_targets += 1
                print(f"[ERR] Geçersiz hedef düğüm: {e['id']} -> {e['target_node_id']}")

            # AYM kararının E. ve K. parçalarının bölünüp bölünmediğini kontrol et
            raw = e.get("raw_text", "")
            if raw.lstrip().startswith(("K.:", "K. :")) and "E." not in raw:
                broken_aym += 1
                print(f"[ERR] Bölünmüş AYM kararı: {e['id']} -> {raw[:80]}")

            if act != "ACIKLAMA":
                amendment_events += 1
                if e.get("degistiren_norm_id"):
                    amendment_resolved += 1

            if e["source_channel"] == "footnote":
                fn_total += 1
                if e.get("match_method") != "norm_fallback":
                    fn_matched += 1

    res_pct = 100.0 * amendment_resolved / max(1, amendment_events)
    fn_pct = 100.0 * fn_matched / max(1, fn_total)

    print("=== ADIM 3 DOĞRULAMA ÖZETİ ===")
    print(f"  Toplam olay sayısı:                {total_events}")
    print(f"  İşlem dağılımı:                    {by_action}")
    print(f"  Değiştiren çözümlenme (ACIKLAMA hariç): {amendment_resolved}/{amendment_events} (%{res_pct:.1f})")
    print(f"  Dipnot özgül düğüme eşleşme:       {fn_matched}/{fn_total} (%{fn_pct:.1f})")
    print(f"  Geçersiz hedef düğüm:              {invalid_targets}")
    print(f"  Bölünmüş AYM E./K. hatası:         {broken_aym}")

    if invalid_targets > 0 or broken_aym > 0:
        sys.exit(1)
    print("\n[OK] Adım 3 doğrulaması başarıyla geçti.")


if __name__ == "__main__":
    main()
