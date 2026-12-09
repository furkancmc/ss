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
import random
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


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker, global_limit=4)

    qa = [json.loads(ln) for ln in QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    qa_by_id = {x["id"]: x for x in qa}
    node_index = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
    node_by_id = {n["id"]: n for n in node_index}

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

    def gold_text_for(it: dict[str, Any]) -> str:
        parts = []
        for gid in it.get("gold_node_ids", []):
            nd = node_by_id.get(gid)
            if nd and nd.get("metin"):
                parts.append(f"[{nd['id']} | {nd['name']}] {nd['metin'][:900]}")
        if not parts and it.get("evidence_quote"):
            parts.append(it["evidence_quote"])
        return "\n".join(parts)[:1800]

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
    reserve_pool: list[dict[str, Any]] = []
    for ln in RAW_QA_PATH.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        obj = json.loads(ln)
        if obj["id"] in used_ids or obj["must_abstain"]:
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
            obj["dual_consensus_pass"] = True
            obj["consensus_score"] = round(sum(int(j.get("overall_score", 4)) for j in js) / len(js), 2)
            obj["gemma_score"] = g_map[obj["id"]].get("overall_score") if obj["id"] in g_map else None
            obj["qwen_score"] = q_map[obj["id"]].get("overall_score") if obj["id"] in q_map else None
            obj["deepseek_score"] = d_map[obj["id"]].get("overall_score") if obj["id"] in d_map else None
            reserve_pool.append(obj)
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
                it["expected_answer"] = rep["repaired_answer"]
                it["audit_status"] = "repaired"
                cleaned_qa.append(it)
            elif act == "DROP":
                # Yedek havuzdan aynı split+kategori (yoksa aynı split) benzersiz temiz soru koy
                rep_item = None
                for cand in reserve_by_sp_cat.get((it["split"], it["category"]), []):
                    if cand["id"] not in used_reserve_ids:
                        rep_item = cand
                        break
                if rep_item is None:
                    for (sp, _), lst in reserve_by_sp_cat.items():
                        if sp != it["split"]:
                            continue
                        for cand in lst:
                            if cand["id"] not in used_reserve_ids:
                                rep_item = cand
                                break
                        if rep_item is not None:
                            break
                if rep_item is not None:
                    used_reserve_ids.add(rep_item["id"])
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
    cleaned_qa_by_id = {x["id"]: x for x in cleaned_qa}

    def pick_clean_negative(forbid_norms: set[str]) -> dict[str, Any]:
        for _ in range(40):
            cand = rng.choice(good_pool)
            if cand["norm_id"] not in forbid_norms:
                return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": cand["metin"][:900]}
        cand = rng.choice(good_pool)
        return {"node_id": cand["id"], "name": cand["name"], "norm_id": cand["norm_id"], "text": cand["metin"][:900]}

    # 3A) Dayanıklılık Testi'ndeki sahte negatifleri temizle + DROP edilen soruları yeni karşılıklarıyla senkronize et
    rob = [json.loads(ln) for ln in ROB_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rob_fn_fixed = 0
    for rec in rob:
        if rec["source_qa_id"] in replaced_map:
            new_q = replaced_map[rec["source_qa_id"]]
            rec["source_qa_id"] = new_q["id"]
            rec["category"] = new_q["category"]
            rec["question"] = new_q["question"]
            rec["expected_answer"] = new_q["expected_answer"]
            rec["gold_node_ids"] = new_q.get("gold_node_ids", [])
        if rec["robustness_scenario"] == "wrong_chunk" and rec["source_qa_id"] in fn_set:
            gids = rec.get("gold_node_ids") or []
            gnorms = {":".join(g.split(":")[:2]) for g in gids}
            rec["injected_chunks"] = [pick_clean_negative(gnorms)]
            rob_fn_fixed += 1
        src_q = cleaned_qa_by_id.get(rec["source_qa_id"])
        if src_q:
            rec["question"] = src_q["question"]
            rec["expected_answer"] = src_q["expected_answer"]
    with ROB_PATH.open("w", encoding="utf-8") as f:
        for rec in rob:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 3B) İP4 LoRA Train & Val üçlülerinde sahte negatif + kısa/boş metin temizliği + DROP senkronizasyonu
    lora_fixes = {"train_fn_fixed": 0, "train_short_fixed": 0, "val_fn_fixed": 0, "val_short_fixed": 0}
    for sp_key, path in (("train", LORA_TRAIN_PATH), ("val", LORA_VAL_PATH)):
        rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for r in rows:
            if r["source_qa_id"] in replaced_map:
                new_q = replaced_map[r["source_qa_id"]]
                r["source_qa_id"] = new_q["id"]
                r["question"] = new_q["question"]
                if r["label"] == "DOGRU" and new_q.get("gold_node_ids"):
                    gid = new_q["gold_node_ids"][0]
                    nd = node_by_id.get(gid)
                    if nd and nd.get("metin"):
                        r["chunk_node_id"] = gid
                        r["chunk_text"] = nd["metin"][:900]
            src_q = cleaned_qa_by_id.get(r["source_qa_id"])
            if src_q:
                r["question"] = src_q["question"]
            if r["label"] == "YANLIS" and r["source_qa_id"] in fn_set:
                gnorms = {":".join(g.split(":")[:2]) for g in (src_q.get("gold_node_ids", []) if src_q else [])}
                cn = pick_clean_negative(gnorms)
                r["chunk_node_id"] = cn["node_id"]
                r["chunk_text"] = cn["text"]
                r["negative_kind"] = "cleaned_negative"
                lora_fixes[f"{sp_key}_fn_fixed"] += 1
            if len((r.get("chunk_text") or "").strip()) < 35:
                if r["label"] in ("DOGRU", "BELIRSIZ") and src_q:
                    eq = src_q.get("evidence_quote") or src_q.get("expected_answer", "")[:350]
                    r["chunk_text"] = f"[{r['chunk_node_id']}] {eq}"
                else:
                    cn = pick_clean_negative(set())
                    r["chunk_node_id"] = cn["node_id"]
                    r["chunk_text"] = cn["text"]
                lora_fixes[f"{sp_key}_short_fixed"] += 1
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

    # 4B) Reranker Gold vs Hard-Negative ROC-AUC ve yüzdelikler
    gold_scores = [r["gold_score"] for r in rr_map.values()]
    neg_scores = [r["neg_score"] for r in rr_map.values() if r.get("neg_score") is not None]
    roc_auc = compute_roc_auc(gold_scores, neg_scores)
    g_arr = np.array(gold_scores, dtype=np.float32) if gold_scores else np.array([0.0])
    n_arr = np.array(neg_scores, dtype=np.float32) if neg_scores else np.array([0.0])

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
            "rerank_scored": len(rr_map),
            "gold_score_mean": round(float(g_arr.mean()), 4),
            "gold_score_median": round(float(np.median(g_arr)), 4),
            "gold_score_p10": round(float(np.percentile(g_arr, 10)), 4),
            "neg_score_mean": round(float(n_arr.mean()), 4),
            "neg_score_median": round(float(np.median(n_arr)), 4),
            "gold_vs_neg_roc_auc": roc_auc,
            "laya_destekli_pct": l2_sum["laya_destekli_pct"],
            "clef_gold_test_destekli_pct": l2_sum["clef_destekli_pct"],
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
        f"v1.1_clean TAMAMLANDI: ROC-AUC={roc_auc}, Alpha={alpha_all}, Onarılan={action_counts.get('REPAIR',0)}, Değiştirilen={replaced_count}!",
    )
    print("\n=== İP2 v1.1_clean NİHAİ KALİTE & UZLAŞI RAPORU ===")
    print(json.dumps(quality_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
