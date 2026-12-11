"""Adım D5 Katman 3 & 4 – Derin Muhakeme Onarımı, Sahte Negatif Temizliği ve Akademik Kalite Metrikleri (v1.1_clean).

1. Katman 1 + Katman 2'de bayraklanan (düşük reranker skoru, Laya/Clef DESTEKSIZ veya
   quote_not_verified) soruları `deepseek-v4.1-flash` ile derin denetimden geçirir:
     - `KEEP`   : Geçerli (ör. değişiklik tarihçesi metninden alıntı),
     - `REPAIR` : Dayanak metne %100 sadık olacak şekilde onarılır,
     - `DROP`   : Kurtarılamaz -> D2 yedek havuzundaki yüksek uzlaşılı soruyla değiştirilir.
2. `qwen3-reranker-8b` ile tespit edilen Sahte Negatifleri (`neg_score >= 0.85`)
   Dayanıklılık Testi ve İP4 LoRA üçlülerinde temizler; 156 kısa/boş LoRA parçasını zenginleştirir.
3. Tez için uluslararası standart istatistikleri hesaplar:
     - Jüriler arası **Cohen's Kappa (κ)** ve **Krippendorff's Alpha (α)**,
     - `qwen3-reranker-8b` **Gold vs. Hard-Negative ROC-AUC** ve dağılım yüzdelikleri,
     - Temizlenmiş `v1.1_clean` veri setleri ve zenginleştirilmiş `d4_human_audit_gold_test_500.csv`.

Çıktılar:
  - `ip2_dataset/data/d5_l3_repairs.jsonl` (kayıpsız checkpoint)
  - `ip2_dataset/data/d5_quality_report.json` (tez tablo metrikleri)
  - Temizlenmiş `dataset_qa_5000.jsonl`, `dataset_robustness_test_500.jsonl`,
    `dataset_ip4_lora_train_12000.jsonl`, `dataset_ip4_lora_val_1500.jsonl`,
    `d4_human_audit_gold_test_500.csv`
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import os
import random
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
ROB_PATH = DATA_DIR / "dataset_robustness_test_500.jsonl"
LORA_TRAIN_PATH = DATA_DIR / "dataset_ip4_lora_train_12000.jsonl"
LORA_VAL_PATH = DATA_DIR / "dataset_ip4_lora_val_1500.jsonl"
NODE_INDEX_PATH = DATA_DIR / "d0_node_index.json"
NODE_EMB_PATH = DATA_DIR / "d0_node_embeddings.npy"

VAL_GEMMA_PATH = DATA_DIR / "d2_val_gemma.jsonl"
VAL_QWEN_PATH = DATA_DIR / "d2_val_qwen.jsonl"
VAL_DS_PATH = DATA_DIR / "d2_val_deepseek.jsonl"

L1_AUDIT_PATH = DATA_DIR / "d5_layer1_audit.json"
L2_RERANK_PATH = DATA_DIR / "d5_l2_rerank.jsonl"
L2_LAYA_PATH = DATA_DIR / "d5_l2_laya.jsonl"
L2_CLEF_PATH = DATA_DIR / "d5_l2_clef.jsonl"
L2_SUMMARY_PATH = DATA_DIR / "d5_layer2_summary.json"

L3_REPAIRS_PATH = DATA_DIR / "d5_l3_repairs.jsonl"
OUT_QUALITY_REPORT = DATA_DIR / "d5_quality_report.json"
CSV_TEST_PATH = DATA_DIR / "d4_human_audit_gold_test_500.csv"

SYSTEM_PROMPT_REPAIR = """Sen Türkiye Savunma Sanayii mevzuatı veri seti baş denetçisisin.
Sana önceki denetim katmanlarında şüpheli bayrak almış soru-cevap kayıtları ve gerçek mevzuat dayanak metinleri verilecek.

Her kayıt için kesin 3 karardan birini ver:
- "KEEP": Soru ve cevap verilen mevzuat metniyle tamamen tutarlı ve geçerli (yanlış alarm).
- "REPAIR": Soru iyi ama cevapta ufak eksiklik/hata/ifade sorunu var -> `repaired_question` ve `repaired_answer` alanlarını YALNIZCA verilen mevzuat metnine %100 sadık kalarak düzelt.
- "DROP": Soru verilen metinle hiç yanıtlanamıyor, uydurma veya kurtarılamayacak derecede bozuk.

SADECE şu JSON nesnesini döndür:
{
  "results": [
    {
      "id": "Q_...",
      "action": "KEEP" | "REPAIR" | "DROP",
      "repaired_question": "...",
      "repaired_answer": "...",
      "reason": "En fazla 1 kısa cümle"
    }
  ]
}"""


def read_jsonl_map(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return out
    for ln in path.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if "id" in obj:
                out[obj["id"]] = obj
        except Exception:
            continue
    return out


def cohen_kappa(y1: list[int], y2: list[int]) -> tuple[float, float, float]:
    """İkili veya çok sınıflı (y1, y2) için (observed_agreement, cohen_kappa, gwet_ac1) hesaplar."""
    n = len(y1)
    if n == 0:
        return 0.0, 0.0, 0.0
    agree = sum(1 for a, b in zip(y1, y2) if a == b)
    po = agree / n
    labels = sorted(set(y1) | set(y2))
    pe = sum((y1.count(c) / n) * (y2.count(c) / n) for c in labels)
    kap = 1.0 if pe >= 1.0 else (po - pe) / (1.0 - pe)
    # Gwet's AC1 (yüksek sınıf dengesizliğinde Kappa paradoksuna dayanıklı metrik)
    k = max(2, len(labels))
    pi_vals = [((y1.count(c) + y2.count(c)) / (2.0 * n)) for c in labels]
    pe_ac1 = (1.0 / (k - 1)) * sum(p * (1.0 - p) for p in pi_vals)
    ac1 = 1.0 if pe_ac1 >= 1.0 else (po - pe_ac1) / (1.0 - pe_ac1)
    return round(po, 4), round(kap, 4), round(ac1, 4)


def krippendorff_alpha_nominal(units: list[list[int]]) -> float:
    """Değişken sayıda puanlayıcılı (2-3 hakem) birimler için nominal Krippendorff's Alpha hesaplar."""
    # Her birim: [label1, label2, ...] (len >= 2)
    valid = [u for u in units if len(u) >= 2]
    if not valid:
        return 0.0
    total_vals: Counter[int] = Counter()
    do_num = 0.0
    do_den = 0.0
    for u in valid:
        m = len(u)
        c = Counter(u)
        for k, v in c.items():
            total_vals[k] += v
        # Birim içi uyuşmazlık çiftleri
        disagree_pairs = sum(v * (m - v) for v in c.values())
        do_num += disagree_pairs / (m - 1)
        do_den += m
    if do_den == 0:
        return 0.0
    do = do_num / do_den
    n_tot = sum(total_vals.values())
    if n_tot <= 1:
        return 0.0
    de = sum(v * (n_tot - v) for v in total_vals.values()) / (n_tot * (n_tot - 1))
    if de == 0:
        return 1.0
    return round(1.0 - (do / de), 4)


