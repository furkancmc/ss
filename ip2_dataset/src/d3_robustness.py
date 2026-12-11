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


def embed_questions(questions: list[str], client: MultiModelEvrenClient, tracker: StateTracker | None) -> np.ndarray:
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
            if tracker is not None and (done % 640 < batch_size or done == len(questions)):
                tracker.set_phase("D3", "running", f"Soru embeddingleri (hard-negative seçimi): {done}/{len(questions)}", 45.0 * done / len(questions))
                print(f"  [D3 Q-Embed] {done}/{len(questions)}", flush=True)

    ordered: list[list[float]] = []
    for st, _ in batches:
        ordered.extend(vecs_by_st[st])
    mat = np.array(ordered, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return mat / norms


def is_lineage(cid: str, forbid: set[str]) -> bool:
    """Düğümün yasaklı düğümlerden biriyle aynı veya üst/alt soy-ağacında olup olmadığını kontrol eder."""
    return any(cid == g or cid.startswith(g + ":") or g.startswith(cid + ":") for g in forbid)


def _is_substantive_mulga(metin: str) -> bool:
    """Yalnızca '(Mülga: ...)' taslağı olmayan, gerçek hüküm metni taşıyan mülga/iptal maddeleri ayırır."""
    s = (metin or "").strip()
    if len(s) < 120:
        return False
    low = s.lower().lstrip("(").strip()
    return not low.startswith(("mülga", "mulga", "iptal", "i\u0307ptal"))


def _format_mulga_name(name: str, durum: str) -> str:
    """Zaten '(MULGA)'/'(IPTAL)' etiketi taşıyan ada ikinci kez etiket eklenmesini önler."""
    tag = f"({durum})"
    return name if tag.upper() in name.upper() else f"{name} {tag}"


def _truncate_partial(text: str) -> str:
    """Metni yapay '[...]' eki olmadan cümle veya sözcük sınırında yaklaşık yarıya kırpar."""
    s = text.strip()
    n = len(s)
    if n < 120:
        return s
    target = n // 2
    lo, hi = int(n * 0.35), int(n * 0.60)
    best_sent = -1
    for sep in (". ", "; ", "\n\n", "\n"):
        pos = s.rfind(sep, lo, hi)
        if pos > best_sent:
            best_sent = pos + (1 if sep in (". ", "; ") else 0)
    if best_sent >= 40:
        return s[:best_sent].strip()
    sp = s.rfind(" ", 40, target + 1)
    if sp >= 40:
        return s[:sp].strip()
    return s[:target].strip()


def load_mulga_and_excepts() -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            mulgas_raw = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (m:Madde {is_stub: false})
                    WHERE m.durum IN ['MULGA', 'IPTAL']
                      AND size(coalesce(m.metin, '')) >= 120
                      AND NOT trim(coalesce(m.metin, '')) STARTS WITH '(Mülga'
                      AND NOT trim(coalesce(m.metin, '')) STARTS WITH '(İptal'
                      AND NOT trim(coalesce(m.metin, '')) STARTS WITH '(MÜLGA'
                      AND NOT trim(coalesce(m.metin, '')) STARTS WITH '(İPTAL'
                    RETURN m.id AS id, m.name AS name, m.norm_id AS norm_id, m.durum AS durum,
                           coalesce(m.baslik, '') AS baslik, left(coalesce(m.metin, ''), 700) AS metin
                    """
                )
            ]
            mulgas = [m for m in mulgas_raw if _is_substantive_mulga(m.get("metin", ""))]
            exc_map: dict[str, list[dict[str, Any]]] = {}
            for r in s.run(
                """
                MATCH (a {is_stub: false})-[:EXCEPTS]-(b {is_stub: false})
                WHERE a.id <> b.id AND size(coalesce(b.metin,'')) >= 60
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
    mulga_mat = embed_questions([m["metin"] for m in mulgas], client, None) if mulgas else None

    # Top-K ve düşük benzerlikli düğümleri blok matris çarpımıyla hızlı hesapla
    tracker.set_phase("D3", "running", "Hard-negative, eksik, çelişen ve alakasız parçalar üretiliyor...", 55.0)

    def get_chunk(nid: str) -> dict[str, Any]:
        nd = node_by_id.get(nid)
        if nd:
            return {"node_id": nd["id"], "name": nd["name"], "norm_id": nd["norm_id"], "text": nd["metin"][:900]}
        return {"node_id": nid, "name": nid, "norm_id": ":".join(nid.split(":")[:2]), "text": ""}

    def _node_to_chunk(nd: dict[str, Any]) -> dict[str, Any]:
        return {"node_id": nd["id"], "name": nd["name"], "norm_id": nd["norm_id"], "text": nd["metin"][:900]}

    def find_negatives(
        q_idx: int,
        forbid_ids: set[str],
        forbid_norms: set[str],
        n_hard: int = 1,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        sims = node_mat @ q_mat[q_idx]
        n_nodes = len(node_index)
        k_top = min(250, n_nodes)
        if k_top < n_nodes:
            top_idx = np.argpartition(-sims, k_top - 1)[:k_top]
            top_idx = top_idx[np.argsort(-sims[top_idx])]
        else:
            top_idx = np.argsort(-sims)

        def _scan_hard(
            indices: np.ndarray,
            picked: list[dict[str, Any]],
            picked_ids: set[str],
            require_diff_norm: bool,
            min_len: int,
        ) -> None:
            for ni in indices:
                if len(picked) >= n_hard:
                    break
                cand = node_index[int(ni)]
                cid = cand["id"]
                if cid in picked_ids or is_lineage(cid, forbid_ids) or is_lineage(cid, picked_ids):
                    continue
                if require_diff_norm and cand["norm_id"] in forbid_norms:
                    continue
                if len(cand.get("metin", "")) < min_len:
                    continue
                picked.append(cand)
                picked_ids.add(cid)

        picked_hard: list[dict[str, Any]] = []
        picked_ids: set[str] = set()

        # 1. Geçiş: top_k=250 içinde farklı norm + soy-ağacı hariç + len>=80
        _scan_hard(top_idx, picked_hard, picked_ids, require_diff_norm=True, min_len=80)
        # 2. Geçiş: yetmediyse tüm korpus sıralamasında farklı norm + soy-ağacı hariç
        if len(picked_hard) < n_hard:
            full_idx = np.argsort(-sims)
            _scan_hard(full_idx, picked_hard, picked_ids, require_diff_norm=True, min_len=80)
            if len(picked_hard) < n_hard:
                _scan_hard(full_idx, picked_hard, picked_ids, require_diff_norm=False, min_len=60)
            if len(picked_hard) < n_hard:
                _scan_hard(full_idx, picked_hard, picked_ids, require_diff_norm=False, min_len=1)

        # En düşük benzerlikli (alakasız) havuzdan soy-ağacı ve seçili hard-negative'ler hariç seç
        k_low = min(120, n_nodes)
        low_idx = np.argpartition(sims, k_low - 1)[:k_low] if k_low < n_nodes else np.arange(n_nodes)
        low_cands = [
            node_index[int(ni)]
            for ni in low_idx
            if not is_lineage(node_index[int(ni)]["id"], forbid_ids)
            and not is_lineage(node_index[int(ni)]["id"], picked_ids)
            and len(node_index[int(ni)].get("metin", "")) >= 60
        ]
        if not low_cands:
            low_cands = [
                node_index[int(ni)]
                for ni in low_idx
                if not is_lineage(node_index[int(ni)]["id"], forbid_ids)
                and node_index[int(ni)]["id"] not in picked_ids
            ]
        pick_low = rng.choice(low_cands) if low_cands else node_index[int(rng.choice(low_idx))]

        return ([_node_to_chunk(nd) for nd in picked_hard], _node_to_chunk(pick_low))

    def find_hard_and_irrelevant(q_idx: int, forbid_ids: set[str], forbid_norms: set[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        hards, irrel = find_negatives(q_idx, forbid_ids, forbid_norms, n_hard=1)
        return hards[0], irrel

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
        gid_set = set(gids)
        gnorms = {":".join(g.split(":")[:2]) for g in gids}
        gold_chunks = [ch for ch in (get_chunk(g) for g in gids) if ch["text"]]
        if not gold_chunks:
            gold_chunks = [
                {
                    "node_id": gids[0] if gids else "NONE",
                    "name": gids[0] if gids else "-",
                    "norm_id": "-",
                    "text": it.get("evidence_quote", ""),
                }
            ]
        # Önce gerçek EXCEPTS komşusu (soy-ağacı hariç), yoksa konuca ilgili gerçek mülga/iptal hüküm, yoksa hard-negative
        conflict_c = None
        for g in gids:
            for ex_nd in exc_map.get(g, []):
                if not is_lineage(ex_nd["id"], gid_set):
                    conflict_c = {
                        "node_id": ex_nd["id"],
                        "name": ex_nd["name"],
                        "norm_id": ex_nd["norm_id"],
                        "text": ex_nd["metin"],
                    }
                    break
            if conflict_c is not None:
                break
        if conflict_c is None and k % 3 == 0 and mulgas and mulga_mat is not None:
            msims = mulga_mat @ q_mat[qi]
            for mi in np.argsort(-msims):
                ml = mulgas[int(mi)]
                if is_lineage(ml["id"], gid_set):
                    continue
                if float(msims[int(mi)]) >= 0.50:
                    conflict_c = {
                        "node_id": ml["id"],
                        "name": _format_mulga_name(ml["name"], ml["durum"]),
                        "norm_id": ml["norm_id"],
                        "text": ml["metin"],
                    }
                break
        if conflict_c is None:
            conflict_c, _ = find_hard_and_irrelevant(qi, gid_set, gnorms)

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
                "injected_chunks": [*gold_chunks, conflict_c],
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
                gid_set = set(gids)
                gnorms = {":".join(g.split(":")[:2]) for g in gids}

                if it["must_abstain"]:
                    # Abstention sorusunda doğru kanıt korpusta yoktur; 3 farklı negatif parça YANLIS olarak etiketlenir
                    hards, irrel_c = find_negatives(qi, set(), set(), n_hard=2)
                    hard_c1 = hards[0]
                    hard_c2 = hards[1] if len(hards) >= 2 else irrel_c
                    triples = [
                        ("YANLIS", "hard_negative", hard_c1),
                        ("YANLIS", "hard_negative_alt", hard_c2),
                        ("YANLIS", "irrelevant", irrel_c),
                    ]
                else:
                    hards, irrel_c = find_negatives(qi, gid_set, gnorms, n_hard=2)
                    hard_c = hards[0]
                    hard_c2 = hards[1] if len(hards) >= 2 else irrel_c

                    gold_chunks = [ch for ch in (get_chunk(g) for g in gids) if ch["text"]]
                    # Tüm sınıflarda tek tip düz metin biçimi (kestirme/shortcut önleme: '[Ad]' öneki yok)
                    full_text = "\n\n".join(ch["text"] for ch in gold_chunks)
                    if not full_text:
                        full_text = it.get("evidence_quote", "")
                    pos_c = {"node_id": gids[0] if gids else "GOLD", "name": " + ".join(gids), "text": full_text[:1800]}

                    # BELIRSIZ: çok düğümlüde eksik hop; uzun tek düğümde '[...]' olmadan gerçek kırpma;
                    # kısa tek düğümde (<120 krk) çelişen/karışık bağlam
                    if len(gold_chunks) >= 2 and gold_chunks[0]["text"] != pos_c["text"]:
                        c0 = gold_chunks[0]
                        amb_c = {"node_id": c0["node_id"], "name": c0["name"], "text": c0["text"]}
                        amb_kind = "missing_hop"
                    else:
                        c0 = gold_chunks[0] if gold_chunks else pos_c
                        if len(c0["text"].strip()) >= 120:
                            partial_txt = _truncate_partial(c0["text"])
                            amb_c = {"node_id": c0["node_id"], "name": c0["name"], "text": partial_txt}
                            amb_kind = "truncated_partial"
                        else:
                            conflict_alt = hard_c2 if (qi % 2 == 0) else hard_c
                            mixed_txt = f"{c0['text']}\n\n{conflict_alt['text']}"[:1800]
                            amb_c = {
                                "node_id": f"{c0['node_id']}+{conflict_alt['node_id']}",
                                "name": f"{c0['name']} + {conflict_alt['name']}",
                                "text": mixed_txt,
                            }
                            amb_kind = "conflicting_partial"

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
