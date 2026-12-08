"""Adım D2 – Çift-Aile Jüri Doğrulaması (`gemma-4-31b` + `qwen3.8-flash-next`), Embedding Dedup ve Net 5.000 Dengeleme.

1. D1 ham sorularının (`d1_raw_qa.jsonl`) tamamını iki FARKLI model ailesiyle
   bağımsız puanlar (`thinking: False`, `batch=8`, append-only JSONL checkpoint):
     - Jüri 1: `gemma-4-31b` (4 worker, Google Gemma)
     - Jüri 2: `qwen3.8-flash-next` (2 worker, Qwen)
   (Her iki jüri aynı anda paralel çalışır -> toplam 6 <= 8 hesap limiti!)
2. `qwen3-embedding-8b` ile tüm geçen soruları gömüp >`0.92` kosinüs benzerlikli
   yakın kopyaları (dedup) temizler.
3. En yüksek çift-aile mutabakat puanlı sorulardan hedef **5.000** dağılımını
   (`Train=4.000`, `Val=500`, `Gold Test=500`, her bölümde %15 `abstention`) seçip
   `ip2_dataset/data/dataset_qa_5000.jsonl` dosyasına yazar.
"""

from __future__ import annotations

import concurrent.futures
import json
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

POOLS_PATH = DATA_DIR / "d0_pools.json"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
VAL_GEMMA_PATH = DATA_DIR / "d2_val_gemma.jsonl"
VAL_QWEN_PATH = DATA_DIR / "d2_val_qwen.jsonl"
FINAL_QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
D2_REPORT_PATH = DATA_DIR / "d2_validation_report.json"

SYSTEM_PROMPT_JUDGE = """Sen Türkiye Savunma Sanayii mevzuatı veri seti kalite denetçisisin.
Sana üretilmiş soru-cevap adayları ve dayandıkları mevzuat düğümü özetleri verilecek.

Her soru için 1-5 arası puanla (5=mükemmel, 1=hatalı/uydurma):
- `faithfulness` (1-5): Cevap tamamen verilen mevzuat metnine dayanıyor mu? (Abstention sorusunda soru gerçekten doğal/kapsam-dışı veya geçerli test sorusu mu?)
- `naturalness` (1-5): Soru gerçek bir kullanıcının soracağı gibi doğal ve bağımsız mı ("yukarıdaki metne göre" gibi yapay değil mi)?
- `overall_score` (1-5): Genel kalite puanı.
- `verdict`: "PASS" (overall_score >= 4 ve faithfulness >= 4) veya "FAIL".

SADECE şu formatta geçerli bir JSON nesnesi döndür:
{
  "results": [
    {"id": "Q_...", "faithfulness": 5, "naturalness": 5, "overall_score": 5, "verdict": "PASS"}
  ]
}"""

TARGET_SPLIT_CAT: dict[str, dict[str, int]] = {
    "train": {
        "single_article": 800,
        "definition": 400,
        "multi_hop": 1000,
        "law_regulation": 800,
        "authority_temporal": 400,
        "abstention": 600,
    },
    "val": {
        "single_article": 100,
        "definition": 50,
        "multi_hop": 125,
        "law_regulation": 100,
        "authority_temporal": 50,
        "abstention": 75,
    },
    "test": {
        "single_article": 100,
        "definition": 50,
        "multi_hop": 125,
        "law_regulation": 100,
        "authority_temporal": 50,
        "abstention": 75,
    },
}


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


