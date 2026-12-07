"""Adım E4 – Seçici Çok-Sekmeli Atıf Çıkarımı ve BFS Genişleme (Hop 1 -> Hop 2 -> Hop 3).

Zenginleştirilen dış maddelerin içinden `src/step4a_citations.py` ile atıfları
çıkarır. Bu maddeler başka bir dış kanunun (veya aynı dış kanunun) belirli bir
maddesine atıf yapıyorsa, o maddeleri otomatik olarak Hop-2 ve Hop-3 kuyruğuna
alıp `E0 → E1 → E2 → E3` hattından geçirir.

Güvenlik kuralları:
  - `visited_madde_ids` ile döngü engelleme (hiçbir madde iki kez işlenmez),
  - `MAX_HOPS = 3` derinlik sınırı (veya yeni kuyruk 0 olunca erken durma),
  - Norm düzeyinde genel atıflarda koca kanun değil, yalnızca spesifik madde
    adresi belli olanlar seçici olarak kesilir.

Çıktılar:
  - `external_hydration/data/frontier_log.json` (Hop bazlı yakınsama raporu)
  - `external_hydration/data/step_e4_citations.json`
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.step4a_citations import (
    build_alias_patterns,
    extract_citations_for_norm,
)
from external_hydration.src.e0_fetch_and_parse import (
    MADDE_TAGS,
    fetch_and_parse_norm_ids,
)
from external_hydration.src.e1_norms import extract_all_external_norms
from external_hydration.src.e2_selective_slice import slice_targets
from external_hydration.src.e3_amendments import run_e3_amendments

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CORE_STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
CORE_STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"

DATA_DIR = ROOT_DIR / "external_hydration" / "data"
E1_PATH = DATA_DIR / "step_e1_norms.json"
E2_PATH = DATA_DIR / "step_e2_hierarchy.json"
E3_PATH = DATA_DIR / "step_e3_amendments.json"
E4_OUT_PATH = DATA_DIR / "step_e4_citations.json"
FRONTIER_LOG_PATH = DATA_DIR / "frontier_log.json"

MAX_HOPS = 3


def load_core_valid_pool() -> tuple[list[dict[str, Any]], set[str], dict[str, set[str]], dict[str, str]]:
    core_norms = json.loads(CORE_STEP1_PATH.read_text(encoding="utf-8"))
    core_ids = {n["norm_id"] for n in core_norms}
    valid_by_norm: dict[str, set[str]] = {}
    last_fikra: dict[str, str] = {}

    for n in core_norms:
        d2 = json.loads((CORE_STEP2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        vset = {n["norm_id"]} | {
            x["id"] for x in (d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"])
        }
        valid_by_norm[n["norm_id"]] = vset
        for f in d2["fikras"]:
            last_fikra[f["parent_id"]] = f["id"]
    return core_norms, core_ids, valid_by_norm, last_fikra


def run_citations_over_hydrated(
    core_norms: list[dict[str, Any]],
    core_ids: set[str],
    core_valid_by_norm: dict[str, set[str]],
    core_last_fikra: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Mevcut step_e2_hierarchy + step_e3_amendments üzerindeki tüm maddelerden atıf çıkarır."""
    e1_norms = json.loads(E1_PATH.read_text(encoding="utf-8"))
    e1_by_id = {n["norm_id"]: n for n in e1_norms}
    e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))
    e3 = json.loads(E3_PATH.read_text(encoding="utf-8"))
    clean_texts = e3["clean_texts"]

    hydrated_valid_nodes: set[str] = set()
    hydrated_norm_ids: set[str] = set()

    for m in e2["maddes"]:
        hydrated_norm_ids.add(m["norm_id"])
        hydrated_valid_nodes.add(m["norm_id"])
        hydrated_valid_nodes.add(m["id"])
    for f in e2["fikras"]:
        hydrated_valid_nodes.add(f["id"])
    for b in e2["bents"]:
        hydrated_valid_nodes.add(b["id"])

    alias_patterns = build_alias_patterns(core_norms + e1_norms)

    # E2 düğümlerini norm bazında grupla
    maddes_by_norm: dict[str, list[dict[str, Any]]] = {}
    fikras_by_norm: dict[str, list[dict[str, Any]]] = {}
    bents_by_norm: dict[str, list[dict[str, Any]]] = {}
    for m in e2["maddes"]:
        maddes_by_norm.setdefault(m["norm_id"], []).append(m)
    for f in e2["fikras"]:
        fikras_by_norm.setdefault(f["norm_id"], []).append(f)
    for b in e2["bents"]:
        bents_by_norm.setdefault(b["norm_id"], []).append(b)

    all_citations: list[dict[str, Any]] = []
    stub_registry: dict[str, dict[str, Any]] = {}

    for nid in sorted(hydrated_norm_ids):
        norm = e1_by_id.get(nid)
        if not norm:
            continue
        pseudo_step2 = {
            "norm_id": nid,
            "maddes": maddes_by_norm.get(nid, []),
            "fikras": fikras_by_norm.get(nid, []),
            "bents": bents_by_norm.get(nid, []),
        }
        pseudo_step3 = {"clean_texts": clean_texts}
        # Yalnızca 16 tam ana normu kapalı havuz (real_norms=core_ids) olarak ver;
        # kısmi zenginleştirilmiş dış normların kesilmemiş maddeleri kesin stub madde ID'sini korusun!
        res = extract_citations_for_norm(
            norm=norm,
            step2_doc=pseudo_step2,
            step3_doc=pseudo_step3,
            real_norms=core_ids,
            valid_nodes_by_norm=core_valid_by_norm,
            last_fikra_by_madde=core_last_fikra,
            alias_patterns=alias_patterns,
            stub_registry=stub_registry,
        )
        # Çakışma olmasın diye ID'ye EXT önekini ekle; hedef zaten zenginleştirilmiş havuzdaysa içe yükselt
        for c in res["citations"]:
            c["id"] = c["id"].replace("ATIF:", "ATIF:EXT:", 1)
            tid = c["target_id"]
            if c["target_is_stub"] and tid in hydrated_valid_nodes:
                c["target_is_stub"] = False
                c["resolution_status"] = "RESOLVED_HYDRATED"
            elif c["target_is_stub"] and tid not in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
                # Hedef fıkra/bent kesilmiş bir maddenin altındaysa (ör. numarasız fıkra farkı), maddeye düşür
                parts = tid.split(":")
                if len(parts) > 4:
                    madde_id = ":".join(parts[:4])
                    if madde_id in hydrated_valid_nodes:
                        c["target_id"] = madde_id
                        c["target_is_stub"] = False
                        c["resolution_status"] = "PARTIAL_HYDRATED_MADDE"
            all_citations.append(c)

    return all_citations, stub_registry