def compute_roc_auc(pos_scores: list[float], neg_scores: list[float]) -> float:
    """Mann-Whitney U üzerinden tam ROC-AUC hesaplar (dış paket gerektirmez)."""
    if not pos_scores or not neg_scores:
        return 0.0
    combined = [(s, 1) for s in pos_scores] + [(s, 0) for s in neg_scores]
    combined.sort(key=lambda x: x[0])
    # Eşit skorlara ortalama sıra (tie-aware)
    n = len(combined)
    rank_sum_pos = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            if combined[k][1] == 1:
                rank_sum_pos += avg_rank
        i = j + 1
    n_pos = len(pos_scores)
    n_neg = len(neg_scores)
    u = rank_sum_pos - (n_pos * (n_pos + 1) / 2.0)
    return round(u / (n_pos * n_neg), 4)


def _norm_q(text: str) -> str:
    return " ".join((text or "").lower().split())


def _has_target_spoiler(item: dict[str, Any]) -> bool:
    gids = item.get("gold_node_ids") or []
    if len(gids) < 2:
        return False
    q = item.get("question", "")
    p1 = gids[0].split(":")
    if len(p1) < 2:
        return False
    for gid in gids[1:]:
        p2 = gid.split(":")
        if len(p2) >= 2 and p2[1] != p1[1]:
            norm_no = p2[1].replace("_", "/")
            if re.search(rf"\b{re.escape(norm_no)}\b", q):
                return True
    return False


