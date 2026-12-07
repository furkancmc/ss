"""Adım 4A (Deterministik Atıf & Dış Norm Stub) otomatik kalite doğrulama betiği."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP4A_DIR = ROOT_DIR / "data" / "step4a_citations"
STUB_PATH = ROOT_DIR / "data" / "step4a_stub_norms.json"


def main() -> None:
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    real_norms = {n["norm_id"] for n in norms}
    stubs = json.loads(STUB_PATH.read_text(encoding="utf-8"))
    stub_ids = {s["norm_id"] for s in stubs}

    # Tüm 16 normun geçerli düğüm havuzu
    valid_all: set[str] = set(real_norms)
    for n in norms:
        d2 = json.loads((STEP2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        for x in d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"]:
            valid_all.add(x["id"])

    # 1. Stub havuzu ile gerçek 16 norm kesişmemeli
    overlap = real_norms & stub_ids
    assert not overlap, f"Gerçek norm stub listesine sızmış: {overlap}"

    invalid_sources = 0
    invalid_real_targets = 0
    self_loops = 0
    total = 0
    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    llm_queue = 0

    for n in norms:
        d4 = json.loads((STEP4A_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        for c in d4["citations"]:
            total += 1
            by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
            by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
            if c["needs_llm_review"]:
                llm_queue += 1
            if c["source_node_id"] not in valid_all:
                invalid_sources += 1
            if c["source_node_id"] == c["target_id"]:
                self_loops += 1
            if (
                not c["target_is_stub"]
                and c["target_id"] != "UNRESOLVED"
                and c["target_id"] not in valid_all
            ):
                invalid_real_targets += 1
                print(f"[ERR] Geçersiz gerçek hedef: {c['id']} -> {c['target_id']}")

    # 2. Altın örnek kontrolleri: CBK:7 ve KANUN:5202
    dcbk = json.loads((STEP4A_DIR / "cbk_7.json").read_text(encoding="utf-8"))
    cbk_pairs = {(c["source_node_id"], c["target_id"], c["edge_type"]) for c in dcbk["citations"]}
    assert ("CBK:7:MADDE:6:FIKRA:1:BENT:F", "KANUN:3238:MADDE:10:FIKRA:2", "EXCEPTS") in cbk_pairs
    assert ("CBK:7:MADDE:8:FIKRA:1", "KANUN:657", "REFERS_TO") in cbk_pairs
    assert ("CBK:7:MADDE:8:FIKRA:2", "KHK:375:EK_MADDE:26", "REFERS_TO") in cbk_pairs
    assert ("CBK:7:MADDE:8:FIKRA:2", "KANUN:5510:MADDE:4:FIKRA:1:BENT:A", "REFERS_TO") in cbk_pairs
    assert ("CBK:7:MADDE:8:FIKRA:4", "KANUN:657:EK_MADDE:41", "REFERS_TO") in cbk_pairs

    d5202 = json.loads((STEP4A_DIR / "kanun_5202.json").read_text(encoding="utf-8"))
    m5202_targets = {c["target_id"] for c in d5202["citations"]}
    assert "KANUN:5188:MADDE:19" in m5202_targets and "KANUN:5188:MADDE:20" in m5202_targets
    assert "KANUN:5202:MADDE:6" in m5202_targets and "KANUN:5202:MADDE:9" in m5202_targets

    resolved_exact_or_stub = (
        by_status.get("RESOLVED", 0)
        + by_status.get("RESOLVED_STUB", 0)
        + by_status.get("PARTIAL_MADDE_FALLBACK", 0)
        + by_status.get("PARTIAL_FIKRA_FALLBACK", 0)
    )
    print("=== ADIM 4A DOĞRULAMA ÖZETİ ===")
    print(f"  Toplam atıf:                 {total}")
    print(f"  Benzersiz dış stub norm:     {len(stubs)}")
    print(f"  Atıf türü dağılımı:          {by_type}")
    print(f"  Çözümleme durumu:            {by_status}")
    print(
        f"  Deterministik çözümleme:     {resolved_exact_or_stub}/{total} "
        f"(%{100.0 * resolved_exact_or_stub / max(1, total):.1f})"
    )
    print(
        f"  Adım 4B LLM kuyruğu:         {llm_queue}/{total} "
        f"(%{100.0 * llm_queue / max(1, total):.1f})"
    )
    print(f"  Geçersiz kaynak / hedef / öz-döngü: {invalid_sources} / {invalid_real_targets} / {self_loops}")

    if invalid_sources or invalid_real_targets or self_loops:
        sys.exit(1)
    print("\n[OK] Adım 4A doğrulaması ve CBK:7 / 5202 altın kontrolleri geçti.")


if __name__ == "__main__":
    main()