def extract_new_madde_frontier(
    citations: list[dict[str, Any]],
    core_ids: set[str],
    already_hydrated_maddes: set[str],
    already_missed_maddes: set[str],
) -> dict[str, list[str]]:
    """Atıflardan henüz çekilmemiş yeni spesifik madde hedeflerini toplar."""
    frontier: dict[str, set[str]] = {}
    for c in citations:
        # 1) Dış stub madde hedefleri (target_is_stub == True)
        # 2) Zenginleştirilmiş dış normun henüz kesilmemiş başka bir maddesi (PARTIAL_NORM_FALLBACK ile
        #    normalde norma düşmüş olabilir — bu yüzden raw_match'i değil doğrudan yeni hedef maddeyi yakala!)
        tid = c.get("target_id", "")
        parts = tid.split(":")
        if len(parts) >= 4 and parts[2] in MADDE_TAGS:
            tnid = f"{parts[0]}:{parts[1]}"
            mid = ":".join(parts[:4])
            if tnid in core_ids:
                continue
            if mid in already_hydrated_maddes or mid in already_missed_maddes:
                continue
            frontier.setdefault(tnid, set()).add(mid)
    return {k: sorted(v) for k, v in sorted(frontier.items())}


def main() -> None:
    import sys
    final_only = "--final-only" in sys.argv
    core_norms, core_ids, core_valid_by_norm, core_last_fikra = load_core_valid_pool()
    frontier_log: list[dict[str, Any]] = (
        json.loads(FRONTIER_LOG_PATH.read_text(encoding="utf-8"))
        if final_only and FRONTIER_LOG_PATH.exists()
        else []
    )

    for hop in ([] if final_only else range(1, MAX_HOPS)):
        e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))
        already_maddes = {m["id"] for m in e2["maddes"]}
        already_missed = {x["madde_id"] for x in e2.get("missing_targets", [])}

        citations, _ = run_citations_over_hydrated(
            core_norms, core_ids, core_valid_by_norm, core_last_fikra
        )
        # Ayrıca "zenginleştirilmiş bir dış normun başka bir maddesine" yapılan iç atıflar
        # real_and_hydrated_norms içinde olup henüz slice edilmediği için PARTIAL_NORM_FALLBACK'e
        # düşmüş olabilir; bu yüzden onları da raw_match'ten değil sadece henüz slice edilmemiş
        # dış normlardan (core_ids dışından) ayrı bir geçişle yakalamak için real_norms=core_ids
        # kullanarak temiz frontier çıkaralım!
        e1_norms = json.loads(E1_PATH.read_text(encoding="utf-8"))
        e1_by_id = {n["norm_id"]: n for n in e1_norms}
        e3 = json.loads(E3_PATH.read_text(encoding="utf-8"))
        clean_texts = e3["clean_texts"]
        alias_patterns = build_alias_patterns(core_norms + e1_norms)

        maddes_by_norm: dict[str, list[dict[str, Any]]] = {}
        fikras_by_norm: dict[str, list[dict[str, Any]]] = {}
        bents_by_norm: dict[str, list[dict[str, Any]]] = {}
        for m in e2["maddes"]:
            maddes_by_norm.setdefault(m["norm_id"], []).append(m)
        for f in e2["fikras"]:
            fikras_by_norm.setdefault(f["norm_id"], []).append(f)
        for b in e2["bents"]:
            bents_by_norm.setdefault(b["norm_id"], []).append(b)

        probe_cites: list[dict[str, Any]] = []
        dummy_stubs: dict[str, dict[str, Any]] = {}
        for nid in sorted(maddes_by_norm.keys()):
            norm = e1_by_id.get(nid)
            if not norm:
                continue
            r = extract_citations_for_norm(
                norm=norm,
                step2_doc={
                    "norm_id": nid,
                    "maddes": maddes_by_norm.get(nid, []),
                    "fikras": fikras_by_norm.get(nid, []),
                    "bents": bents_by_norm.get(nid, []),
                },
                step3_doc={"clean_texts": clean_texts},
                real_norms=core_ids,
                valid_nodes_by_norm=core_valid_by_norm,
                last_fikra_by_madde=core_last_fikra,
                alias_patterns=alias_patterns,
                stub_registry=dummy_stubs,
            )
            probe_cites.extend(r["citations"])

        next_frontier = extract_new_madde_frontier(
            probe_cites, core_ids, already_maddes, already_missed
        )
        next_m_cnt = sum(len(v) for v in next_frontier.values())
        print(
            f"\n=== HOP {hop} -> HOP {hop+1} GENİŞLEME ===\n"
            f"  Mevcut zenginleştirilmiş madde={len(already_maddes)} | "
            f"Bulunan yeni spesifik madde={next_m_cnt} ({len(next_frontier)} dış mevzuattan)",
            flush=True,
        )

        hop_entry: dict[str, Any] = {
            "from_hop": hop,
            "to_hop": hop + 1,
            "hydrated_maddes_before": len(already_maddes),
            "new_frontier_maddes": next_m_cnt,
            "new_frontier_norms": len(next_frontier),
        }

        if next_m_cnt == 0:
            hop_entry["status"] = "converged_empty"
            frontier_log.append(hop_entry)
            print("  Yeni dış madde kalmadı -> doğal yakınsama tamamlandı!")
            break

        # 1) Yeni dış normların PDF'lerini indir + ayrıştır (zaten inmiş olanlar önbellekten geçer)
        fetch_and_parse_norm_ids(list(next_frontier.keys()))
        # 2) Yeni dış normların künyelerini güncelle
        extract_all_external_norms()
        # 3) Sadece yeni hedef maddeleri seçici olarak kes (hop = hop + 1)
        e2_new = slice_targets(next_frontier, hop=hop + 1, existing_data=e2)
        # 4) Değişiklik + dipnot + clean_texts güncelle
        run_e3_amendments()

        hop_entry["newly_hydrated_maddes"] = e2_new["stats"]["last_hop_new_maddes"]
        hop_entry["missed_this_hop"] = e2_new["stats"]["last_hop_missed"]
        hop_entry["hydrated_maddes_after"] = e2_new["stats"]["madde_count"]
        hop_entry["status"] = "expanded"
        frontier_log.append(hop_entry)
        print(
            f"  [HOP {hop+1} BİTTİ] Yeni kesilen madde={e2_new['stats']['last_hop_new_maddes']} | "
            f"Toplam zenginleştirilmiş madde={e2_new['stats']['madde_count']}",
            flush=True,
        )
        if e2_new["stats"]["last_hop_new_maddes"] == 0:
            print("  Yeni madde indirilemedi -> yakınsama durduruldu.")
            break

    # Final atıf geçişi: tüm zenginleştirilmiş (Hop 1 + Hop 2 + Hop 3) maddeler üzerinden kesin atıf listesi
    final_citations, final_stubs = run_citations_over_hydrated(
        core_norms, core_ids, core_valid_by_norm, core_last_fikra
    )
    e2_final = json.loads(E2_PATH.read_text(encoding="utf-8"))

    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    needs_llm = 0
    for c in final_citations:
        by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
        by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
        if c["needs_llm_review"]:
            needs_llm += 1

    e4_out = {
        "stats": {
            "max_hops": MAX_HOPS,
            "final_hydrated_norms": e2_final["stats"]["hydrated_norms"],
            "final_hydrated_maddes": e2_final["stats"]["madde_count"],
            "final_hydrated_fikras": e2_final["stats"]["fikra_count"],
            "final_hydrated_bents": e2_final["stats"]["bent_count"],
            "total_citations": len(final_citations),
            "needs_llm_review": needs_llm,
            "by_status": by_status,
            "by_type": by_type,
        },
        "citations": final_citations,
        "new_stub_norms": [
            {**s, "cited_by_norms": sorted(s["cited_by_norms"])}
            for s in sorted(final_stubs.values(), key=lambda x: (-x["citation_count"], x["norm_id"]))
        ],
    }
    E4_OUT_PATH.write_text(json.dumps(e4_out, ensure_ascii=False, indent=2), encoding="utf-8")
    FRONTIER_LOG_PATH.write_text(
        json.dumps(frontier_log, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n=== ADIM E4 (ÇOK-SEKMELİ GENİŞLEME) ÖZETİ ===")
    print(json.dumps(e4_out["stats"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