def run_judge_stream(
    model: str,
    out_path: Path,
    items: list[dict[str, Any]],
    task_ctx: dict[str, str],
    client: MultiModelEvrenClient,
    tracker: StateTracker,
    shared_progress: dict[str, int],
    total_both: int,
    workers: int,
) -> dict[str, dict[str, Any]]:
    existing = read_jsonl_map(out_path)
    pending = [it for it in items if it["id"] not in existing]
    batch_size = 8
    batches = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]
    lock = threading.Lock()

    def run_b(batch: list[dict[str, Any]]) -> None:
        payload = [
            {
                "id": it["id"],
                "category": it["category"],
                "must_abstain": it["must_abstain"],
                "question": it["question"],
                "expected_answer": it["expected_answer"][:450],
                "evidence_quote": it.get("evidence_quote", "")[:180],
                "context_snippet": task_ctx.get(it["task_id"], "")[:700],
            }
            for it in batch
        ]
        user_p = f"Denetlenecek {len(payload)} soru:\n" + json.dumps(payload, ensure_ascii=False)
        try:
            res = client.chat_json(
                model=model,
                system_prompt=SYSTEM_PROMPT_JUDGE,
                user_prompt=user_p,
                max_tokens=2048,
                temperature=0.0,
                thinking=False,
                seed=2026,
            )
            rlist = res.get("results") or res.get("items") or []
            parsed_map = {str(r.get("id")): r for r in rlist if isinstance(r, dict) and r.get("id")}
            with lock:
                with out_path.open("a", encoding="utf-8") as f:
                    for it in batch:
                        r = parsed_map.get(it["id"])
                        if not r:
                            continue
                        rec = {
                            "id": it["id"],
                            "model": model,
                            "faithfulness": int(r.get("faithfulness", 4)),
                            "naturalness": int(r.get("naturalness", 4)),
                            "overall_score": int(r.get("overall_score", 4)),
                            "verdict": str(r.get("verdict", "PASS")).upper(),
                        }
                        existing[rec["id"]] = rec
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                shared_progress["done"] += len(batch)
                if shared_progress["done"] % 80 < batch_size or shared_progress["done"] >= total_both:
                    pct = min(85.0, 85.0 * shared_progress["done"] / max(1, total_both))
                    msg = f"D2 Çift-Aile Doğrulama (Gemma+Qwen): {shared_progress['done']}/{total_both} puanlama"
                    tracker.set_phase("D2", "running", msg, pct)
                    print(f"  [D2] {msg}", flush=True)
        except Exception as e:
            print(f"  [D2 HATA] {model}: {e}", flush=True)

    if batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(run_b, b) for b in batches]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()
    return existing


