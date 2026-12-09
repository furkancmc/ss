"""Adım D5 Katman 1 – Deterministik, Yapısal & Canlı Neo4j Bütünlük Denetimi + `conflicting_chunk` İyileştirmesi.

5.000 QA + 500 Dayanıklılık Testi + 13.500 İP4 LoRA üçlüsünü sıfır API maliyetiyle denetler:
  1. Her `gold_node_ids` değerinin canlı Neo4j'de `is_stub: false` tam metinli düğüm olduğunu doğrular.
  2. Yapısal kaçakları (`quote_not_verified`, `abstain_text_leak`, `abstain_nonempty_gold`,
     `multi_hop_single_node`, `target_norm_spoiler`, `short_text`, ikincil madde paylaşımı) bayraklar.
  3. `dataset_robustness_test_500.jsonl` içindeki `conflicting_chunk` senaryosunda farklı kanundan
     rastgele gelen mülga gürültülerini, aynı kanundan `EXCEPTS` / aynı-kanun mülga veya yüksek
     benzerlikli hard-negative çelişen hükümlerle değiştirir.

Çıktılar:
  - `ip2_dataset/data/d5_layer1_audit.json`
  - Güncellenmiş `ip2_dataset/data/dataset_robustness_test_500.jsonl`
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from dotenv import load_dotenv
from neo4j import GraphDatabase

from ip2_dataset.src.evren_async import DATA_DIR, StateTracker

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
ROB_PATH = DATA_DIR / "dataset_robustness_test_500.jsonl"
LORA_TRAIN_PATH = DATA_DIR / "dataset_ip4_lora_train_12000.jsonl"
LORA_VAL_PATH = DATA_DIR / "dataset_ip4_lora_val_1500.jsonl"
NODE_INDEX_PATH = DATA_DIR / "d0_node_index.json"
NODE_EMB_PATH = DATA_DIR / "d0_node_embeddings.npy"
OUT_AUDIT = DATA_DIR / "d5_layer1_audit.json"


def has_target_spoiler(item: dict[str, Any]) -> bool:
    gids = item.get("gold_node_ids", [])
    if len(gids) < 2:
        return False
    q = item.get("question", "")
    p1 = gids[0].split(":")
    p2 = gids[1].split(":")
    if len(p2) >= 2 and p2[1] != p1[1]:
        norm_no = p2[1].replace("_", "/")
        if norm_no in q:
            return True
    return False


def main() -> None:
    tracker = StateTracker()
    tracker.set_phase("D5_L1", "running", "Katman 1: Deterministik, Neo4j bütünlük ve conflicting_chunk denetimi...", 20.0)

    qa = [json.loads(ln) for ln in QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rob = [json.loads(ln) for ln in ROB_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    node_index = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
    node_mat = np.load(NODE_EMB_PATH)
    node_by_id = {n["id"]: n for n in node_index}
    node_pos_by_id = {n["id"]: i for i, n in enumerate(node_index)}

    # 1) Canlı Neo4j'den tüm gerçek (is_stub: false) düğüm ID'lerini + aynı-norm mülga ve EXCEPTS haritalarını çek
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            real_ids = {
                r["id"]
                for r in s.run("MATCH (n:Entity {is_stub: false}) RETURN n.id AS id")
            }
            mulga_by_norm: dict[str, list[dict[str, Any]]] = {}
            for r in s.run(
                """
                MATCH (m:Madde {is_stub: false})
                WHERE m.durum IN ['MULGA', 'IPTAL'] AND size(coalesce(m.metin,'')) >= 30
                RETURN m.id AS id, m.name AS name, m.norm_id AS norm_id, m.durum AS durum,
                       left(m.metin, 600) AS metin
                """
            ):
                mulga_by_norm.setdefault(r["norm_id"], []).append(dict(r))

            exc_by_src: dict[str, list[dict[str, Any]]] = {}
            for r in s.run(
                """
                MATCH (a {is_stub: false})-[:EXCEPTS]->(b {is_stub: false})
                WHERE size(coalesce(b.metin,'')) >= 40
                RETURN a.id AS a_id, b.id AS id, b.name AS name, b.norm_id AS norm_id, left(b.metin, 600) AS metin
                """
            ):
                exc_by_src.setdefault(r["a_id"], []).append(dict(r))
    finally:
        driver.close()

    # 2) 5.000 QA deterministik bayraklama
    flags_by_id: dict[str, list[str]] = {}
    flag_counts: Counter[str] = Counter()

    def add_flag(qid: str, flg: str) -> None:
        flags_by_id.setdefault(qid, []).append(flg)
        flag_counts[flg] += 1

    q_by_split: dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
    for it in qa:
        qid = it["id"]
        q = it["question"].strip()
        a = it["expected_answer"].strip()
        gids = it.get("gold_node_ids") or []
        q_by_split[it["split"]].add(q.lower())

        if len(q) < 25 or len(a) < 25:
            add_flag(qid, "short_text")

        if it["must_abstain"]:
            if gids:
                add_flag(qid, "abstain_nonempty_gold")
            if "yeterli bilgi bulunmamaktadır" not in a.lower():
                add_flag(qid, "abstain_nonstandard_answer")
        else:
            if not gids:
                add_flag(qid, "answerable_empty_gold")
            for g in gids:
                if g not in real_ids:
                    add_flag(qid, "gold_node_not_real_in_neo4j")
                    break
            if not it.get("quote_verified", False):
                add_flag(qid, "quote_not_verified")
            if "yeterli bilgi bulunmamaktadır" in a.lower():
                add_flag(qid, "abstain_text_leak_in_answerable")
            if it["category"] in ("multi_hop", "law_regulation") and len(gids) < 2:
                add_flag(qid, "multi_node_under_2")
            if it["category"] in ("multi_hop", "law_regulation") and has_target_spoiler(it):
                add_flag(qid, "target_norm_spoiler")
            if not it.get("dual_consensus_pass", False):
                add_flag(qid, "single_or_low_jury_consensus")

    # 3) conflicting_chunk iyileştirmesi (rastgele başka kanun mülga -> aynı-kanun EXCEPTS/mülga veya top hard-negative!)
    conf_fixed = 0
    for rec in rob:
        if rec["robustness_scenario"] != "conflicting_chunk":
            continue
        chunks = rec.get("injected_chunks", [])
        if len(chunks) < 2:
            continue
        gold_c, c2 = chunks[0], chunks[1]
        g_norm = gold_c.get("norm_id", "")
        c2_norm = c2.get("norm_id", "")
        c2_name = c2.get("name", "")
        # Farklı kanundan rastgele mülga gelmişse düzelt!
        if ("(MULGA)" in c2_name or "(IPTAL)" in c2_name) and c2_norm != g_norm:
            replacement = None
            # Öncelik 1: EXCEPTS komşusu
            if gold_c["node_id"] in exc_by_src:
                ex = exc_by_src[gold_c["node_id"]][0]
                replacement = {"node_id": ex["id"], "name": ex["name"], "norm_id": ex["norm_id"], "text": ex["metin"]}
            # Öncelik 2: AYNI kanundan bir mülga/iptal madde
            elif g_norm in mulga_by_norm:
                ml = mulga_by_norm[g_norm][0]
                replacement = {"node_id": ml["id"], "name": f"{ml['name']} ({ml['durum']})", "norm_id": ml["norm_id"], "text": ml["metin"]}
            # Öncelik 3: Aynı konuya en yüksek vektör benzerlikli farklı-norm çelişen hüküm (hard negative)
            elif gold_c["node_id"] in node_pos_by_id:
                pos = node_pos_by_id[gold_c["node_id"]]
                sims = node_mat @ node_mat[pos]
                top_idx = np.argpartition(-sims, 25)[:25]
                top_idx = top_idx[np.argsort(-sims[top_idx])]
                for ni in top_idx:
                    cand = node_index[int(ni)]
                    if cand["id"] != gold_c["node_id"] and cand["norm_id"] != g_norm and len(cand["metin"]) >= 80:
                        replacement = {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": cand["metin"][:900]}
                        break
            if replacement:
                rec["injected_chunks"][1] = replacement
                conf_fixed += 1

    with ROB_PATH.open("w", encoding="utf-8") as f:
        for r in rob:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 4) İP4 LoRA üçlüleri boş/kısa metin kontrolü
    lora_stats: dict[str, Any] = {}
    for name, path in (("train", LORA_TRAIN_PATH), ("val", LORA_VAL_PATH)):
        rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        empty_chunks = sum(1 for r in rows if len((r.get("chunk_text") or "").strip()) < 30)
        lora_stats[name] = {"total": len(rows), "short_or_empty_chunks": empty_chunks}

    audit = {
        "qa_total": len(qa),
        "exact_split_overlap": {
            "train_test": len(q_by_split["train"] & q_by_split["test"]),
            "train_val": len(q_by_split["train"] & q_by_split["val"]),
            "val_test": len(q_by_split["val"] & q_by_split["test"]),
        },
        "flag_counts": dict(flag_counts),
        "total_flagged_qa": len(flags_by_id),
        "hard_error_flagged_ids": sorted(
            qid
            for qid, flgs in flags_by_id.items()
            if any(
                f in flgs
                for f in (
                    "gold_node_not_real_in_neo4j",
                    "quote_not_verified",
                    "abstain_text_leak_in_answerable",
                    "abstain_nonempty_gold",
                    "answerable_empty_gold",
                    "short_text",
                )
            )
        ),
        "conflicting_chunk_random_mulga_fixed": conf_fixed,
        "lora_triple_check": lora_stats,
        "flags_by_id": flags_by_id,
    }
    OUT_AUDIT.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== KATMAN 1 DETERMİNİSTİK DENETİM ÖZETİ ===")
    print(json.dumps({k: v for k, v in audit.items() if k != "flags_by_id"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