def _load_neo4j_context(node_ids: set[str]) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Canlı Neo4j erişilebilirse tam düğüm metinleri ve is_stub=false ID kümesini döner."""
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        return {}, set()
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    full_nodes: dict[str, dict[str, Any]] = {}
    real_ids: set[str] = set()
    try:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(uri, auth=(user, password))
        try:
            with driver.session() as s:
                real_ids = {
                    r["id"]
                    for r in s.run("MATCH (n:Entity {is_stub: false}) RETURN n.id AS id")
                }
                id_list = sorted(node_ids)
                for i in range(0, len(id_list), 1000):
                    chunk = id_list[i : i + 1000]
                    for r in s.run(
                        """
                        MATCH (n:Entity)
                        WHERE n.id IN $ids
                        RETURN n.id AS id, n.name AS name, n.norm_id AS norm_id, coalesce(n.metin, '') AS metin
                        """,
                        ids=chunk,
                    ):
                        full_nodes[r["id"]] = dict(r)
        finally:
            driver.close()
    except Exception as e:
        print(f"  [L3 WARN] Neo4j tam metin yüklenemedi, d0_node_index fallback kullanılıyor: {e}", flush=True)
    return full_nodes, real_ids


def _slice_node_text(text: str, evidence_quote: str, budget: int) -> str:
    """Metin bütçeye sığıyorsa kesmeden döndürür; aşıyorsa evidence_quote penceresini korur."""
    if len(text) <= budget:
        return text
    eq = (evidence_quote or "").strip()
    if eq:
        anchor = eq.split("...")[0].strip()[:48]
        if len(anchor) >= 12:
            pos = text.lower().find(anchor.lower())
            if pos >= 0:
                if pos + len(anchor) <= budget:
                    return text[:budget]
                head_len = min(400, budget // 4)
                win_budget = max(200, budget - head_len - 7)
                start = max(head_len, pos - win_budget // 3)
                end = min(len(text), start + win_budget)
                start = max(head_len, end - win_budget)
                return text[:head_len] + " [...] " + text[start:end]
    return text[:budget]


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker, global_limit=4)

    qa = [json.loads(ln) for ln in QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    qa_by_id = {x["id"]: x for x in qa}
    raw_qa = [json.loads(ln) for ln in RAW_QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    node_index = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
    node_by_id = {n["id"]: n for n in node_index}

    needed_ids = {gid for it in qa for gid in (it.get("gold_node_ids") or [])} | {
        gid for it in raw_qa for gid in (it.get("gold_node_ids") or [])
    }
    neo4j_nodes, real_ids = _load_neo4j_context(needed_ids)

    def get_node_info(gid: str) -> dict[str, Any] | None:
        nd = neo4j_nodes.get(gid)
        if nd and (nd.get("metin") or "").strip():
            return nd
        return node_by_id.get(gid) or nd

    l1 = json.loads(L1_AUDIT_PATH.read_text(encoding="utf-8"))
    l2_sum = json.loads(L2_SUMMARY_PATH.read_text(encoding="utf-8"))
    rr_map = read_jsonl_map(L2_RERANK_PATH)
    ly_map = read_jsonl_map(L2_LAYA_PATH)
    cl_map = read_jsonl_map(L2_CLEF_PATH)

    g_map = read_jsonl_map(VAL_GEMMA_PATH)
    q_map = read_jsonl_map(VAL_QWEN_PATH)
    d_map = read_jsonl_map(VAL_DS_PATH)

    # 1) Katman 3 onarım kuyruğu:
    #    - Katman 1 hard_error_flagged_ids
    #    - Katman 2 flagged_ids_layer2 (gold_score < 0.35 veya Laya/Clef DESTEKSIZ)
    #    - Gold Test içinde Clef/Laya KISMEN veya gold_score < 0.45 olanlar
    repair_ids: set[str] = set(l1.get("hard_error_flagged_ids", [])) | set(l2_sum.get("flagged_ids_layer2", []))
    for it in qa:
        if it["split"] == "test" and not it["must_abstain"]:
            rr = rr_map.get(it["id"], {})
            cl = cl_map.get(it["id"], {})
            if rr.get("gold_score", 1.0) < 0.45 or cl.get("choice") in ("KISMEN", "DESTEKSIZ"):
                repair_ids.add(it["id"])
    # Sadece mevcut 5.000 içindekiler
    repair_list = [qa_by_id[qid] for qid in sorted(repair_ids) if qid in qa_by_id and not qa_by_id[qid]["must_abstain"]]

    rep_exist = read_jsonl_map(L3_REPAIRS_PATH)
    rep_pending = [it for it in repair_list if it["id"] not in rep_exist]
    print(f"[KATMAN 3 BAŞLIYOR] Toplam bayraklı denetim kuyruğu={len(repair_list)} | Kalan={len(rep_pending)}", flush=True)
    tracker.set_phase("D5_L3", "running", f"Katman 3 derin onarım: {len(rep_exist)}/{len(repair_list)}", 10.0)

    def gold_text_for(it: dict[str, Any], max_chars: int = 6000) -> str:
        gids = it.get("gold_node_ids", [])
        per_node_budget = max(2500, max_chars // max(1, len(gids)))
        eq = it.get("evidence_quote") or ""
        parts = []
        for gid in gids:
            nd = get_node_info(gid)
            if nd and nd.get("metin"):
                txt = _slice_node_text(nd["metin"], eq, per_node_budget)
                parts.append(f"[{nd['id']} | {nd.get('name') or gid}] {txt}")
        if not parts and eq:
            parts.append(eq)
        return "\n".join(parts)[:max_chars]

    batches = [rep_pending[i : i + 5] for i in range(0, len(rep_pending), 5)]
    lock = threading.Lock()
    done_l3 = {"n": len(rep_exist)}

    def run_repair_batch(batch: list[dict[str, Any]]) -> None:
        payload = [
            {
                "id": it["id"],
                "category": it["category"],
                "question": it["question"],
                "expected_answer": it["expected_answer"],
                "evidence_text": gold_text_for(it),
            }
            for it in batch
        ]
        user_p = f"Derin hukuki denetim ({len(payload)} kayıt):\n" + json.dumps(payload, ensure_ascii=False)
        try:
            res = client.chat_json(
                model="deepseek-v4.1-flash",
                system_prompt=SYSTEM_PROMPT_REPAIR,
                user_prompt=user_p,
                max_tokens=3072,
                temperature=0.0,
                thinking=False,
                seed=2026,
            )
            rlist = res.get("results") or res.get("items") or []
            pmap = {str(r.get("id")): r for r in rlist if isinstance(r, dict) and r.get("id")}
            with lock:
                with L3_REPAIRS_PATH.open("a", encoding="utf-8") as f:
                    for it in batch:
                        r = pmap.get(it["id"])
                        if not r:
                            continue
                        rec = {
                            "id": it["id"],
                            "action": str(r.get("action") or "KEEP").upper(),
                            "repaired_question": str(r.get("repaired_question") or "").strip(),
                            "repaired_answer": str(r.get("repaired_answer") or "").strip(),
                            "reason": str(r.get("reason") or "").strip(),
                        }
                        rep_exist[rec["id"]] = rec
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                done_l3["n"] += len(batch)
                pct = 100.0 * done_l3["n"] / max(1, len(repair_list))
                msg = f"Katman 3 derin onarım: {done_l3['n']}/{len(repair_list)}"
                tracker.set_phase("D5_L3", "running", msg, pct)
                print(f"  [L3] {msg}", flush=True)
        except Exception as e:
            print(f"  [L3 ERR]: {e}", flush=True)

    if batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(run_repair_batch, b) for b in batches]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    # 2) Onarım / değiştirme kararlarını 5.000 QA'ya uygula (DROP olanları D1 yedek havuzdan tamamla!)
    used_ids = set(qa_by_id.keys())
    drop_ids = {qid for qid, r in rep_exist.items() if r.get("action") == "DROP"}
    active_q_norms: set[str] = {
        _norm_q(x["question"]) for x in qa if x["id"] not in drop_ids
    }
    reserve_pool: list[dict[str, Any]] = []
    reserve_seen_q_norms: set[str] = set()
    for obj in raw_qa:
        if obj["id"] in used_ids or obj["must_abstain"]:
            continue
        q_txt = (obj.get("question") or "").strip()
        a_txt = (obj.get("expected_answer") or "").strip()
        gids = obj.get("gold_node_ids") or []
        if len(q_txt) < 25 or len(a_txt) < 25 or not gids:
            continue
        if "yeterli bilgi bulunmamaktadır" in a_txt.lower():
            continue
        if not obj.get("quote_verified", False):
            continue
        if obj.get("category") in ("multi_hop", "law_regulation") and _has_target_spoiler(obj):
            continue
        if real_ids and any(g not in real_ids for g in gids):
            continue
        qn = _norm_q(q_txt)
        if qn in active_q_norms or qn in reserve_seen_q_norms:
            continue
        # Çapraz jüri puanını hesapla
        gen = obj.get("generator_model", "")
        js = []
        if gen != "gemma-4-31b" and obj["id"] in g_map:
            js.append(g_map[obj["id"]])
        if gen != "qwen3.8-flash-next" and obj["id"] in q_map:
            js.append(q_map[obj["id"]])
        if gen != "deepseek-v4.1-flash" and obj["id"] in d_map:
            js.append(d_map[obj["id"]])
        if len(js) >= 2 and all(j.get("verdict") == "PASS" for j in js):
            cand = dict(obj)
            cand["dual_consensus_pass"] = True
            cand["consensus_score"] = round(sum(int(j.get("overall_score", 4)) for j in js) / len(js), 2)
            cand["gemma_score"] = g_map[obj["id"]].get("overall_score") if obj["id"] in g_map else None
            cand["qwen_score"] = q_map[obj["id"]].get("overall_score") if obj["id"] in q_map else None
            cand["deepseek_score"] = d_map[obj["id"]].get("overall_score") if obj["id"] in d_map else None
            reserve_seen_q_norms.add(qn)
            reserve_pool.append(cand)
    reserve_pool.sort(key=lambda x: x["consensus_score"], reverse=True)
    reserve_by_sp_cat: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in reserve_pool:
        reserve_by_sp_cat.setdefault((r["split"], r["category"]), []).append(r)

    action_counts: Counter[str] = Counter()
    replaced_count = 0
    replaced_map: dict[str, dict[str, Any]] = {}
    used_reserve_ids: set[str] = set()
    cleaned_qa: list[dict[str, Any]] = []
    for it in qa:
        qid = it["id"]
        rr = rr_map.get(qid)
        ly = ly_map.get(qid)
        cl = cl_map.get(qid)
        it["rerank_gold_score"] = rr["gold_score"] if rr else None
        it["laya_destek"] = ly["choice"] if ly else None
        it["laya_prob_destekli"] = ly["prob_destekli"] if ly else None
        it["clef_destek"] = cl["choice"] if cl else None
        it["clef_prob_destekli"] = cl["prob_destekli"] if cl else None

        rep = rep_exist.get(qid)
        if rep:
            act = rep["action"]
            action_counts[act] += 1
            if act == "REPAIR" and len(rep["repaired_answer"]) >= 25:
                if len(rep["repaired_question"]) >= 20:
                    it["question"] = rep["repaired_question"]
                    active_q_norms.add(_norm_q(it["question"]))
                it["expected_answer"] = rep["repaired_answer"]
                it["audit_status"] = "repaired"
                # Onarım sonrası metin değiştiği için eski L2 skorları geçersizdir; yeniden skorlama için sıfırla
                it["rerank_gold_score"] = None
                it["laya_destek"] = None
                it["laya_prob_destekli"] = None
                it["clef_destek"] = None
                it["clef_prob_destekli"] = None
                cleaned_qa.append(it)
            elif act == "DROP":
                # Yedek havuzdan aynı split+kategori (yoksa aynı split) benzersiz temiz soru koy
                rep_item = None
                for cand in reserve_by_sp_cat.get((it["split"], it["category"]), []):
                    if cand["id"] not in used_reserve_ids and _norm_q(cand["question"]) not in active_q_norms:
                        rep_item = cand
                        break
                if rep_item is None:
                    for (sp, _), lst in reserve_by_sp_cat.items():
                        if sp != it["split"]:
                            continue
                        for cand in lst:
                            if cand["id"] not in used_reserve_ids and _norm_q(cand["question"]) not in active_q_norms:
                                rep_item = cand
                                break
                        if rep_item is not None:
                            break
                if rep_item is not None:
                    used_reserve_ids.add(rep_item["id"])
                    active_q_norms.add(_norm_q(rep_item["question"]))
                    r_rr = rr_map.get(rep_item["id"])
                    r_ly = ly_map.get(rep_item["id"])
                    r_cl = cl_map.get(rep_item["id"])
                    rep_item["rerank_gold_score"] = r_rr["gold_score"] if r_rr else None
                    rep_item["laya_destek"] = r_ly["choice"] if r_ly else None
                    rep_item["laya_prob_destekli"] = r_ly["prob_destekli"] if r_ly else None
                    rep_item["clef_destek"] = r_cl["choice"] if r_cl else None
                    rep_item["clef_prob_destekli"] = r_cl["prob_destekli"] if r_cl else None
                    rep_item["audit_status"] = "replaced_from_reserve"
                    cleaned_qa.append(rep_item)
                    replaced_map[qid] = rep_item
                    replaced_count += 1
                else:
                    it["audit_status"] = "flagged_kept_no_reserve"
                    cleaned_qa.append(it)
            else:
                it["audit_status"] = "verified_keep"
                cleaned_qa.append(it)
        else:
            it["audit_status"] = "passed_all_layers"
            cleaned_qa.append(it)

    with QA_PATH.open("w", encoding="utf-8") as f:
        for it in cleaned_qa:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")

    # 3) Sahte Negatif (False Negative: neg_score >= 0.85) + Kısa/Boş LoRA Parçası Temizliği
    tracker.set_phase("D5_L4", "running", "Sahte negatifler ve kısa LoRA parçaları temizleniyor + Kappa/Alpha/ROC-AUC hesaplanıyor...", 75.0)
    rng = random.Random(2026)
    fn_set = set(l2_sum.get("false_negative_qa_ids", []))
    good_pool = [n for n in node_index if len(n.get("metin", "")) >= 140]
    nodes_by_norm: dict[str, list[dict[str, Any]]] = {}
    for n in node_index:
        if len((n.get("metin") or "").strip()) >= 60:
            nodes_by_norm.setdefault(n.get("norm_id", ""), []).append(n)
    cleaned_qa_by_id = {x["id"]: x for x in cleaned_qa}

    def pick_clean_negative(
        forbid_norms: set[str],
        forbid_node_ids: set[str] | None = None,
        forbid_texts: set[str] | None = None,
    ) -> dict[str, Any]:
        fnids = forbid_node_ids or set()
        ftxts = forbid_texts or set()
        for _ in range(60):
            cand = rng.choice(good_pool)
            txt = cand["metin"][:900]
            if cand["norm_id"] not in forbid_norms and cand["id"] not in fnids and txt.strip() not in ftxts:
                return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": txt}
        for cand in good_pool:
            txt = cand["metin"][:900]
            if cand["norm_id"] not in forbid_norms and cand["id"] not in fnids and txt.strip() not in ftxts:
                return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": txt}
        for cand in good_pool:
            txt = cand["metin"][:900]
            if cand["id"] not in fnids and txt.strip() not in ftxts:
                return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": txt}
        cand = rng.choice(good_pool)
        return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": cand["metin"][:900]}

    def make_dogru_chunk(q_obj: dict[str, Any]) -> tuple[str, str]:
        gids = q_obj.get("gold_node_ids") or []
        gid = gids[0] if gids else ""
        nd = get_node_info(gid) if gid else None
        if nd and len((nd.get("metin") or "").strip()) >= 35:
            return gid, f"[{nd.get('name') or gid}] {nd['metin'][:900]}"
        eq = (q_obj.get("evidence_quote") or q_obj.get("expected_answer") or "").strip()[:450]
        if nd and (nd.get("metin") or "").strip():
            combined = f"[{nd.get('name') or gid}] {nd['metin'].strip()}"
            if len(combined) >= 35:
                return gid, combined
        return gid, f"[{gid}] {eq}"

    def make_belirsiz_chunk(
        q_obj: dict[str, Any] | None,
        avoid_texts: set[str],
        avoid_node_ids: set[str],
    ) -> tuple[str, str, str]:
        """BELIRSIZ için asla tam altın kanıt sızdırmadan kısmi veya komşu bağlam üretir."""
        gids = (q_obj.get("gold_node_ids") or []) if q_obj else []
        gnorms = {":".join(g.split(":")[:2]) for g in gids}
        if len(gids) >= 2:
            nd0 = get_node_info(gids[0])
            if nd0 and len((nd0.get("metin") or "").strip()) >= 45:
                txt = nd0["metin"][:900]
                if txt.strip() not in avoid_texts:
                    return gids[0], txt, "missing_hop"
        if gids:
            nd0 = get_node_info(gids[0])
            raw = (nd0.get("metin") or "").strip() if nd0 else ""
            if len(raw) >= 80:
                cut = max(40, min(len(raw) // 2, 420))
                partial = f"{raw[:cut]} [...]"
                if partial.strip() not in avoid_texts:
                    return gids[0], partial, "truncated_partial"
        for gn in sorted(gnorms):
            cands = nodes_by_norm.get(gn, [])
            for cand in cands:
                if cand["id"] in gids or cand["id"] in avoid_node_ids:
                    continue
                raw = cand["metin"].strip()
                cut = max(45, min(len(raw) // 2, 420))
                txt = f"{raw[:cut]} [...]"
                if txt.strip() not in avoid_texts:
                    return cand["id"], txt, "same_norm_partial"
        for _ in range(40):
            cand = rng.choice(good_pool)
            if cand["id"] in gids or cand["id"] in avoid_node_ids:
                continue
            raw = cand["metin"].strip()
            cut = max(45, min(len(raw) // 2, 420))
            txt = f"{raw[:cut]} [...]"
            if txt.strip() not in avoid_texts:
                return cand["id"], txt, "partial_context"
        cand = rng.choice(good_pool)
        return cand["id"], f"{cand['metin'][:300]} [...]", "partial_context"

    def make_rob_chunk_dict(gid: str, q_obj: dict[str, Any], truncate_half: bool = False) -> dict[str, Any]:
        nd = get_node_info(gid)
        norm_id = (nd.get("norm_id") if nd else None) or ":".join(gid.split(":")[:2])
        name = (nd.get("name") if nd else None) or gid
        raw = ((nd.get("metin") if nd else None) or q_obj.get("evidence_quote") or q_obj.get("expected_answer", "")).strip()
        if truncate_half and len(raw) >= 80:
            cut = max(40, min(len(raw) // 2, 450))
            txt = f"{raw[:cut]} [...]"
        else:
            txt = raw[:900]
        return {"node_id": gid, "name": name, "norm_id": norm_id, "text": txt}

    # 3A) Dayanıklılık Testi'ndeki sahte negatifleri temizle + DROP edilen soruları yeni karşılıklarıyla senkronize et
    rob = [json.loads(ln) for ln in ROB_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rob_fn_fixed = 0
    for rec in rob:
        if rec["source_qa_id"] in replaced_map:
            new_q = replaced_map[rec["source_qa_id"]]
            rec["source_qa_id"] = new_q["id"]
            if "category" in rec:
                rec["category"] = new_q["category"]
            rec["question"] = new_q["question"]
            rec["expected_answer"] = new_q["expected_answer"]
            rec["gold_node_ids"] = new_q.get("gold_node_ids", [])
            new_gids = rec["gold_node_ids"]
            new_gnorms = {":".join(g.split(":")[:2]) for g in new_gids}
            scen = rec.get("robustness_scenario", "")
            if scen == "missing_chunk" and new_gids:
                rec["injected_chunks"] = [
                    make_rob_chunk_dict(new_gids[0], new_q, truncate_half=(len(new_gids) < 2))
                ]
            elif scen == "conflicting_chunk" and new_gids:
                chunks = list(rec.get("injected_chunks") or [])
                gold_c = make_rob_chunk_dict(new_gids[0], new_q, truncate_half=False)
                if len(chunks) >= 2:
                    c2 = chunks[1]
                    if c2.get("node_id") in new_gids:
                        c2 = pick_clean_negative(new_gnorms, set(new_gids))
                    rec["injected_chunks"] = [gold_c, c2]
                else:
                    rec["injected_chunks"] = [gold_c, pick_clean_negative(new_gnorms, set(new_gids))]
            elif scen in ("wrong_chunk", "irrelevant_result"):
                chunks = rec.get("injected_chunks") or []
                if not chunks or chunks[0].get("node_id") in new_gids or chunks[0].get("norm_id") in new_gnorms:
                    rec["injected_chunks"] = [pick_clean_negative(new_gnorms, set(new_gids))]
        if rec["robustness_scenario"] == "wrong_chunk" and rec["source_qa_id"] in fn_set:
            gids = rec.get("gold_node_ids") or []
            gnorms = {":".join(g.split(":")[:2]) for g in gids}
            rec["injected_chunks"] = [pick_clean_negative(gnorms, set(gids))]
            rob_fn_fixed += 1
        src_q = cleaned_qa_by_id.get(rec["source_qa_id"])
        if src_q:
            rec["question"] = src_q["question"]
            rec["expected_answer"] = src_q["expected_answer"]
    with ROB_PATH.open("w", encoding="utf-8") as f:
        for rec in rob:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 3B) İP4 LoRA Train & Val üçlülerinde sahte negatif + kısa/boş metin temizliği + DROP senkronizasyonu + çelişki giderimi
    lora_fixes = {
        "train_fn_fixed": 0,
        "train_short_fixed": 0,
        "train_label_conflicts_fixed": 0,
        "val_fn_fixed": 0,
        "val_short_fixed": 0,
        "val_label_conflicts_fixed": 0,
    }
    for sp_key, path in (("train", LORA_TRAIN_PATH), ("val", LORA_VAL_PATH)):
        rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for r in rows:
            if r["source_qa_id"] in replaced_map:
                new_q = replaced_map[r["source_qa_id"]]
                r["source_qa_id"] = new_q["id"]
                r["question"] = new_q["question"]
                new_gids = new_q.get("gold_node_ids") or []
                new_gnorms = {":".join(g.split(":")[:2]) for g in new_gids}
                if r["label"] == "DOGRU" and new_gids:
                    gid, txt = make_dogru_chunk(new_q)
                    r["chunk_node_id"] = gid
                    r["chunk_text"] = txt
                elif r["label"] == "BELIRSIZ":
                    _, dogru_txt = make_dogru_chunk(new_q)
                    nid, txt, nkind = make_belirsiz_chunk(new_q, {dogru_txt.strip()}, set())
                    r["chunk_node_id"] = nid
                    r["chunk_text"] = txt
                    r["negative_kind"] = nkind
                elif r["label"] == "YANLIS":
                    c_norm = ":".join((r.get("chunk_node_id") or "").split(":")[:2])
                    if r.get("chunk_node_id") in new_gids or c_norm in new_gnorms:
                        cn = pick_clean_negative(new_gnorms, set(new_gids))
                        r["chunk_node_id"] = cn["node_id"]
                        r["chunk_text"] = cn["text"]
                        r["negative_kind"] = "cleaned_negative"
            src_q = cleaned_qa_by_id.get(r["source_qa_id"])
            if src_q:
                r["question"] = src_q["question"]
            if r["label"] == "YANLIS" and r["source_qa_id"] in fn_set:
                gids = src_q.get("gold_node_ids", []) if src_q else []
                gnorms = {":".join(g.split(":")[:2]) for g in gids}
                cn = pick_clean_negative(gnorms, set(gids))
                r["chunk_node_id"] = cn["node_id"]
                r["chunk_text"] = cn["text"]
                r["negative_kind"] = "cleaned_negative"
                lora_fixes[f"{sp_key}_fn_fixed"] += 1
            if len((r.get("chunk_text") or "").strip()) < 35:
                gids = src_q.get("gold_node_ids", []) if src_q else []
                gnorms = {":".join(g.split(":")[:2]) for g in gids}
                if r["label"] == "DOGRU" and src_q:
                    gid, txt = make_dogru_chunk(src_q)
                    if gid:
                        r["chunk_node_id"] = gid
                    r["chunk_text"] = txt
                elif r["label"] == "BELIRSIZ":
                    _, dogru_txt = make_dogru_chunk(src_q) if src_q else ("", "")
                    nid, txt, nkind = make_belirsiz_chunk(
                        src_q, {dogru_txt.strip()}, {r.get("chunk_node_id") or ""}
                    )
                    r["chunk_node_id"] = nid
                    r["chunk_text"] = txt
                    r["negative_kind"] = nkind
                else:
                    cn = pick_clean_negative(gnorms, set(gids))
                    r["chunk_node_id"] = cn["node_id"]
                    r["chunk_text"] = cn["text"]
                lora_fixes[f"{sp_key}_short_fixed"] += 1

        # Yazım öncesi (question, chunk_text) bazlı çelişkili etiketleri tespit edip gider
        by_q: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_q.setdefault(r["question"].strip(), []).append(r)
        for q_key, q_rows in by_q.items():
            by_chunk: dict[str, list[dict[str, Any]]] = {}
            for r in q_rows:
                by_chunk.setdefault((r.get("chunk_text") or "").strip(), []).append(r)
            used_texts = {(r.get("chunk_text") or "").strip() for r in q_rows}
            used_nids = {r.get("chunk_node_id") or "" for r in q_rows}
            for c_txt, grp in by_chunk.items():
                labels = {r["label"] for r in grp}
                if len(labels) <= 1:
                    continue
                if "DOGRU" in labels:
                    keep_label = "DOGRU"
                elif "BELIRSIZ" in labels:
                    keep_label = "BELIRSIZ"
                else:
                    keep_label = grp[0]["label"]
                for r in grp:
                    if r["label"] == keep_label:
                        continue
                    src_q = cleaned_qa_by_id.get(r["source_qa_id"])
                    gids = src_q.get("gold_node_ids", []) if src_q else []
                    gnorms = {":".join(g.split(":")[:2]) for g in gids}
                    cur_norm = ":".join((r.get("chunk_node_id") or "").split(":")[:2])
                    if r["label"] == "BELIRSIZ":
                        nid, txt, nkind = make_belirsiz_chunk(src_q, used_texts, used_nids)
                        r["chunk_node_id"] = nid
                        r["chunk_text"] = txt
                        r["negative_kind"] = nkind
                        used_texts.add(txt.strip())
                        used_nids.add(nid)
                    else:
                        cn = pick_clean_negative(gnorms | ({cur_norm} if cur_norm else set()), used_nids, used_texts)
                        r["chunk_node_id"] = cn["node_id"]
                        r["chunk_text"] = cn["text"]
                        r["negative_kind"] = "cleaned_conflict_negative"
                        used_texts.add(cn["text"].strip())
                        used_nids.add(cn["node_id"])
                    lora_fixes[f"{sp_key}_label_conflicts_fixed"] += 1

        # Son doğrulama: aynı (question, chunk_text) çifti asla farklı etiketlerle yazılmamalı
        pair_labels: dict[tuple[str, str], set[str]] = {}
        for r in rows:
            pair_labels.setdefault((r["question"].strip(), (r.get("chunk_text") or "").strip()), set()).add(r["label"])
        remaining_conflicts = sum(1 for lbls in pair_labels.values() if len(lbls) > 1)
        assert remaining_conflicts == 0, f"{sp_key} LoRA setinde {remaining_conflicts} çelişkili (question, chunk_text) etiketi kaldı!"

        with path.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 4) Akademik İstatistikler: Cohen's Kappa, Gwet's AC1, Krippendorff's Alpha, ROC-AUC!
    all_raw_ids = sorted(set(g_map.keys()) | set(q_map.keys()) | set(d_map.keys()))

    def bin_verdict(m: dict[str, dict[str, Any]], qid: str) -> int:
        return 1 if m[qid].get("verdict") == "PASS" else 0

    pairs_stats: dict[str, Any] = {}
    for pname, m1, m2 in (
        ("gemma_vs_qwen", g_map, q_map),
        ("gemma_vs_deepseek", g_map, d_map),
        ("qwen_vs_deepseek", q_map, d_map),
    ):
        common = [qid for qid in all_raw_ids if qid in m1 and qid in m2]
        y1 = [bin_verdict(m1, qid) for qid in common]
        y2 = [bin_verdict(m2, qid) for qid in common]
        po, kap, ac1 = cohen_kappa(y1, y2)
        pairs_stats[pname] = {"n": len(common), "observed_agreement": po, "cohen_kappa": kap, "gwet_ac1": ac1}

    # Laya vs Clef (Gold Test üzerinde iki farklı ayırt edici karar modeli uyumu!)
    lc_common = [qid for qid in cl_map if qid in ly_map]
    ly_bin = [1 if ly_map[qid]["choice"] == "DESTEKLI" else 0 for qid in lc_common]
    cl_bin = [1 if cl_map[qid]["choice"] == "DESTEKLI" else 0 for qid in lc_common]
    po_lc, kap_lc, ac1_lc = cohen_kappa(ly_bin, cl_bin)
    pairs_stats["laya_vs_clef_gold_test"] = {
        "n": len(lc_common),
        "observed_agreement": po_lc,
        "cohen_kappa": kap_lc,
        "gwet_ac1": ac1_lc,
    }

    # Krippendorff's Alpha (3 LLM jürisi + 4 hakemli karma)
    krip_llm_units: list[list[int]] = []
    krip_units: list[list[int]] = []
    for qid in all_raw_ids:
        u_llm: list[int] = []
        if qid in g_map:
            u_llm.append(bin_verdict(g_map, qid))
        if qid in q_map:
            u_llm.append(bin_verdict(q_map, qid))
        if qid in d_map:
            u_llm.append(bin_verdict(d_map, qid))
        if len(u_llm) >= 2:
            krip_llm_units.append(u_llm)
        u_all = list(u_llm)
        if qid in ly_map:
            u_all.append(1 if ly_map[qid]["choice"] == "DESTEKLI" else 0)
        if len(u_all) >= 2:
            krip_units.append(u_all)
    alpha_llm = krippendorff_alpha_nominal(krip_llm_units)
    alpha_all = krippendorff_alpha_nominal(krip_units)

    # 4B) Reranker Gold vs Hard-Negative / Irrelevant ayrı ROC-AUC ve yüzdelikler
    active_ans_ids = {r["id"] for r in cleaned_qa if not r["must_abstain"]}
    active_test_ans_ids = {r["id"] for r in cleaned_qa if not r["must_abstain"] and r["split"] == "test"}
    rr_active = [rr_map[qid] for qid in active_ans_ids if qid in rr_map]
    ly_active = [ly_map[qid] for qid in active_ans_ids if qid in ly_map]
    cl_active = [cl_map[qid] for qid in active_test_ans_ids if qid in cl_map]
    rr_src = rr_active if rr_active else list(rr_map.values())
    gold_scores = [r["gold_score"] for r in rr_src]
    hard_neg_scores: list[float] = []
    irrel_neg_scores: list[float] = []
    neg_scores: list[float] = []
    for r in rr_src:
        if r.get("neg_score") is not None:
            neg_scores.append(r["neg_score"])
        hs = r.get("hard_neg_score")
        if hs is None and r.get("neg_score") is not None and r.get("neg_kind") in ("hard_negative", "wrong_chunk"):
            hs = r["neg_score"]
        if hs is not None:
            hard_neg_scores.append(hs)
        isr = r.get("irrel_neg_score")
        if isr is None and r.get("neg_score") is not None and r.get("neg_kind") in ("irrelevant", "irrelevant_result"):
            isr = r["neg_score"]
        if isr is not None:
            irrel_neg_scores.append(isr)
    roc_auc_hard = compute_roc_auc(gold_scores, hard_neg_scores)
    roc_auc_irrel = compute_roc_auc(gold_scores, irrel_neg_scores)
    roc_auc_all = compute_roc_auc(gold_scores, neg_scores)
    g_arr = np.array(gold_scores, dtype=np.float32) if gold_scores else np.array([0.0])
    hn_arr = np.array(hard_neg_scores, dtype=np.float32) if hard_neg_scores else np.array([0.0])
    in_arr = np.array(irrel_neg_scores, dtype=np.float32) if irrel_neg_scores else np.array([0.0])
    n_arr = np.array(neg_scores, dtype=np.float32) if neg_scores else np.array([0.0])
    stale_l2_count = sum(1 for r in cleaned_qa if not r["must_abstain"] and r.get("rerank_gold_score") is None)
    laya_destekli_pct = (
        round(100.0 * sum(1 for r in ly_active if r.get("choice") == "DESTEKLI") / len(ly_active), 2)
        if ly_active
        else l2_sum["laya_destekli_pct"]
    )
    clef_destekli_pct = (
        round(100.0 * sum(1 for r in cl_active if r.get("choice") == "DESTEKLI") / len(cl_active), 2)
        if cl_active
        else l2_sum["clef_destekli_pct"]
    )

    # 5) Zenginleştirilmiş Gold Test İnsan Doğrulama CSV'sini (v1.1_clean) yeniden yaz
    test_rows = [r for r in cleaned_qa if r["split"] == "test"]
    fields = [
        "no", "id", "category", "must_abstain", "hop_count", "generator_model",
        "gemma_score", "qwen_score", "deepseek_score",
        "rerank_gold_score", "laya_destek", "clef_destek", "audit_status",
        "question", "expected_answer", "gold_node_ids", "evidence_quote",
        "insan_karari", "insan_notu",
    ]
    with CSV_TEST_PATH.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for idx, r in enumerate(test_rows, 1):
            w.writerow(
                {
                    "no": idx,
                    "id": r["id"],
                    "category": r["category"],
                    "must_abstain": r["must_abstain"],
                    "hop_count": r.get("hop_count", 0),
                    "generator_model": r.get("generator_model", ""),
                    "gemma_score": r.get("gemma_score", ""),
                    "qwen_score": r.get("qwen_score", ""),
                    "deepseek_score": r.get("deepseek_score", ""),
                    "rerank_gold_score": r.get("rerank_gold_score", ""),
                    "laya_destek": r.get("laya_destek", ""),
                    "clef_destek": r.get("clef_destek", ""),
                    "audit_status": r.get("audit_status", ""),
                    "question": r["question"],
                    "expected_answer": r["expected_answer"],
                    "gold_node_ids": " | ".join(r.get("gold_node_ids", [])),
                    "evidence_quote": r.get("evidence_quote", ""),
                    "insan_karari": "",
                    "insan_notu": "",
                }
            )

    quality_report = {
        "dataset_version": "ip2_v1.1_clean",
        "qa_total": len(cleaned_qa),
        "qa_by_split": dict(Counter(r["split"] for r in cleaned_qa)),
        "qa_by_category": dict(Counter(r["category"] for r in cleaned_qa)),
        "layer1_summary": {
            "exact_split_overlap": l1["exact_split_overlap"],
            "conflicting_chunk_fixed": l1["conflicting_chunk_random_mulga_fixed"],
            "initial_flags": l1["flag_counts"],
        },
        "layer2_discriminative": {
            "metrics_stage": "post_l3_complete" if stale_l2_count == 0 else "pre_l3_baseline_rescore_required",
            "pending_l2_rescore_count": stale_l2_count,
            "rerank_scored": len(rr_src),
            "gold_score_mean": round(float(g_arr.mean()), 4),
            "gold_score_median": round(float(np.median(g_arr)), 4),
            "gold_score_p10": round(float(np.percentile(g_arr, 10)), 4),
            "hard_neg_count": len(hard_neg_scores),
            "hard_neg_score_mean": round(float(hn_arr.mean()), 4),
            "hard_neg_score_median": round(float(np.median(hn_arr)), 4),
            "gold_vs_hard_neg_roc_auc": roc_auc_hard,
            "irrel_neg_count": len(irrel_neg_scores),
            "irrel_neg_score_mean": round(float(in_arr.mean()), 4),
            "irrel_neg_score_median": round(float(np.median(in_arr)), 4),
            "gold_vs_irrel_neg_roc_auc": roc_auc_irrel,
            "neg_score_mean": round(float(n_arr.mean()), 4),
            "neg_score_median": round(float(np.median(n_arr)), 4),
            "gold_vs_all_neg_roc_auc": roc_auc_all,
            "laya_destekli_pct": laya_destekli_pct,
            "clef_gold_test_destekli_pct": clef_destekli_pct,
        },
        "layer3_repair": {
            "total_reviewed": len(repair_list),
            "actions": dict(action_counts),
            "replaced_from_reserve": replaced_count,
            "robustness_false_negatives_cleaned": rob_fn_fixed,
            "lora_triples_cleaned": lora_fixes,
        },
        "layer4_inter_annotator_agreement": {
            "pairwise_cohen_kappa_and_gwet_ac1": pairs_stats,
            "krippendorff_alpha_nominal_3llm_juries": alpha_llm,
            "krippendorff_alpha_nominal_4judges": alpha_all,
        },
    }
    OUT_QUALITY_REPORT.write_text(json.dumps(quality_report, ensure_ascii=False, indent=2), encoding="utf-8")
    tracker.mark_phase_done(
        "D5_L4",
        f"v1.1_clean TAMAMLANDI: HardNeg ROC-AUC={roc_auc_hard} (All={roc_auc_all}), Alpha={alpha_all}, Onarılan={action_counts.get('REPAIR',0)}, Değiştirilen={replaced_count}!",
    )
    print("\n=== İP2 v1.1_clean NİHAİ KALİTE & UZLAŞI RAPORU ===")
    print(json.dumps(quality_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