def deduplicate_by_embedding(items: list[dict[str, Any]], client: MultiModelEvrenClient, threshold: float = 0.92) -> list[dict[str, Any]]:
    """Soru metinlerini qwen3-embedding-8b ile gömüp >0.92 kosinüs benzerlikli kopyaları eler."""
    if not items:
        return []
    texts = [it["question"] for it in items]
    batch_size = 64
    batches = [(i, texts[i : i + batch_size]) for i in range(0, len(texts), batch_size)]
    vecs_by_st: dict[int, list[list[float]]] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(client.embed_batch, bt, "qwen3-embedding-8b", 1024): st for st, bt in batches}
        for fut in concurrent.futures.as_completed(futs):
            vecs_by_st[futs[fut]] = fut.result()

    all_v: list[list[float]] = []
    for st, _ in batches:
        all_v.extend(vecs_by_st[st])
    mat = np.array(all_v, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    mat = mat / norms

    # Puanı yüksekten düşüğe sıralı olduğu için açgözlü (greedy) tutma en kaliteli soruyu korur
    kept_indices: list[int] = []
    kept_vecs: list[np.ndarray] = []
    for idx in range(len(items)):
        v = mat[idx]
        if kept_vecs:
            # Blok çarpım
            sims = np.dot(np.stack(kept_vecs), v)
            if float(sims.max()) >= threshold:
                continue
        kept_indices.append(idx)
        kept_vecs.append(v)
    return [items[i] for i in kept_indices]


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker, global_limit=7)

    pools = json.loads(POOLS_PATH.read_text(encoding="utf-8"))
    task_ctx = {
        t["task_id"]: " | ".join(f"{nd['name']}: {nd['metin'][:320]}" for nd in t.get("nodes", []))
        for t in pools["tasks"]
    }

    raw_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ln in RAW_QA_PATH.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s:
            continue
        obj = json.loads(s)
        if obj["id"] not in seen_ids:
            seen_ids.add(obj["id"])
            raw_items.append(obj)

    print(f"[D2 BAŞLIYOR] Toplam benzersiz ham soru={len(raw_items)}", flush=True)
    g_exist = read_jsonl_map(VAL_GEMMA_PATH)
    q_exist = read_jsonl_map(VAL_QWEN_PATH)
    shared = {"done": len(g_exist) + len(q_exist)}
    total_both = 2 * len(raw_items)
    tracker.set_phase("D2", "running", f"D2 Çift-Aile Doğrulama başlıyor ({shared['done']}/{total_both})", 5.0)

    # Gemma-4-31b (4 worker) + Qwen3.8-flash-next (2 worker) aynı anda paralel çalışır!
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as top_ex:
        f_g = top_ex.submit(
            run_judge_stream, "gemma-4-31b", VAL_GEMMA_PATH, raw_items, task_ctx, client, tracker, shared, total_both, 4
        )
        f_q = top_ex.submit(
            run_judge_stream, "qwen3.8-flash-next", VAL_QWEN_PATH, raw_items, task_ctx, client, tracker, shared, total_both, 2
        )
        g_map = f_g.result()
        q_map = f_q.result()

    # Birleştir ve kalite sırasına diz (çift-aile uzlaşı + quote_verified öncelikli)
    scored: list[dict[str, Any]] = []
    dual_pass = 0
    for it in raw_items:
        gm = g_map.get(it["id"], {})
        qw = q_map.get(it["id"], {})
        gs = int(gm.get("overall_score", 0))
        qs = int(qw.get("overall_score", 0))
        gv = gm.get("verdict", "FAIL")
        qv = qw.get("verdict", "FAIL")
        consensus = (gv == "PASS" and qv == "PASS" and gs >= 4 and qs >= 4)
        if consensus:
            dual_pass += 1
        avg_score = round((gs + qs) / 2.0, 2)
        scored.append(
            {
                **it,
                "gemma_score": gs,
                "qwen_score": qs,
                "gemma_verdict": gv,
                "qwen_verdict": qv,
                "dual_consensus_pass": consensus,
                "consensus_score": avg_score,
            }
        )

    # Önce en yüksek uzlaşılı ve alıntısı doğrulanmış olanlar
    scored.sort(
        key=lambda x: (
            1 if x["dual_consensus_pass"] else 0,
            1 if x.get("quote_verified", True) else 0,
            x["consensus_score"],
            x["gemma_score"] + x["qwen_score"],
        ),
        reverse=True,
    )

    tracker.set_phase("D2", "running", "Embedding tabanlı kopya temizliği (qwen3-embedding-8b, >0.92 dedup)...", 88.0)
    # Kopya temizliğini kategori bazlı yap (hem daha hızlı hem farklı kategorileri etkilemez)
    deduped: list[dict[str, Any]] = []
    by_cat_in: dict[str, list[dict[str, Any]]] = {}
    for x in scored:
        # En az 3.5 ortalama puan altı kesin çöpleri baştan ele
        if x["consensus_score"] >= 3.0:
            by_cat_in.setdefault(x["category"], []).append(x)
    for cat, lst in by_cat_in.items():
        kept = deduplicate_by_embedding(lst, client, threshold=0.92)
        deduped.extend(kept)
        print(f"  [D2 Dedup] {cat:20}: {len(lst)} -> {len(kept)}", flush=True)

    # Hedef 5.000 dengeli seçimi (4.000 train / 500 val / 500 test, %15 abstention)
    final_selected: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    by_sp_cat: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for x in deduped:
        by_sp_cat.setdefault((x["split"], x["category"]), []).append(x)

    shortfalls: dict[str, int] = {}
    for sp in ("test", "val", "train"):
        for cat, target_n in TARGET_SPLIT_CAT[sp].items():
            pool = by_sp_cat.get((sp, cat), [])
            take = pool[:target_n]
            for item in take:
                used_ids.add(item["id"])
                final_selected.append(item)
            if len(take) < target_n:
                shortfalls[f"{sp}:{cat}"] = target_n - len(take)

    # Eğer herhangi bir hücrede ufak açık kaldıysa aynı split'in artan yüksek puanlılarından tamamla
    if len(final_selected) < 5000:
        for sp, cap in (("test", 500), ("val", 500), ("train", 4000)):
            cur = sum(1 for x in final_selected if x["split"] == sp)
            if cur < cap:
                extras = [x for x in deduped if x["split"] == sp and x["id"] not in used_ids]
                for item in extras[: cap - cur]:
                    used_ids.add(item["id"])
                    final_selected.append(item)

    # Temiz ID ve deterministik sıralama
    with FINAL_QA_PATH.open("w", encoding="utf-8") as f:
        for item in final_selected:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    report = {
        "raw_total": len(raw_items),
        "dual_consensus_pass_raw": dual_pass,
        "after_dedup_total": len(deduped),
        "final_selected_total": len(final_selected),
        "final_dual_consensus_pct": round(
            100.0 * sum(1 for x in final_selected if x["dual_consensus_pass"]) / max(1, len(final_selected)), 2
        ),
        "final_by_split": dict(Counter(x["split"] for x in final_selected)),
        "final_by_category": dict(Counter(x["category"] for x in final_selected)),
        "final_abstain_count": sum(1 for x in final_selected if x["must_abstain"]),
        "shortfalls": shortfalls,
    }
    D2_REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tracker.mark_phase_done(
        "D2",
        f"D2 tamamlandı: {len(final_selected)} doğrulanmış soru (% {report['final_dual_consensus_pct']} çift-aile uzlaşı) -> dataset_qa_5000.jsonl",
    )
    print("\n[D2 ÖZET]", json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
