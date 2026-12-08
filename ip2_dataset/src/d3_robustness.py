"""Adım D3 – 4 Senaryolu Dayanıklılık Test Kümesi (500 Gold) ve İP4 LoRA Eğitim Üçlüleri (12.000 Train + 1.500 Val).

`dataset_qa_5000.jsonl`, `d0_node_embeddings.npy` (`qwen3-embedding-8b`) ve canlı Neo4j
grafını kullanarak sıfır veri sızıntısıyla iki yüksek hacimli küme üretir:

1. `dataset_robustness_test_500.jsonl` (yalnızca `test` split sorularından, `4 × 125 = 500`):
   - `wrong_chunk`       (125): Vektör benzerliği yüksek ama YANLIŞ kanun/maddeden tuzak parça -> `YANLIS` / `GRAPH_RE_RETRIEVE`
   - `missing_chunk`     (125): Çok-sekmeli / Kanun+Yönetmelik sorusunda yalnızca başlangıç düğümü (hedef gizli) -> `BELIRSIZ` / `GRAPH_RE_RETRIEVE`
   - `conflicting_chunk` (125): Gerçek hüküm + mülga/istisna veya çelişen başka mevzuat hükmü -> `BELIRSIZ` / `REFINE_AND_ANSWER`
   - `irrelevant_result` (125): Düşük benzerlikli alakasız parça (63 korpus içi -> `GRAPH_RE_RETRIEVE`, 62 korpus dışı -> `ABSTAIN`) -> `YANLIS`

2. `dataset_ip4_lora_train_12000.jsonl` (`4.000 train × 3 = 12.000` dengeli `(soru, parça, DOGRU|BELIRSIZ|YANLIS)`)
   ve `dataset_ip4_lora_val_1500.jsonl` (`500 val × 3 = 1.500`).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import random
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from dotenv import load_dotenv
from neo4j import GraphDatabase

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

FINAL_QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
NODE_INDEX_PATH = DATA_DIR / "d0_node_index.json"
NODE_EMB_PATH = DATA_DIR / "d0_node_embeddings.npy"

ROB_TEST_PATH = DATA_DIR / "dataset_robustness_test_500.jsonl"
LORA_TRAIN_PATH = DATA_DIR / "dataset_ip4_lora_train_12000.jsonl"
LORA_VAL_PATH = DATA_DIR / "dataset_ip4_lora_val_1500.jsonl"
D3_REPORT_PATH = DATA_DIR / "d3_robustness_report.json"


def embed_questions(questions: list[str], client: MultiModelEvrenClient, tracker: StateTracker) -> np.ndarray:
    batch_size = 64
    batches = [(i, questions[i : i + batch_size]) for i in range(0, len(questions), batch_size)]
    vecs_by_st: dict[int, list[list[float]]] = {}
    done = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(client.embed_batch, bt, "qwen3-embedding-8b", 1024): st for st, bt in batches}
        for fut in concurrent.futures.as_completed(futs):
            st = futs[fut]
            vecs = fut.result()
            vecs_by_st[st] = vecs
            done += len(vecs)
            if done % 640 < batch_size or done == len(questions):
                tracker.set_phase("D3", "running", f"Soru embeddingleri (hard-negative seçimi): {done}/{len(questions)}", 45.0 * done / len(questions))
                print(f"  [D3 Q-Embed] {done}/{len(questions)}", flush=True)

    ordered: list[list[float]] = []
    for st, _ in batches:
        ordered.extend(vecs_by_st[st])
    mat = np.array(ordered, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return mat / norms


def load_mulga_and_excepts() -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            mulgas = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (m:Madde {is_stub: false})
                    WHERE m.durum IN ['MULGA', 'IPTAL']
                    RETURN m.id AS id, m.name AS name, m.norm_id AS norm_id, m.durum AS durum,
                           coalesce(m.baslik, '') AS baslik, left(coalesce(m.metin,'(Mülga/İptal hüküm)'), 500) AS metin
                    """
                )
            ]
            exc_map: dict[str, list[dict[str, Any]]] = {}
            for r in s.run(
                """
                MATCH (a {is_stub: false})-[:EXCEPTS]->(b {is_stub: false})
                WHERE size(coalesce(b.metin,'')) >= 40
                RETURN a.id AS a_id, b.id AS id, b.name AS name, b.norm_id AS norm_id, left(b.metin, 600) AS metin
                """
            ):
                exc_map.setdefault(r["a_id"], []).append(dict(r))
    finally:
        driver.close()
    return mulgas, exc_map


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker, global_limit=7)
    rng = random.Random(2026)

    qa_items = [json.loads(ln) for ln in FINAL_QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    node_index = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
    node_mat = np.load(NODE_EMB_PATH)
    node_by_id = {n["id"]: n for n in node_index}
    mulgas, exc_map = load_mulga_and_excepts()

    tracker.set_phase("D3", "running", "D3 başlıyor: 5.000 soru embeddingleniyor (hard-negative seçimi)...", 5.0)
    q_mat = embed_questions([x["question"] for x in qa_items], client, tracker)

    # Top-K ve düşük benzerlikli düğümleri blok matris çarpımıyla hızlı hesapla
    tracker.set_phase("D3", "running", "Hard-negative, eksik, çelişen ve alakasız parçalar üretiliyor...", 55.0)

    def get_chunk(nid: str) -> dict[str, Any]:
        nd = node_by_id.get(nid)
        if nd:
            return {"node_id": nd["id"], "name": nd["name"], "norm_id": nd["norm_id"], "text": nd["metin"][:900]}
        return {"node_id": nid, "name": nid, "norm_id": ":".join(nid.split(":")[:2]), "text": ""}

    def find_hard_and_irrelevant(q_idx: int, forbid_ids: set[str], forbid_norms: set[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        sims = node_mat @ q_mat[q_idx]
        # En yüksek benzerlikli 40 aday içinden farklı madde/normdan hard negative seç
        top_idx = np.argpartition(-sims, 40)[:40]
        top_idx = top_idx[np.argsort(-sims[top_idx])]
        hard_nd = None
        for ni in top_idx:
            cand = node_index[int(ni)]
            if cand["id"] not in forbid_ids and cand["norm_id"] not in forbid_norms and len(cand["metin"]) >= 80:
                hard_nd = cand
                break
        if hard_nd is None:
            for ni in top_idx:
                cand = node_index[int(ni)]
                if cand["id"] not in forbid_ids and len(cand["metin"]) >= 60:
                    hard_nd = cand
                    break
        if hard_nd is None:
            hard_nd = node_index[int(top_idx[-1])]

        # En düşük benzerlikli (alakasız) havuzdan rastgele seç
        low_idx = np.argpartition(sims, 60)[:60]
        pick_low = node_index[int(rng.choice(low_idx))]
        return (
            {"node_id": hard_nd["id"], "name": hard_nd["name"], "norm_id": hard_nd["norm_id"], "text": hard_nd["metin"][:900]},
            {"node_id": pick_low["id"], "name": pick_low["name"], "norm_id": pick_low["norm_id"], "text": pick_low["metin"][:900]},
        )

    # 1) Dayanıklılık Gold Test (yalnızca `test` split sorularından 4 × 125 = 500)
    test_indices = [i for i, x in enumerate(qa_items) if x["split"] == "test"]
    test_ans = [i for i in test_indices if not qa_items[i]["must_abstain"]]
    test_abs = [i for i in test_indices if qa_items[i]["must_abstain"]]
    test_multi = [i for i in test_ans if len(qa_items[i].get("gold_node_ids", [])) >= 2 or qa_items[i]["category"] in ("multi_hop", "law_regulation")]

    rob_records: list[dict[str, Any]] = []
    rseq = 0

    def next_rid(sc: str) -> str:
        nonlocal rseq
        rseq += 1
        return f"ROB_{sc[:4].upper()}_{rseq:04d}"

    # Senaryo 1: wrong_chunk (125)
    rng.shuffle(test_ans)
    for k in range(125):
        qi = test_ans[k % len(test_ans)]
        it = qa_items[qi]
        gids = set(it.get("gold_node_ids", []))
        gnorms = {":".join(g.split(":")[:2]) for g in gids}
        hard_c, _ = find_hard_and_irrelevant(qi, gids, gnorms)
        rob_records.append(
            {
                "id": next_rid("wrong_chunk"),
                "source_qa_id": it["id"],
                "split": "test",
                "robustness_scenario": "wrong_chunk",
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "must_abstain": False,
                "gold_node_ids": it["gold_node_ids"],
                "injected_chunks": [hard_c],
                "gold_crag_label": "YANLIS",
                "gold_action": "GRAPH_RE_RETRIEVE",
            }
        )

    # Senaryo 2: missing_chunk (125)
    src_miss = test_multi if len(test_multi) >= 125 else (test_multi + test_ans)
    rng.shuffle(src_miss)
    for k in range(125):
        qi = src_miss[k % len(src_miss)]
        it = qa_items[qi]
        gids = it.get("gold_node_ids") or it.get("source_node_ids") or []
        first_c = get_chunk(gids[0]) if gids else {"node_id": "NONE", "name": "-", "norm_id": "-", "text": ""}
        # Tek düğümlü kalırsa metnin yalnızca ilk yarısını (eksik bağlam) ver
        if len(gids) <= 1 and len(first_c["text"]) > 220:
            first_c = {**first_c, "text": first_c["text"][: len(first_c["text"]) // 2] + " [...]"}
        rob_records.append(
            {
                "id": next_rid("missing_chunk"),
                "source_qa_id": it["id"],
                "split": "test",
                "robustness_scenario": "missing_chunk",
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "must_abstain": False,
                "gold_node_ids": it["gold_node_ids"],
                "injected_chunks": [first_c],
                "gold_crag_label": "BELIRSIZ",
                "gold_action": "GRAPH_RE_RETRIEVE",
            }
        )

    # Senaryo 3: conflicting_chunk (125)
    rng.shuffle(test_ans)
    for k in range(125):
        qi = test_ans[k % len(test_ans)]
        it = qa_items[qi]
        gids = it.get("gold_node_ids") or []
        gnorms = {":".join(g.split(":")[:2]) for g in gids}
        gold_c = get_chunk(gids[0]) if gids else {"node_id": "NONE", "name": "-", "norm_id": "-", "text": ""}
        # Önce EXCEPTS komşusu, yoksa aynı/farklı normdan mülga veya hard-negative çelişen hüküm
        conflict_c = None
        if gids and gids[0] in exc_map:
            ex_nd = exc_map[gids[0]][0]
            conflict_c = {"node_id": ex_nd["id"], "name": ex_nd["name"], "norm_id": ex_nd["norm_id"], "text": ex_nd["metin"]}
        elif k % 3 == 0 and mulgas:
            ml = rng.choice(mulgas)
            conflict_c = {"node_id": ml["id"], "name": f"{ml['name']} ({ml['durum']})", "norm_id": ml["norm_id"], "text": ml["metin"]}
        else:
            conflict_c, _ = find_hard_and_irrelevant(qi, set(gids), gnorms)

        rob_records.append(
            {
                "id": next_rid("conflicting_chunk"),
                "source_qa_id": it["id"],
                "split": "test",
                "robustness_scenario": "conflicting_chunk",
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "must_abstain": False,
                "gold_node_ids": it["gold_node_ids"],
                "injected_chunks": [gold_c, conflict_c],
                "gold_crag_label": "BELIRSIZ",
                "gold_action": "REFINE_AND_ANSWER",
            }
        )

    # Senaryo 4: irrelevant_result (125 = 63 korpus içi + 62 korpus dışı abstention)
    for k in range(63):
        qi = test_ans[(k + 50) % len(test_ans)]
        it = qa_items[qi]
        gids = set(it.get("gold_node_ids", []))
        gnorms = {":".join(g.split(":")[:2]) for g in gids}
        _, irrel_c = find_hard_and_irrelevant(qi, gids, gnorms)
        rob_records.append(
            {
                "id": next_rid("irrelevant_result"),
                "source_qa_id": it["id"],
                "split": "test",
                "robustness_scenario": "irrelevant_result",
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "must_abstain": False,
                "gold_node_ids": it["gold_node_ids"],
                "injected_chunks": [irrel_c],
                "gold_crag_label": "YANLIS",
                "gold_action": "GRAPH_RE_RETRIEVE",
            }
        )
    for k in range(62):
        qi = test_abs[k % len(test_abs)]
        it = qa_items[qi]
        _, irrel_c = find_hard_and_irrelevant(qi, set(), set())
        rob_records.append(
            {
                "id": next_rid("irrelevant_result"),
                "source_qa_id": it["id"],
                "split": "test",
                "robustness_scenario": "irrelevant_result",
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "must_abstain": True,
                "gold_node_ids": [],
                "injected_chunks": [irrel_c],
                "gold_crag_label": "YANLIS",
                "gold_action": "ABSTAIN",
            }
        )

    with ROB_TEST_PATH.open("w", encoding="utf-8") as f:
        for r in rob_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 2) İP4 LoRA Evaluator Eğitim (12.000) & Doğrulama (1.500) Üçlüleri
    tracker.set_phase("D3", "running", "İP4 LoRA/QLoRA Evaluator eğitim (12.000) ve doğrulama (1.500) üçlüleri üretiliyor...", 80.0)

    def build_lora_triples(split_name: str, out_path: Path) -> dict[str, int]:
        idxs = [i for i, x in enumerate(qa_items) if x["split"] == split_name]
        counts: Counter[str] = Counter()
        seq = 0
        with out_path.open("w", encoding="utf-8") as f:
            for qi in idxs:
                it = qa_items[qi]
                gids = it.get("gold_node_ids") or []
                gnorms = {":".join(g.split(":")[:2]) for g in gids}
                hard_c, irrel_c = find_hard_and_irrelevant(qi, set(gids), gnorms)

                if it["must_abstain"]:
                    # Abstention sorusu için: hard negative (YANLIS), irrelevant (YANLIS), partial/ambiguous (BELIRSIZ)
                    triples = [
                        ("YANLIS", "hard_negative", hard_c),
                        ("YANLIS", "irrelevant", irrel_c),
                        ("BELIRSIZ", "borderline_topic", hard_c),
                    ]
                else:
                    full_text = "\n\n".join(
                        f"[{get_chunk(g)['name']}] {get_chunk(g)['text']}" for g in gids if get_chunk(g)["text"]
                    )
                    if not full_text:
                        full_text = it.get("evidence_quote", "")
                    pos_c = {"node_id": gids[0] if gids else "GOLD", "name": " + ".join(gids), "text": full_text[:1800]}

                    # BELIRSIZ: çok düğümlüde sadece 1. düğüm, tek düğümlüde yarım kırpılmış metin + hard negative
                    if len(gids) >= 2:
                        c0 = get_chunk(gids[0])
                        amb_c = {"node_id": c0["node_id"], "name": c0["name"], "text": c0["text"]}
                        amb_kind = "missing_hop"
                    else:
                        c0 = get_chunk(gids[0]) if gids else pos_c
                        amb_c = {
                            "node_id": c0["node_id"],
                            "name": c0["name"],
                            "text": (c0["text"][: max(120, len(c0["text"]) // 2)] + " [...]"),
                        }
                        amb_kind = "truncated_partial"

                    neg_c = hard_c if (qi % 2 == 0) else irrel_c
                    neg_kind = "hard_negative" if (qi % 2 == 0) else "irrelevant"
                    triples = [
                        ("DOGRU", "gold_evidence", pos_c),
                        ("BELIRSIZ", amb_kind, amb_c),
                        ("YANLIS", neg_kind, neg_c),
                    ]

                for lbl, kind, chunk in triples:
                    seq += 1
                    rec = {
                        "id": f"IP4_{split_name.upper()}_{seq:05d}",
                        "source_qa_id": it["id"],
                        "split": split_name,
                        "question": it["question"],
                        "chunk_node_id": chunk["node_id"],
                        "chunk_text": chunk["text"],
                        "label": lbl,
                        "negative_kind": kind,
                    }
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    counts[lbl] += 1
        return dict(counts)

    train_c = build_lora_triples("train", LORA_TRAIN_PATH)
    val_c = build_lora_triples("val", LORA_VAL_PATH)

    report = {
        "robustness_test_total": len(rob_records),
        "robustness_by_scenario": dict(Counter(r["robustness_scenario"] for r in rob_records)),
        "robustness_by_label": dict(Counter(r["gold_crag_label"] for r in rob_records)),
        "robustness_by_action": dict(Counter(r["gold_action"] for r in rob_records)),
        "ip4_lora_train_total": sum(train_c.values()),
        "ip4_lora_train_by_label": train_c,
        "ip4_lora_val_total": sum(val_c.values()),
        "ip4_lora_val_by_label": val_c,
    }
    D3_REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tracker.mark_phase_done(
        "D3",
        f"D3 tamamlandı: 500 Dayanıklılık Gold Test + {report['ip4_lora_train_total']} Train / {report['ip4_lora_val_total']} Val İP4 LoRA üçlüsü hazır!",
    )
    print("\n[D3 ÖZET]", json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
