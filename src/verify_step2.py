"""Adım 2 (Hiyerarşi ve Kanonik ID) otomatik kalite ve tutarlılık doğrulama betiği."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"


def main() -> None:
    norms = {
        n["norm_id"]: n for n in json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    }
    files = sorted(p for p in STEP2_DIR.glob("*.json") if not p.name.startswith("_"))
    assert len(files) == 16, f"Beklenen 16 dosya, bulunan: {len(files)}"

    total_errors = 0
    total_collisions = 0
    total_empty_active = 0
    total_orphans = 0

    for path in files:
        d = json.loads(path.read_text(encoding="utf-8"))
        norm_id = d["norm_id"]
        st = d["stats"]

        all_nodes = (
            d["kisims"] + d["bolums"] + d["maddes"] + d["fikras"] + d["bents"]
        )
        all_ids = {norm_id} | {n["id"] for n in all_nodes}

        # 1. Benzersizlik kontrolü
        id_list = [n["id"] for n in all_nodes]
        dup_ids = len(id_list) - len(set(id_list))

        # 2. Yetim düğüm kontrolü (her parent_id geçerli bir üst düğüm olmalı)
        orphans = [n["id"] for n in all_nodes if n["parent_id"] not in all_ids]

        # 3. YURURLUKTE olup metni boş olan madde/fıkra/bent kontrolü
        # (Not: sadece bentlerden oluşan zımni fıkralar metin="" olabilir, onları ayır)
        fikra_has_bents = {b["parent_id"] for b in d["bents"]}
        empty_active = []
        for m in d["maddes"]:
            if m["durum"] == "YURURLUKTE" and not m["metin"].strip():
                empty_active.append(m["id"])
        for f in d["fikras"]:
            if (
                f["durum"] == "YURURLUKTE"
                and not f["metin"].strip()
                and f["id"] not in fikra_has_bents
            ):
                empty_active.append(f["id"])
        for b in d["bents"]:
            if b["durum"] == "YURURLUKTE" and not b["metin"].strip():
                empty_active.append(b["id"])

        coll = st["id_collisions"]
        total_collisions += coll
        total_empty_active += len(empty_active)
        total_orphans += len(orphans)

        if dup_ids or orphans or empty_active or coll:
            print(
                f"[CHECK] {norm_id:11} | dup={dup_ids} orphans={len(orphans)} "
                f"empty_active={len(empty_active)} coll={coll} samples={st.get('collision_samples', [])}"
            )
            if empty_active:
                print(f"        empty_active samples: {empty_active[:5]}")
            if orphans:
                print(f"        orphan samples: {orphans[:5]}")
            if dup_ids or orphans:
                total_errors += 1

    # 4. Altın örnek kontrolleri: 5202 (15 ana + 1 geçici = 16) ve CBK:7 (14 ana)
    d5202 = json.loads((STEP2_DIR / "kanun_5202.json").read_text(encoding="utf-8"))
    m5202_ids = [m["id"] for m in d5202["maddes"]]
    expected_5202 = [f"KANUN:5202:MADDE:{i}" for i in range(1, 16)] + [
        "KANUN:5202:GECICI_MADDE:1"
    ]
    assert set(expected_5202).issubset(set(m5202_ids)), (
        f"5202 eksik maddeler: {set(expected_5202) - set(m5202_ids)}"
    )
    print(f"\n[OK] KANUN:5202 doğrulandı: {len(m5202_ids)} madde (15 Ana + 1 Geçici), "
          f"{len(d5202['fikras'])} fıkra, {len(d5202['bents'])} bent")

    dcbk = json.loads((STEP2_DIR / "cbk_7.json").read_text(encoding="utf-8"))
    mcbk_ids = [m["id"] for m in dcbk["maddes"]]
    expected_cbk = [f"CBK:7:MADDE:{i}" for i in range(1, 15)]
    assert mcbk_ids == expected_cbk, f"CBK:7 uyuşmazlık: {mcbk_ids}"
    print(f"[OK] CBK:7 doğrulandı: {len(mcbk_ids)} madde (MADDE 1..14), "
          f"{len(dcbk['fikras'])} fıkra, {len(dcbk['bents'])} bent")

    print(
        f"\n=== ÖZET ===\n"
        f"  Yapısal hata (dup/orphan): {total_errors}\n"
        f"  Yetim düğüm:               {total_orphans}\n"
        f"  Boş yürürlükte düğüm:      {total_empty_active}\n"
        f"  Kanonik ID çakışması:      {total_collisions}"
    )
    if total_errors > 0 or total_collisions > 0 or total_empty_active > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
