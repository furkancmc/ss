"""Adım E4B – Zenginleştirilmiş Dış Maddeler Üzerinde LLM Atıf Çözümleme ve Tür İnce Doğrulaması.

Ana hattaki `src/step4b_llm_citations.py` ile birebir aynı model (`deepseek-v4.1-flash`),
aynı sistem istemleri, aynı halüsinasyon engelleme doğrulaması (`validate_llm_target`) ve
aynı Evren eşzamanlılık limiti (`workers=2`, `stream=True`) kullanılarak
`external_hydration/data/step_e4_citations.json` çıktıları işlenir.

Çıktılar:
  - `external_hydration/data/step_e4b_citations.json`
  - `external_hydration/data/_e4b_metrics.json`
  - `external_hydration/data/_e4b_llm_cache.json` (disk checkpoint önbelleği)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

from src.llm_client import EvrenLLMClient
from src.step4b_llm_citations import (
    NUANCED_TRIGGER_RE,
    SYSTEM_PROMPT_RESOLVE,
    SYSTEM_PROMPT_TYPE,
    TYPE_TO_EDGE,
    VALID_ATIF_TYPES,
    chunk_list,
    validate_llm_target,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CORE_STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
CORE_STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"

DATA_DIR = ROOT_DIR / "external_hydration" / "data"
E1_PATH = DATA_DIR / "step_e1_norms.json"
E2_PATH = DATA_DIR / "step_e2_hierarchy.json"
E3_PATH = DATA_DIR / "step_e3_amendments.json"
E4_PATH = DATA_DIR / "step_e4_citations.json"

OUT_PATH = DATA_DIR / "step_e4b_citations.json"
METRICS_PATH = DATA_DIR / "_e4b_metrics.json"
CACHE_PATH = DATA_DIR / "_e4b_llm_cache.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Adım E4B – Dış Maddeler LLM Atıf Zenginleştirme")
    parser.add_argument("--workers", type=int, default=2, help="Paralel istek sayısı (Evren limiti: 2)")
    args = parser.parse_args()

    cache: dict[str, Any] = (
        json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        if CACHE_PATH.exists()
        else {"resolve": {}, "types": {}}
    )
    cache_lock = threading.Lock()

    def save_cache() -> None:
        with cache_lock:
            CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

    core_norms = json.loads(CORE_STEP1_PATH.read_text(encoding="utf-8"))
    e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))
    e3 = json.loads(E3_PATH.read_text(encoding="utf-8"))
    e4 = json.loads(E4_PATH.read_text(encoding="utf-8"))
    clean_texts = e3.get("clean_texts", {})

    # Geçerli düğüm havuzu (16 ana norm + zenginleştirilmiş dış düğümler)
    valid_nodes_by_norm: dict[str, set[str]] = {}
    core_ids: set[str] = set()
    for n in core_norms:
        nid = n["norm_id"]
        core_ids.add(nid)
        d2 = json.loads((CORE_STEP2_DIR / f"{n['file_id']}.json").read_text(encoding="utf-8"))
        valid_nodes_by_norm[nid] = {nid} | {
            x["id"] for x in (d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"])
        }

    hydrated_norm_ids: set[str] = set()
    madde_context_by_id: dict[str, str] = {}
    madde_children_by_id: dict[str, list[str]] = {}

    for m in e2["maddes"]:
        hydrated_norm_ids.add(m["norm_id"])
        valid_nodes_by_norm.setdefault(m["norm_id"], {m["norm_id"]}).add(m["id"])
        madde_context_by_id[m["id"]] = (clean_texts.get(m["id"], "") or m.get("metin", ""))[:900]
        madde_children_by_id[m["id"]] = [m["id"]]
    for f in e2["fikras"]:
        valid_nodes_by_norm.setdefault(f["norm_id"], {f["norm_id"]}).add(f["id"])
        madde_children_by_id.setdefault(f["parent_id"], []).append(f["id"])
    for b in e2["bents"]:
        valid_nodes_by_norm.setdefault(b["norm_id"], {b["norm_id"]}).add(b["id"])

    real_and_hydrated_norms = core_ids | hydrated_norm_ids

    citations = copy.deepcopy(e4["citations"])
    ambiguous_items: list[dict[str, Any]] = []
    type_candidates: list[dict[str, Any]] = []

    for c in citations:
        if c["needs_llm_review"]:
            ambiguous_items.append(c)
        elif c["atif_turu"] in ("ISTISNA", "YETKI", "YAPTIRIM", "TANIM") or (
            c["atif_turu"] == "YOLLAMA" and NUANCED_TRIGGER_RE.search(c.get("context_sentence", ""))
        ):
            type_candidates.append(c)

    print(
        f"Adım E4B başlıyor -> Görev A (belirsiz çözüm): {len(ambiguous_items)} atıf | "
        f"Görev B (tür doğrulama): {len(type_candidates)} atıf | workers={args.workers}",
        flush=True,
    )

    llm = EvrenLLMClient()
    t_start = time.time()

    # Görev A: Belirsiz atıfları çözümle (batch=4)
    resolve_results: dict[str, dict[str, Any]] = dict(cache.get("resolve", {}))
    pending_amb = [c for c in ambiguous_items if c["id"] not in resolve_results]
    amb_batches = chunk_list(pending_amb, 4)

    def run_resolve_batch(b_idx: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload = []
        for c in batch:
            m_id = c["source_madde_id"]
            payload.append(
                {
                    "id": c["id"],
                    "source_norm_id": c["source_norm_id"],
                    "source_node_id": c["source_node_id"],
                    "raw_match": c["raw_match"],
                    "context_sentence": c["context_sentence"],
                    "madde_text": madde_context_by_id.get(m_id, "")[:650],
                    "same_madde_valid_ids": madde_children_by_id.get(m_id, [])[:10],
                }
            )
        user_prompt = (
            f"Ana + zenginleştirilmiş norm örneği (toplam {len(real_and_hydrated_norms)}): "
            f"{sorted(core_ids)}\n"
            f"Kısa düşün, doğrudan JSON dizisi ver ({len(payload)} kayıt):\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        res = llm.chat_json(SYSTEM_PROMPT_RESOLVE, user_prompt, max_tokens=8192)
        if isinstance(res, dict):
            res = res.get("items") or res.get("results") or [res]
        with cache_lock:
            for item in res:
                if isinstance(item, dict) and item.get("id"):
                    cache["resolve"][item["id"]] = item
        save_cache()
        print(
            f"  [E4B Görev A] Batch {b_idx+1}/{len(amb_batches)} bitti "
            f"({len(res)} kayıt, toplam={len(cache['resolve'])}/{len(ambiguous_items)})",
            flush=True,
        )
        return res

    if amb_batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_resolve_batch, i, b) for i, b in enumerate(amb_batches)]
            for fut in concurrent.futures.as_completed(futs):
                for item in fut.result():
                    if isinstance(item, dict) and item.get("id"):
                        resolve_results[item["id"]] = item

    # Görev B: Nüanslı atıf türlerini doğrula (batch=15)
    type_results: dict[str, dict[str, Any]] = dict(cache.get("types", {}))
    pending_type = [c for c in type_candidates if c["id"] not in type_results]
    type_batches = chunk_list(pending_type, 15)

    def run_type_batch(b_idx: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload = [
            {
                "id": c["id"],
                "target_id": c["target_id"],
                "rule_type": c["atif_turu"],
                "raw_match": c["raw_match"],
                "sent": c["context_sentence"],
            }
            for c in batch
        ]
        user_prompt = (
            f"Kısa düşün, doğrudan JSON dizisi ver ({len(payload)} kayıt):\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        res = llm.chat_json(SYSTEM_PROMPT_TYPE, user_prompt, max_tokens=8192)
        if isinstance(res, dict):
            res = res.get("items") or res.get("results") or [res]
        with cache_lock:
            for item in res:
                if isinstance(item, dict) and item.get("id"):
                    cache["types"][item["id"]] = item
        save_cache()
        print(
            f"  [E4B Görev B] Batch {b_idx+1}/{len(type_batches)} bitti "
            f"({len(res)} kayıt, toplam={len(cache['types'])}/{len(type_candidates)})",
            flush=True,
        )
        return res

    if type_batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_type_batch, i, b) for i, b in enumerate(type_batches)]
            for fut in concurrent.futures.as_completed(futs):
                for item in fut.result():
                    if isinstance(item, dict) and item.get("id"):
                        type_results[item["id"]] = item

    # Sonuçları birleştir + halüsinasyon kontrolü
    ablation: dict[str, Any] = {
        "ambiguous_total": len(ambiguous_items),
        "ambiguous_resolved_to_target": 0,
        "ambiguous_general_non_specific": 0,
        "ambiguous_still_unresolved": 0,
        "llm_hallucination_rejected": 0,
        "type_reviewed_count": len(type_candidates),
        "type_changed_count": 0,
        "type_changes_matrix": {},
    }

    for c in citations:
        cid = c["id"]
        c["rule_atif_turu"] = c["atif_turu"]
        c["llm_updated"] = False

        if cid in resolve_results:
            r = resolve_results[cid]
            res_kind = str(r.get("resolution") or "UNRESOLVED").upper()
            tid, tnid, new_status, is_stub, ok = validate_llm_target(
                r.get("target_id"),
                r.get("target_norm_id"),
                res_kind,
                core_ids,
                valid_nodes_by_norm,
            )
            if ok and is_stub and tid in valid_nodes_by_norm.get(tnid, set()):
                is_stub = False
                new_status = "RESOLVED_LLM_HYDRATED"
            if not ok:
                ablation["llm_hallucination_rejected"] += 1
                c["llm_rejected_proposal"] = r.get("target_id")
                ablation["ambiguous_still_unresolved"] += 1
            else:
                c["target_id"] = tid
                c["target_norm_id"] = tnid
                c["resolution_status"] = new_status
                c["target_is_stub"] = is_stub
                c["needs_llm_review"] = False
                c["llm_updated"] = True
                c["llm_gerekce"] = r.get("gerekce", "")
                try:
                    c["guven"] = round(float(r.get("guven", 0.85)), 2)
                except (TypeError, ValueError):
                    c["guven"] = 0.85
                if new_status == "GENERAL_NON_SPECIFIC":
                    ablation["ambiguous_general_non_specific"] += 1
                else:
                    ablation["ambiguous_resolved_to_target"] += 1

            new_type = str(r.get("atif_turu") or "").upper()
            if new_type in VALID_ATIF_TYPES:
                c["atif_turu"] = new_type
                c["edge_type"] = TYPE_TO_EDGE[new_type]

        elif cid in type_results:
            tr_item = type_results[cid]
            new_type = str(tr_item.get("atif_turu") or "").upper()
            if new_type in VALID_ATIF_TYPES:
                old_type = c["atif_turu"]
                if new_type != old_type:
                    ablation["type_changed_count"] += 1
                    key = f"{old_type}->{new_type}"
                    ablation["type_changes_matrix"][key] = (
                        ablation["type_changes_matrix"].get(key, 0) + 1
                    )
                    c["atif_turu"] = new_type
                    c["edge_type"] = TYPE_TO_EDGE[new_type]
                c["llm_updated"] = True
                try:
                    c["llm_type_guven"] = round(float(tr_item.get("guven", 0.90)), 2)
                except (TypeError, ValueError):
                    c["llm_type_guven"] = 0.90

    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    needs_llm = 0
    for c in citations:
        by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
        by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
        if c["needs_llm_review"]:
            needs_llm += 1

    wall_sec = round(time.time() - t_start, 2)
    out_doc = {
        "stats": {
            **e4["stats"],
            "needs_llm_review": needs_llm,
            "llm_updated_count": sum(1 for c in citations if c["llm_updated"]),
            "by_status": by_status,
            "by_type": by_type,
        },
        "citations": citations,
        "new_stub_norms": e4.get("new_stub_norms", []),
    }
    OUT_PATH.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    metrics_out = {
        **llm.metrics,
        "wall_clock_sec": wall_sec,
        "ablation": ablation,
    }
    METRICS_PATH.write_text(json.dumps(metrics_out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== ADIM E4B TAMAMLANDI ===")
    print(
        f"  Süre: {wall_sec}s | Çağrı: {llm.metrics['calls']} | Token: {llm.metrics['total_tokens']} "
        f"(reasoning={llm.metrics['reasoning_tokens']}) | Kredi: {llm.metrics['credits_charged']}"
    )
    print(f"  Ablation: {json.dumps(ablation, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
