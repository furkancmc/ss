"""Adım E2 – Dış Mevzuatlardan Yalnızca Hedef Maddelerin Seçici Kesimi (Selective Slice).

Tüm 200-1000 maddelik dış kanunları grafa basmak yerine, `src/step2_hierarchy.py`
motoruyla ayrıştırıp **yalnızca hedeflenen spesifik maddeleri** (+ onların tüm
alt `Fikra` ve `Bent` düğümlerini) seçici olarak keser.

`slice_targets(targets_by_norm, hop)` fonksiyonu Hop-2 ve Hop-3'te de kullanılır.

Çıktı: `external_hydration/data/step_e2_hierarchy.json`
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.step2_hierarchy import parse_norm_hierarchy

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "external_hydration" / "data"
PARSED_DIR = DATA_DIR / "step_e0_parsed"
E1_PATH = DATA_DIR / "step_e1_norms.json"
HOP1_TARGETS_PATH = DATA_DIR / "hop1_targets.json"
OUT_PATH = DATA_DIR / "step_e2_hierarchy.json"


def slice_targets(
    targets_by_norm: dict[str, list[str]],
    hop: int = 1,
    existing_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verilen {norm_id: [madde_id, ...]} hedeflerini ayrıştırıp seçici olarak keser."""
    norms_list = json.loads(E1_PATH.read_text(encoding="utf-8"))
    norm_by_id = {n["norm_id"]: n for n in norms_list}

    if existing_data is not None:
        maddes_map: dict[str, dict[str, Any]] = {m["id"]: m for m in existing_data["maddes"]}
        fikras_map: dict[str, dict[str, Any]] = {f["id"]: f for f in existing_data["fikras"]}
        bents_map: dict[str, dict[str, Any]] = {b["id"]: b for b in existing_data["bents"]}
        missing_targets: list[dict[str, Any]] = list(existing_data.get("missing_targets", []))
    else:
        maddes_map, fikras_map, bents_map = {}, {}, {}
        missing_targets = []

    new_maddes = 0
    new_fikras = 0
    new_bents = 0
    missed_this_hop = 0

    for nid, target_mids in sorted(targets_by_norm.items()):
        # Zaten kesilmiş hedefleri filtrele
        pending_mids = [mid for mid in target_mids if mid not in maddes_map]
        if not pending_mids:
            continue

        norm = norm_by_id.get(nid)
        if not norm:
            for mid in pending_mids:
                missing_targets.append({"madde_id": mid, "norm_id": nid, "hop": hop, "reason": "pdf_unavailable"})
                missed_this_hop += 1
            continue

        step0_path = PARSED_DIR / f"{norm['file_id']}.json"
        if not step0_path.exists():
            for mid in pending_mids:
                missing_targets.append({"madde_id": mid, "norm_id": nid, "hop": hop, "reason": "step0_missing"})
                missed_this_hop += 1
            continue

        step0_doc = json.loads(step0_path.read_text(encoding="utf-8"))
        full_tree = parse_norm_hierarchy(norm, step0_doc)

        m_by_id = {m["id"]: m for m in full_tree["maddes"]}
        f_by_parent: dict[str, list[dict[str, Any]]] = {}
        for f in full_tree["fikras"]:
            f_by_parent.setdefault(f["parent_id"], []).append(f)
        b_by_parent: dict[str, list[dict[str, Any]]] = {}
        for b in full_tree["bents"]:
            b_by_parent.setdefault(b["parent_id"], []).append(b)

        for target_mid in pending_mids:
            m = m_by_id.get(target_mid)
            if m is None:
                missing_targets.append({"madde_id": target_mid, "norm_id": nid, "hop": hop, "reason": "madde_not_found_in_pdf"})
                missed_this_hop += 1
                continue

            # Seçici olarak maddeyi doğrudan üst Norm'una bağla (kısım/bölüm kalabalığı yok!)
            m_copy = dict(m)
            m_copy["parent_id"] = nid
            m_copy["hydration_hop"] = hop
            m_copy["source_layer"] = "external_hydrated"
            m_copy["source_url"] = norm.get("source_url")
            maddes_map[m_copy["id"]] = m_copy
            new_maddes += 1

            for f in f_by_parent.get(m_copy["id"], []):
                f_copy = dict(f)
                f_copy["hydration_hop"] = hop
                f_copy["source_layer"] = "external_hydrated"
                fikras_map[f_copy["id"]] = f_copy
                new_fikras += 1
                for b in b_by_parent.get(f_copy["id"], []):
                    b_copy = dict(b)
                    b_copy["hydration_hop"] = hop
                    b_copy["source_layer"] = "external_hydrated"
                    bents_map[b_copy["id"]] = b_copy
                    new_bents += 1

    hydrated_norm_ids = sorted({m["norm_id"] for m in maddes_map.values()})
    result = {
        "stats": {
            "hydrated_norms": len(hydrated_norm_ids),
            "madde_count": len(maddes_map),
            "fikra_count": len(fikras_map),
            "bent_count": len(bents_map),
            "missing_targets_count": len(missing_targets),
            "last_hop": hop,
            "last_hop_new_maddes": new_maddes,
            "last_hop_missed": missed_this_hop,
        },
        "hydrated_norm_ids": hydrated_norm_ids,
        "maddes": sorted(maddes_map.values(), key=lambda x: x["id"]),
        "fikras": sorted(fikras_map.values(), key=lambda x: x["id"]),
        "bents": sorted(bents_map.values(), key=lambda x: x["id"]),
        "missing_targets": missing_targets,
    }
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    targets = json.loads(HOP1_TARGETS_PATH.read_text(encoding="utf-8"))
    res = slice_targets(targets, hop=1)
    st = res["stats"]
    by_reason: dict[str, int] = {}
    for mt in res["missing_targets"]:
        by_reason[mt["reason"]] = by_reason.get(mt["reason"], 0) + 1
    print(
        f"[E2 ÖZET - Hop 1] Zenginleştirilen dış norm={st['hydrated_norms']} | "
        f"Madde={st['madde_count']} | Fıkra={st['fikra_count']} | Bent={st['bent_count']} | "
        f"Bulunamayan={st['missing_targets_count']} ({by_reason})"
    )


if __name__ == "__main__":
    main()
