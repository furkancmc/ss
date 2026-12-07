"""Adım E3 – Seçilen Dış Maddeler için Değişiklik Etiketleri, Dipnotlar ve Temiz Metinler.

`external_hydration/data/step_e2_hierarchy.json` içindeki seçici kesilmiş
dış madde, fıkra ve bentler üzerinde `src/step3_amendments.py` motorunu
çalıştırarak:
  1. Satır içi `(Değişik / Ek / Mülga / İptal)` olaylarını,
  2. Yalnızca bu maddelerde geçen (`fn_refs`) dipnotları,
  3. Adım E4 atıf çıkarımı için temiz `clean_texts` sözlüğünü

üretir.

Çıktı: `external_hydration/data/step_e3_amendments.json`
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.step3_amendments import (
    COMPOUND_SPLIT_RE,
    INLINE_ANNOTATION_RE,
    classify_action,
    parse_amending_instrument,
    split_sequential_fn_digits,
    strip_inline_annotations,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "external_hydration" / "data"
PARSED_DIR = DATA_DIR / "step_e0_parsed"
E1_PATH = DATA_DIR / "step_e1_norms.json"
E2_PATH = DATA_DIR / "step_e2_hierarchy.json"
OUT_PATH = DATA_DIR / "step_e3_amendments.json"


def run_e3_amendments() -> dict[str, Any]:
    e1_norms = {n["norm_id"]: n for n in json.loads(E1_PATH.read_text(encoding="utf-8"))}
    e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))

    events: list[dict[str, Any]] = []
    clean_texts: dict[str, str] = {}
    seq = 0

    def next_id(norm_id: str, ch: str) -> str:
        nonlocal seq
        seq += 1
        return f"DEG:EXT:{norm_id}:{ch.upper()}:{seq}"

    madde_has_fikra = {f["parent_id"] for f in e2["fikras"]}

    # 1. Kanal A: Satır içi değişiklik parantezleri (çift saymadan)
    for m in e2["maddes"]:
        clean_texts[m["id"]] = strip_inline_annotations(m["metin"])
        sources: list[str] = []
        if m.get("degisiklik_notu"):
            sources.append(m["degisiklik_notu"])
        if m["id"] not in madde_has_fikra and m["metin"]:
            if not m.get("degisiklik_notu") or m["metin"].strip() != m["degisiklik_notu"].strip():
                sources.append(m["metin"])
        for src_t in sources:
            for match in INLINE_ANNOTATION_RE.finditer(src_t):
                inner = match.group(0)[1:-1].strip()
                for sub in [s.strip() for s in COMPOUND_SPLIT_RE.split(inner) if s.strip()]:
                    islem, etype = classify_action(sub, is_footnote=False)
                    inst = parse_amending_instrument(sub)
                    events.append(
                        {
                            "id": next_id(m["norm_id"], "inline"),
                            "norm_id": m["norm_id"],
                            "target_node_id": m["id"],
                            "source_channel": "inline",
                            "islem_turu": islem,
                            "edge_type": etype,
                            **inst,
                            "kaynak_sayfa": m["kaynak_sayfa"],
                            "raw_text": sub,
                        }
                    )

    for node in e2["fikras"] + e2["bents"]:
        clean_texts[node["id"]] = strip_inline_annotations(node["metin"])
        for match in INLINE_ANNOTATION_RE.finditer(node["metin"]):
            inner = match.group(0)[1:-1].strip()
            for sub in [s.strip() for s in COMPOUND_SPLIT_RE.split(inner) if s.strip()]:
                islem, etype = classify_action(sub, is_footnote=False)
                inst = parse_amending_instrument(sub)
                events.append(
                    {
                        "id": next_id(node["norm_id"], "inline"),
                        "norm_id": node["norm_id"],
                        "target_node_id": node["id"],
                        "source_channel": "inline",
                        "islem_turu": islem,
                        "edge_type": etype,
                        **inst,
                        "kaynak_sayfa": node["kaynak_sayfa"],
                        "raw_text": sub,
                    }
                )

    inline_count = len(events)

    # 2. Kanal B: Yalnızca seçilen düğümlerin fn_refs'inde geçen dipnotları bağla
    nodes_by_norm: dict[str, list[dict[str, Any]]] = {}
    for node in e2["bents"] + e2["fikras"] + e2["maddes"]:
        if node.get("fn_refs"):
            nodes_by_norm.setdefault(node["norm_id"], []).append(node)

    fn_matched = 0
    for nid, nlist in sorted(nodes_by_norm.items()):
        norm = e1_norms.get(nid)
        if not norm:
            continue
        p0 = PARSED_DIR / f"{norm['file_id']}.json"
        if not p0.exists():
            continue
        d0 = json.loads(p0.read_text(encoding="utf-8"))
        for fn in d0.get("footnotes", []):
            lbl, page = fn["label"], fn["page"]
            matched_node = None
            for node in nlist:
                if node["kaynak_sayfa"] - 1 <= page <= node["bitis_sayfa"] + 1:
                    if lbl in node["fn_refs"] or any(
                        split_sequential_fn_digits(r, lbl) for r in node["fn_refs"]
                    ):
                        matched_node = node
                        break
            if matched_node is None:
                continue
            fn_matched += 1
            islem, etype = classify_action(fn["text"], is_footnote=True)
            inst = parse_amending_instrument(fn["text"])
            events.append(
                {
                    "id": next_id(nid, "fn"),
                    "norm_id": nid,
                    "target_node_id": matched_node["id"],
                    "source_channel": "footnote",
                    "footnote_label": lbl,
                    "islem_turu": islem,
                    "edge_type": etype,
                    **inst,
                    "kaynak_sayfa": page,
                    "raw_text": fn["text"],
                }
            )

    resolved = sum(1 for e in events if e.get("degistiren_norm_id"))
    res = {
        "stats": {
            "total_events": len(events),
            "inline_events": inline_count,
            "footnote_events": fn_matched,
            "resolved_instruments": resolved,
            "clean_text_nodes": len(clean_texts),
        },
        "events": events,
        "clean_texts": clean_texts,
    }
    OUT_PATH.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def main() -> None:
    res = run_e3_amendments()
    st = res["stats"]
    print(
        f"[E3 ÖZET] Toplam değişiklik olayı={st['total_events']} "
        f"(inline={st['inline_events']}, dipnot={st['footnote_events']}) | "
        f"Çözümlenen={st['resolved_instruments']} | Temiz düğüm={st['clean_text_nodes']}"
    )


if __name__ == "__main__":
    main()
