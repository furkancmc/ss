"""Adım R4 – 8 Yönetmelik Atıf Çıkarımı ve Seçici Çok-Sekmeli Dış Madde Zenginleştirme (Maks. 3 Sekme).

1. 8 yönetmeliğin kendi içindeki ve kanunlara giden tüm atıfları `src/step4a_citations.py`
   ile çıkarır.
2. Yönetmeliklerden çekirdek 16 normda ve önceki `external_hydration` havuzunda
   henüz bulunmayan belirli bir dış kanun/KHK maddesine atıf varsa, aynı seçici BFS
   mantığıyla (`MAX_HOPS = 3`, `visited` döngü koruması) resmi `mevzuat.gov.tr`
   PDF önbelleğini kullanarak yalnızca ilgili dış maddeleri keser (`E0 → E1 → E2 → E3`),
   onların da atıflarını çıkarır.

Çıktılar:
  - `regulations/data/step_r4_citations.json`
  - `regulations/data/step_r4_ext_hydration.json` (yeni zenginleştirilen dış maddeler + değişiklikler)
  - `regulations/data/step_r4_ext_frontier.json` (Hop bazlı yakınsama günlüğü)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.step4a_citations import build_alias_patterns, extract_citations_for_norm
from src.step2_hierarchy import parse_norm_hierarchy
from src.step3_amendments import process_norm_amendments
from external_hydration.src.e0_fetch_and_parse import (
    MADDE_TAGS,
    PARSED_DIR as EXT_PARSED_DIR,
    fetch_and_parse_norm_ids,
)
from external_hydration.src.e1_norms import extract_all_external_norms

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CORE_STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
CORE_STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
EXT_DATA_DIR = ROOT_DIR / "external_hydration" / "data"
EXT_E1_PATH = EXT_DATA_DIR / "step_e1_norms.json"
EXT_E2_PATH = EXT_DATA_DIR / "step_e2_hierarchy.json"

REG_DATA_DIR = ROOT_DIR / "regulations" / "data"
R1_PATH = REG_DATA_DIR / "step_r1_norms.json"
R2_DIR = REG_DATA_DIR / "step_r2_hierarchy"
R3_DIR = REG_DATA_DIR / "step_r3_amendments"

OUT_CITES_PATH = REG_DATA_DIR / "step_r4_citations.json"
OUT_EXT_PATH = REG_DATA_DIR / "step_r4_ext_hydration.json"
OUT_FRONTIER_PATH = REG_DATA_DIR / "step_r4_ext_frontier.json"

MAX_HOPS = 3


def load_pools() -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    set[str],
    set[str],
    dict[str, set[str]],
    dict[str, str],
    set[str],
    set[str],
]:
    core_norms = json.loads(CORE_STEP1_PATH.read_text(encoding="utf-8"))
    reg_norms = json.loads(R1_PATH.read_text(encoding="utf-8"))
    core_ids = {n["norm_id"] for n in core_norms}
    reg_ids = {n["norm_id"] for n in reg_norms}

    valid_by_norm: dict[str, set[str]] = {}
    last_fikra: dict[str, str] = {}

    for n in core_norms:
        d2 = json.loads((CORE_STEP2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        valid_by_norm[n["norm_id"]] = {n["norm_id"]} | {
            x["id"] for x in (d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"])
        }
        for f in d2["fikras"]:
            last_fikra[f["parent_id"]] = f["id"]

    for n in reg_norms:
        d2 = json.loads((R2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        valid_by_norm[n["norm_id"]] = {n["norm_id"]} | {
            x["id"] for x in (d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"])
        }
        for f in d2["fikras"]:
            last_fikra[f["parent_id"]] = f["id"]

    # Önceki external_hydration havuzundaki mevcut düğümler
    ext_e2 = json.loads(EXT_E2_PATH.read_text(encoding="utf-8"))
    existing_ext_nodes: set[str] = set()
    existing_ext_maddes: set[str] = set()
    for m in ext_e2["maddes"]:
        existing_ext_nodes.add(m["norm_id"])
        existing_ext_nodes.add(m["id"])
        existing_ext_maddes.add(m["id"])
    for f in ext_e2["fikras"]:
        existing_ext_nodes.add(f["id"])
    for b in ext_e2["bents"]:
        existing_ext_nodes.add(b["id"])

    return core_norms, reg_norms, core_ids, reg_ids, valid_by_norm, last_fikra, existing_ext_nodes, existing_ext_maddes


def slice_new_external_maddes(
    frontier: dict[str, list[str]],
    hop: int,
    e1_by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    """Hedeflenen dış maddeleri resmi PDF ayrıştırmalarından seçici olarak keser + E3 değişiklik çıkarır."""
    new_maddes: list[dict[str, Any]] = []
    new_fikras: list[dict[str, Any]] = []
    new_bents: list[dict[str, Any]] = []
    new_events: list[dict[str, Any]] = []
    new_clean: dict[str, str] = {}
    missed: list[dict[str, Any]] = []

    for nid, target_mids in sorted(frontier.items()):
        meta = e1_by_id.get(nid)
        if not meta:
            for mid in target_mids:
                missed.append({"norm_id": nid, "madde_id": mid, "hop": hop, "reason": "pdf_unavailable"})
            continue
        p0_path = EXT_PARSED_DIR / f"{meta['file_id']}.json"
        if not p0_path.exists():
            for mid in target_mids:
                missed.append({"norm_id": nid, "madde_id": mid, "hop": hop, "reason": "parsed_missing"})
            continue

        step0 = json.loads(p0_path.read_text(encoding="utf-8"))
        hdoc = parse_norm_hierarchy(meta, step0)
        m_by_id = {m["id"]: m for m in hdoc["maddes"]}

        wanted_set = set(target_mids)
        sel_maddes: list[dict[str, Any]] = []
        for mid in target_mids:
            m = m_by_id.get(mid)
            if not m:
                missed.append({"norm_id": nid, "madde_id": mid, "hop": hop, "reason": "madde_not_found_in_pdf"})
                continue
            mc = {**m, "parent_id": nid, "hydration_hop": hop, "source_layer": "external_hydrated"}
            sel_maddes.append(mc)

        if not sel_maddes:
            continue

        sel_mids = {m["id"] for m in sel_maddes}
        sel_fikras = [
            {**f, "hydration_hop": hop, "source_layer": "external_hydrated"}
            for f in hdoc["fikras"]
            if f["parent_id"] in sel_mids
        ]
        sel_fids = {f["id"] for f in sel_fikras}
        sel_bents = [
            {**b, "hydration_hop": hop, "source_layer": "external_hydrated"}
            for b in hdoc["bents"]
            if b["parent_id"] in sel_fids
        ]

        # E3: Bu seçilen maddeler için değişiklik + dipnot + temiz metin çıkar
        pseudo_hdoc = {
            "norm_id": nid,
            "file_id": meta["file_id"],
            "kisims": [],
            "bolums": [],
            "maddes": sel_maddes,
            "fikras": sel_fikras,
            "bents": sel_bents,
        }
        e3_res = process_norm_amendments(meta, step0, pseudo_hdoc)
        keep_ids = sel_mids | sel_fids | {b["id"] for b in sel_bents}
        for ev in e3_res["events"]:
            if ev["target_node_id"] in keep_ids:
                ev["id"] = ev["id"].replace("DEG:", "DEG:REXT:", 1)
                new_events.append(ev)
        for k, v in e3_res["clean_texts"].items():
            if k in keep_ids:
                new_clean[k] = v

        new_maddes.extend(sel_maddes)
        new_fikras.extend(sel_fikras)
        new_bents.extend(sel_bents)

    return new_maddes, new_fikras, new_bents, new_events, new_clean, missed


def extract_frontier_from_cites(
    citations: list[dict[str, Any]],
    closed_norm_ids: set[str],
    already_maddes: set[str],
    already_missed: set[str],
) -> dict[str, list[str]]:
    frontier: dict[str, set[str]] = {}
    for c in citations:
        tid = c.get("target_id", "")
        parts = tid.split(":")
        if len(parts) >= 4 and parts[2] in MADDE_TAGS:
            tnid = f"{parts[0]}:{parts[1]}"
            mid = ":".join(parts[:4])
            if tnid in closed_norm_ids or mid in already_maddes or mid in already_missed:
                continue
            frontier.setdefault(tnid, set()).add(mid)
    return {k: sorted(v) for k, v in sorted(frontier.items())}


def main() -> None:
    core_norms, reg_norms, core_ids, reg_ids, closed_valid_by_norm, closed_last_fikra, existing_ext_nodes, existing_ext_maddes = load_pools()
    closed_norm_ids = core_ids | reg_ids

    e1_norms = json.loads(EXT_E1_PATH.read_text(encoding="utf-8"))
    e1_by_id = {n["norm_id"]: n for n in e1_norms}
    alias_patterns = build_alias_patterns(core_norms + reg_norms + e1_norms)

    # 1) 8 yönetmelikten ilk atıf taraması (Hop 0 -> Hop 1 frontier)
    reg_citations_raw: list[dict[str, Any]] = []
    stub_registry: dict[str, dict[str, Any]] = {}
    for norm in reg_norms:
        fid = norm["file_id"]
        d2 = json.loads((R2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d3 = json.loads((R3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        res = extract_citations_for_norm(
            norm=norm,
            step2_doc=d2,
            step3_doc=d3,
            real_norms=closed_norm_ids,
            valid_nodes_by_norm=closed_valid_by_norm,
            last_fikra_by_madde=closed_last_fikra,
            alias_patterns=alias_patterns,
            stub_registry=stub_registry,
        )
        for c in res["citations"]:
            c["id"] = c["id"].replace("ATIF:", "ATIF:REG:", 1)
            reg_citations_raw.append(c)

    # 2) Yönetmeliklerden seken yeni dış maddeler için Maks. 3 Sekme BFS genişleme
    all_new_maddes: list[dict[str, Any]] = []
    all_new_fikras: list[dict[str, Any]] = []
    all_new_bents: list[dict[str, Any]] = []
    all_new_events: list[dict[str, Any]] = []
    all_new_clean: dict[str, str] = {}
    all_missed: list[dict[str, Any]] = []
    frontier_log: list[dict[str, Any]] = []

    already_maddes = set(existing_ext_maddes)
    already_missed: set[str] = set()
    probe_source_cites = reg_citations_raw

    for hop in range(1, MAX_HOPS + 1):
        frontier = extract_frontier_from_cites(
            probe_source_cites, closed_norm_ids, already_maddes, already_missed
        )
        req_m_cnt = sum(len(v) for v in frontier.values())
        print(
            f"\n=== YÖNETMELİK HOP {hop} ===\n"
            f"  İstenen yeni dış madde={req_m_cnt} ({len(frontier)} dış mevzuattan)",
            flush=True,
        )
        hop_entry: dict[str, Any] = {
            "hop": hop,
            "requested_maddes": req_m_cnt,
            "requested_norms": len(frontier),
        }
        if req_m_cnt == 0:
            hop_entry["status"] = "converged_empty"
            frontier_log.append(hop_entry)
            print("  Yeni dış madde kalmadı -> doğal yakınsama tamamlandı!")
            break

        fetch_and_parse_norm_ids(list(frontier.keys()))
        extract_all_external_norms()
        e1_norms = json.loads(EXT_E1_PATH.read_text(encoding="utf-8"))
        e1_by_id = {n["norm_id"]: n for n in e1_norms}
        alias_patterns = build_alias_patterns(core_norms + reg_norms + e1_norms)

        nm, nf, nb, nev, ncl, nmiss = slice_new_external_maddes(frontier, hop, e1_by_id)
        all_new_maddes.extend(nm)
        all_new_fikras.extend(nf)
        all_new_bents.extend(nb)
        all_new_events.extend(nev)
        all_new_clean.update(ncl)
        all_missed.extend(nmiss)

        for m in nm:
            already_maddes.add(m["id"])
        for x in nmiss:
            already_missed.add(x["madde_id"])

        hop_entry["newly_hydrated_maddes"] = len(nm)
        hop_entry["missed_this_hop"] = len(nmiss)
        hop_entry["status"] = "expanded" if nm else "no_new_pdf"
        frontier_log.append(hop_entry)
        print(
            f"  [HOP {hop} BİTTİ] Yeni kesilen madde={len(nm)} | Kaçırılan={len(nmiss)} | "
            f"Toplam yeni dış madde={len(all_new_maddes)}",
            flush=True,
        )
        if not nm or hop == MAX_HOPS:
            break

        # Bir sonraki hop için sadece bu hop'ta yeni kesilen maddelerin atıflarını tara
        m_by_n: dict[str, list[dict[str, Any]]] = {}
        f_by_n: dict[str, list[dict[str, Any]]] = {}
        b_by_n: dict[str, list[dict[str, Any]]] = {}
        for m in nm:
            m_by_n.setdefault(m["norm_id"], []).append(m)
        for f in nf:
            f_by_n.setdefault(f["norm_id"], []).append(f)
        for b in nb:
            b_by_n.setdefault(b["norm_id"], []).append(b)

        next_probe: list[dict[str, Any]] = []
        dummy_stubs: dict[str, dict[str, Any]] = {}
        for nid in sorted(m_by_n.keys()):
            meta = e1_by_id.get(nid)
            if not meta:
                continue
            r = extract_citations_for_norm(
                norm=meta,
                step2_doc={"norm_id": nid, "maddes": m_by_n[nid], "fikras": f_by_n.get(nid, []), "bents": b_by_n.get(nid, [])},
                step3_doc={"clean_texts": all_new_clean},
                real_norms=closed_norm_ids,
                valid_nodes_by_norm=closed_valid_by_norm,
                last_fikra_by_madde=closed_last_fikra,
                alias_patterns=alias_patterns,
                stub_registry=dummy_stubs,
            )
            next_probe.extend(r["citations"])
        probe_source_cites = next_probe

    # 3) Final atıf geçişi: 8 yönetmelik + yeni kesilen tüm dış maddeler üzerinden kesin atıf listesi
    hydrated_valid_nodes = set(existing_ext_nodes)
    for m in all_new_maddes:
        hydrated_valid_nodes.add(m["norm_id"])
        hydrated_valid_nodes.add(m["id"])
    for f in all_new_fikras:
        hydrated_valid_nodes.add(f["id"])
    for b in all_new_bents:
        hydrated_valid_nodes.add(b["id"])

    final_citations: list[dict[str, Any]] = []
    final_stubs: dict[str, dict[str, Any]] = {}

    def upgrade_citation(c: dict[str, Any]) -> dict[str, Any]:
        tid = c["target_id"]
        if c["target_is_stub"] and tid in hydrated_valid_nodes:
            c["target_is_stub"] = False
            c["resolution_status"] = "RESOLVED_HYDRATED"
        elif c["target_is_stub"] and tid not in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
            parts = tid.split(":")
            if len(parts) > 4:
                mid = ":".join(parts[:4])
                if mid in hydrated_valid_nodes:
                    c["target_id"] = mid
                    c["target_is_stub"] = False
                    c["resolution_status"] = "PARTIAL_HYDRATED_MADDE"
        return c

    # 3A) 8 yönetmelik atıfları
    for norm in reg_norms:
        fid = norm["file_id"]
        d2 = json.loads((R2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d3 = json.loads((R3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        res = extract_citations_for_norm(
            norm=norm,
            step2_doc=d2,
            step3_doc=d3,
            real_norms=closed_norm_ids,
            valid_nodes_by_norm=closed_valid_by_norm,
            last_fikra_by_madde=closed_last_fikra,
            alias_patterns=alias_patterns,
            stub_registry=final_stubs,
        )
        for c in res["citations"]:
            c["id"] = c["id"].replace("ATIF:", "ATIF:REG:", 1)
            final_citations.append(upgrade_citation(c))

    # 3B) Yeni kesilen dış maddelerin atıfları
    nm_by_n: dict[str, list[dict[str, Any]]] = {}
    nf_by_n: dict[str, list[dict[str, Any]]] = {}
    nb_by_n: dict[str, list[dict[str, Any]]] = {}
    for m in all_new_maddes:
        nm_by_n.setdefault(m["norm_id"], []).append(m)
    for f in all_new_fikras:
        nf_by_n.setdefault(f["norm_id"], []).append(f)
    for b in all_new_bents:
        nb_by_n.setdefault(b["norm_id"], []).append(b)

    for nid in sorted(nm_by_n.keys()):
        meta = e1_by_id.get(nid)
        if not meta:
            continue
        res = extract_citations_for_norm(
            norm=meta,
            step2_doc={"norm_id": nid, "maddes": nm_by_n[nid], "fikras": nf_by_n.get(nid, []), "bents": nb_by_n.get(nid, [])},
            step3_doc={"clean_texts": all_new_clean},
            real_norms=closed_norm_ids,
            valid_nodes_by_norm=closed_valid_by_norm,
            last_fikra_by_madde=closed_last_fikra,
            alias_patterns=alias_patterns,
            stub_registry=final_stubs,
        )
        for c in res["citations"]:
            c["id"] = c["id"].replace("ATIF:", "ATIF:REXT:", 1)
            final_citations.append(upgrade_citation(c))

    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    needs_llm = 0
    for c in final_citations:
        by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
        by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
        if c["needs_llm_review"]:
            needs_llm += 1

    new_ext_norm_ids = sorted({m["norm_id"] for m in all_new_maddes})
    ext_doc = {
        "stats": {
            "new_hydrated_norms": len(new_ext_norm_ids),
            "new_hydrated_maddes": len(all_new_maddes),
            "new_hydrated_fikras": len(all_new_fikras),
            "new_hydrated_bents": len(all_new_bents),
            "new_amendment_events": len(all_new_events),
            "missed_targets": len(all_missed),
        },
        "norms": [e1_by_id[nid] for nid in new_ext_norm_ids if nid in e1_by_id],
        "maddes": all_new_maddes,
        "fikras": all_new_fikras,
        "bents": all_new_bents,
        "events": all_new_events,
        "clean_texts": all_new_clean,
        "missing_targets": all_missed,
    }
    OUT_EXT_PATH.write_text(json.dumps(ext_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_FRONTIER_PATH.write_text(json.dumps(frontier_log, ensure_ascii=False, indent=2), encoding="utf-8")

    cites_doc = {
        "stats": {
            "total_citations": len(final_citations),
            "reg_citations": sum(1 for c in final_citations if c["id"].startswith("ATIF:REG:")),
            "rext_citations": sum(1 for c in final_citations if c["id"].startswith("ATIF:REXT:")),
            "needs_llm_review": needs_llm,
            "by_status": by_status,
            "by_type": by_type,
        },
        "citations": final_citations,
    }
    OUT_CITES_PATH.write_text(json.dumps(cites_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== ADIM R4 ÖZETİ ===")
    print("Atıflar:", json.dumps(cites_doc["stats"], ensure_ascii=False, indent=2))
    print("Yeni Dış Maddeler:", json.dumps(ext_doc["stats"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
