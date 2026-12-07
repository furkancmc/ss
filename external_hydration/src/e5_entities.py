"""Adım E5 – Zenginleştirilmiş Dış Maddeler Üzerinde Kurum, Kavram ve Deontik Görev/Yetki Çıkarımı.

Ana hattaki `src/step5_entities.py` ile birebir aynı 34 kanonik kurum sözlüğünü,
aynı deontik kalıpları (`YETKI`, `YUKUMLULUK`, `YASAK`) ve ana 16 mevzuattan
çıkarılmış 120 kanuni kavramı (`data/step5_entities/kavramlar.json`) kullanarak
zenginleştirilmiş dış maddeler üzerinde `ASSIGNS`, `DEFINES` ve `MENTIONS`
kenarlarını çıkarır.

Çıktı:
  - `external_hydration/data/step_e5_entities.json`
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.step5_entities import (
    CANONICAL_INSTITUTIONS,
    DEONTIC_PATTERNS,
    split_sentences,
    to_canonical_slug,
    tr_lower,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CORE_KAVRAM_PATH = ROOT_DIR / "data" / "step5_entities" / "kavramlar.json"
CORE_KURUM_PATH = ROOT_DIR / "data" / "step5_entities" / "kurumlar.json"

DATA_DIR = ROOT_DIR / "external_hydration" / "data"
E2_PATH = DATA_DIR / "step_e2_hierarchy.json"
E3_PATH = DATA_DIR / "step_e3_amendments.json"
OUT_PATH = DATA_DIR / "step_e5_entities.json"

STOP_SINGLE_CONCEPTS = {
    "mal", "kira", "fon", "kurul", "kurum", "idare", "bakan", "başkan", "komite",
    "başkanlık", "iş", "hizmet", "yapım", "ihale", "istekli", "aday", "tedarikçi",
    "gider", "gelir", "bütçe", "borç", "hazine", "kayıt",
}


def main() -> None:
    e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))
    e3 = json.loads(E3_PATH.read_text(encoding="utf-8"))
    clean_texts: dict[str, str] = e3.get("clean_texts", {})

    core_kavramlar = json.loads(CORE_KAVRAM_PATH.read_text(encoding="utf-8"))
    core_kurum_ids = {k["id"] for k in json.loads(CORE_KURUM_PATH.read_text(encoding="utf-8"))}

    concepts_by_id: dict[str, dict[str, Any]] = {c["id"]: dict(c) for c in core_kavramlar}
    new_concepts: dict[str, dict[str, Any]] = {}
    defines_edges: list[dict[str, Any]] = []

    # 1. Zenginleştirilmiş dış maddeler içinde "Tanımlar" maddesi varsa yeni kavramları çıkar
    def_pattern = re.compile(r"^([A-ZÇĞİÖŞÜa-zçğıöşüâîû0-9\s,\-()]{2,80}?)\s*[:;]\s*(.{12,})$")
    tanim_madde_ids = {
        m["id"]
        for m in e2["maddes"]
        if "tanım" in tr_lower(m.get("baslik") or "") and m["durum"] == "YURURLUKTE"
    }
    fikra_by_id = {f["id"]: f for f in e2["fikras"]}
    fikra_has_bents = {b["parent_id"] for b in e2["bents"]}

    tanim_candidates: list[dict[str, Any]] = []
    for b in e2["bents"]:
        pf = fikra_by_id.get(b["parent_id"])
        if pf and pf["parent_id"] in tanim_madde_ids and b["durum"] == "YURURLUKTE":
            tanim_candidates.append(b)
    for f in e2["fikras"]:
        if (
            f["parent_id"] in tanim_madde_ids
            and f["durum"] == "YURURLUKTE"
            and f["id"] not in fikra_has_bents
        ):
            tanim_candidates.append(f)

    for node in tanim_candidates:
        txt = (clean_texts.get(node["id"], "") or node.get("metin", "")).strip()
        if not txt or tr_lower(txt).startswith(("bu kanun", "bu cumhurbaşkanlığı", "bu kanun hükmünde")):
            continue
        m = def_pattern.match(txt)
        if not m:
            continue
        raw_term = re.sub(r"\s*\([^)]*\)", "", m.group(1)).strip(" ,.-–")
        definition = m.group(2).strip()
        if len(raw_term) < 3 or len(raw_term.split()) > 8:
            continue
        cid = f"KAVRAM:{to_canonical_slug(raw_term)}"
        if cid not in concepts_by_id:
            obj = {
                "id": cid,
                "ad": raw_term,
                "tanimlar": [
                    {
                        "norm_id": node["norm_id"],
                        "node_id": node["id"],
                        "tanim": definition[:400],
                    }
                ],
                "defined_in_norms": [node["norm_id"]],
                "mention_count": 0,
            }
            concepts_by_id[cid] = obj
            new_concepts[cid] = obj
        defines_edges.append(
            {
                "source_id": node["id"],
                "target_id": cid,
                "edge_type": "DEFINES",
                "norm_id": node["norm_id"],
            }
        )

    # 2. Kavram ve Kurum regex'lerini derle
    concept_patterns: list[tuple[str, re.Pattern[str]]] = []
    for cid, cobj in concepts_by_id.items():
        term = cobj["ad"]
        if len(term) < 5:
            continue
        if len(term.split()) == 1 and tr_lower(term) in STOP_SINGLE_CONCEPTS:
            continue
        concept_patterns.append((cid, re.compile(r"\b" + re.escape(term) + r"\w*", re.IGNORECASE)))

    compiled_insts: list[dict[str, Any]] = []
    inst_meta: dict[str, dict[str, Any]] = {}
    for inst in CANONICAL_INSTITUTIONS:
        compiled_insts.append(
            {
                "id": inst["id"],
                "global": [re.compile(p, re.IGNORECASE) for p in inst["patterns"]],
                "scoped": {
                    nid: [re.compile(p, re.IGNORECASE) for p in plist]
                    for nid, plist in inst.get("norm_scoped_patterns", {}).items()
                },
            }
        )
        inst_meta[inst["id"]] = inst

    # 3. Tüm yürürlükteki zenginleştirilmiş dış düğümleri tara
    madde_has_fikra = {f["parent_id"] for f in e2["fikras"]}
    scan_nodes = (
        [m for m in e2["maddes"] if m["id"] not in madde_has_fikra and m["durum"] == "YURURLUKTE"]
        + [f for f in e2["fikras"] if f["durum"] == "YURURLUKTE"]
        + [b for b in e2["bents"] if b["durum"] == "YURURLUKTE"]
    )

    assigns_edges: list[dict[str, Any]] = []
    mentions_kurum_edges: list[dict[str, Any]] = []
    mentions_kavram_edges: list[dict[str, Any]] = []
    seen_assigns: set[tuple[str, str, str]] = set()
    seen_mkurum: set[tuple[str, str]] = set()
    seen_mkavram: set[tuple[str, str]] = set()
    touched_kurums: dict[str, int] = {}

    for node in scan_nodes:
        nid_node = node["id"]
        norm_id = node["norm_id"]
        text = clean_texts.get(nid_node, "") or node.get("metin", "")
        if not text:
            continue

        for sent in split_sentences(text):
            matched_kurums: list[str] = []
            for ci in compiled_insts:
                pats = ci["global"] + ci["scoped"].get(norm_id, [])
                if any(p.search(sent) for p in pats):
                    matched_kurums.append(ci["id"])
            if not matched_kurums:
                continue

            deontic_found: str | None = None
            for d_tur, d_pat in DEONTIC_PATTERNS:
                if d_pat.search(sent):
                    deontic_found = d_tur
                    break

            for kid in matched_kurums:
                if (nid_node, kid) not in seen_mkurum:
                    seen_mkurum.add((nid_node, kid))
                    touched_kurums[kid] = touched_kurums.get(kid, 0) + 1
                    mentions_kurum_edges.append(
                        {
                            "source_id": nid_node,
                            "target_id": kid,
                            "edge_type": "MENTIONS",
                            "norm_id": norm_id,
                        }
                    )
                if deontic_found:
                    akey = (nid_node, kid, deontic_found)
                    if akey not in seen_assigns:
                        seen_assigns.add(akey)
                        assigns_edges.append(
                            {
                                "source_id": nid_node,
                                "target_id": kid,
                                "edge_type": "ASSIGNS",
                                "tur": deontic_found,
                                "norm_id": norm_id,
                                "context_sentence": sent[:260],
                            }
                        )

        for cid, cpat in concept_patterns:
            if cpat.search(text) and (nid_node, cid) not in seen_mkavram:
                seen_mkavram.add((nid_node, cid))
                mentions_kavram_edges.append(
                    {
                        "source_id": nid_node,
                        "target_id": cid,
                        "edge_type": "MENTIONS",
                        "norm_id": norm_id,
                    }
                )

    new_kurumlar = [
        {
            "id": kid,
            "ad": inst_meta[kid]["ad"],
            "kategori": inst_meta[kid]["kategori"],
            "eski_adlar": inst_meta[kid].get("eski_adlar", []),
            "mention_count": cnt,
        }
        for kid, cnt in sorted(touched_kurums.items())
        if kid not in core_kurum_ids
    ]

    by_deontic: dict[str, int] = {}
    for e in assigns_edges:
        by_deontic[e["tur"]] = by_deontic.get(e["tur"], 0) + 1

    out_doc = {
        "stats": {
            "scanned_nodes": len(scan_nodes),
            "matched_kurum_types": len(touched_kurums),
            "new_kurum_nodes": len(new_kurumlar),
            "new_kavram_nodes": len(new_concepts),
            "defines_edges": len(defines_edges),
            "assigns_edges": len(assigns_edges),
            "assigns_by_type": by_deontic,
            "mentions_kurum_edges": len(mentions_kurum_edges),
            "mentions_kavram_edges": len(mentions_kavram_edges),
        },
        "new_kurumlar": new_kurumlar,
        "new_kavramlar": list(new_concepts.values()),
        "ASSIGNS": assigns_edges,
        "DEFINES": defines_edges,
        "MENTIONS_KURUM": mentions_kurum_edges,
        "MENTIONS_KAVRAM": mentions_kavram_edges,
    }
    OUT_PATH.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== ADIM E5 TAMAMLANDI ===")
    print(json.dumps(out_doc["stats"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
