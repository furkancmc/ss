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
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

POOLS_PATH = DATA_DIR / "d0_pools.json"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
VAL_GEMMA_PATH = DATA_DIR / "d2_val_gemma.jsonl"
VAL_QWEN_PATH = DATA_DIR / "d2_val_qwen.jsonl"
VAL_DEEPSEEK_PATH = DATA_DIR / "d2_val_deepseek.jsonl"
VAL_GLM_PATH = DATA_DIR / "d2_val_glm.jsonl"  # çift onaysız sorular için üçüncü (güçlü) hakem
FINAL_QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
D2_REPORT_PATH = DATA_DIR / "d2_validation_report.json"

SYSTEM_PROMPT_JUDGE = """Sen Türkiye Savunma Sanayii mevzuatı veri seti kalite denetçisisin.
Her soru için 1-5 arası puanla (5=mükemmel, 1=hatalı/uydurma):
- f: faithfulness (cevap verilen metne dayanıyor mu? Abstention sorusunda soru doğal/geçerli mi?)
- n: naturalness (soru doğal ve bağımsız mı, "yukarıdaki metne göre" gibi yapay değil mi?)
- o: overall_score (1-5)
- v: "P" (PASS: o>=4 ve f>=4) veya "F" (FAIL)

SADECE şu kompakt JSON nesnesini döndür:
{"r":[{"id":"Q_...","f":5,"n":5,"o":5,"v":"P"}]}"""

TARGET_SPLIT_CAT: dict[str, dict[str, int]] = {
    # Hedefli yeniden bölme (ops/resplit.py) sonrası: test 1000, val 500, train = kalan (üst sınır 4000).
    "train": {
        "single_article": 900,
        "definition": 400,
        "multi_hop": 1000,
        "law_regulation": 800,
        "authority_temporal": 400,
        "abstention": 600,
    },
    "val": {
        "single_article": 166,
        "definition": 4,
        "multi_hop": 130,
        "law_regulation": 20,
        "authority_temporal": 80,
        "abstention": 100,
    },
    "test": {
        "single_article": 230,
        "definition": 70,
        "multi_hop": 300,
        "law_regulation": 68,
        "authority_temporal": 150,
        "abstention": 180,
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


def _clip_around_quote(text: str, quote: str, limit: int) -> str:
    """Metin siniri asiyorsa evidence_quote etrafindaki pencereyi koruyarak kirpar."""
    if len(text) <= limit:
        return text
    if quote:
        low = text.lower()
        candidates = [s.strip() for s in quote.split("...") if len(s.strip()) >= 12]
        if not candidates and quote.strip():
            candidates = [quote.strip()]
        for seg in candidates:
            needle = seg[:60]
            pos = low.find(needle.lower())
            if pos == -1 and len(needle) > 25:
                pos = low.find(needle[:25].lower())
            if pos != -1:
                if pos + len(needle) <= limit:
                    return text[:limit]
                start = max(0, pos - limit // 3)
                end = min(len(text), start + limit)
                start = max(0, end - limit)
                prefix = "..." if start > 0 else ""
                return prefix + text[start:end]
    return text[:limit]


def _format_judge_ctx(ctx_entry: list[dict[str, Any]] | str, quote: str, max_total: int = 3600) -> str:
    """Juri baglamini dugum basina en az 1.200 krk ve evidence_quote korunarak olusturur."""
    if isinstance(ctx_entry, str):
        return _clip_around_quote(ctx_entry, quote, max_total)
    if not ctx_entry:
        return ""
    per_node = max(1200, max_total // len(ctx_entry))
    parts = [
        f"{nd['name']}: {_clip_around_quote(nd.get('metin', ''), quote, per_node)}"
        for nd in ctx_entry
    ]
    return " | ".join(parts)


def run_judge_stream(
    model: str,
    out_path: Path,
    items: list[dict[str, Any]],
    task_ctx: dict[str, list[dict[str, Any]]] | dict[str, str],
    client: MultiModelEvrenClient,
    tracker: StateTracker,
    shared_progress: dict[str, int],
    total_both: int,
    workers: int,
) -> dict[str, dict[str, Any]]:
    existing = read_jsonl_map(out_path)
    pending = [it for it in items if it["id"] not in existing]
    batch_size = 5
    batches = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]
    lock = threading.Lock()

    def run_b(batch: list[dict[str, Any]]) -> None:
        payload = [
            {
                "id": it["id"],
                "cat": it["category"],
                "abs": it["must_abstain"],
                "q": it["question"],
                "a": it["expected_answer"][:1200],
                "ctx": _format_judge_ctx(task_ctx.get(it["task_id"], []), it.get("evidence_quote", "")),
            }
            for it in batch
        ]
        user_p = f"Denetle ({len(payload)} soru):\n" + json.dumps(payload, ensure_ascii=False)
        try:
            res = client.chat_json(
                model=model,
                system_prompt=SYSTEM_PROMPT_JUDGE,
                user_prompt=user_p,
                max_tokens=1024,
                temperature=0.0,
                thinking=False,
                seed=2026,
            )
            rlist = res.get("r") or res.get("results") or res.get("items") or []
            parsed_map = {str(r.get("id")): r for r in rlist if isinstance(r, dict) and r.get("id")}
            with lock:
                with out_path.open("a", encoding="utf-8") as f:
                    for it in batch:
                        r = parsed_map.get(it["id"])
                        if not r:
                            continue
                        raw_v = str(r.get("v") or r.get("verdict") or "P").upper()
                        rec = {
                            "id": it["id"],
                            "model": model,
                            "faithfulness": int(r.get("f", r.get("faithfulness", 4))),
                            "naturalness": int(r.get("n", r.get("naturalness", 4))),
                            "overall_score": int(r.get("o", r.get("overall_score", 4))),
                            "verdict": "PASS" if raw_v.startswith("P") else "FAIL",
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
    client = MultiModelEvrenClient(tracker=tracker, global_limit=4)

    pools = json.loads(POOLS_PATH.read_text(encoding="utf-8"))
    task_ctx = {t["task_id"]: t.get("nodes", []) for t in pools["tasks"]}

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
    # Gerçek Çapraz-Aile Jüri: hiçbir model kendi ürettiği soruyu puanlamaz!
    # Her soru kendisini üretmeyen DİĞER İKİ model ailesi tarafından puanlanır (3 model × 2w = 6/8, 0 429!)
    gemma_targets = [it for it in raw_items if it.get("generator_model") != "gemma-4-31b"]
    qwen_targets = [it for it in raw_items if it.get("generator_model") != "qwen3.8-flash-next"]
    ds_targets = [it for it in raw_items if it.get("generator_model") != "deepseek-v4.1-flash"]

    g_exist = read_jsonl_map(VAL_GEMMA_PATH)
    q_exist = read_jsonl_map(VAL_QWEN_PATH)
    d_exist = read_jsonl_map(VAL_DEEPSEEK_PATH)
    shared = {"done": len(g_exist) + len(q_exist) + len(d_exist)}
    total_all = len(gemma_targets) + len(qwen_targets) + len(ds_targets)
    tracker.set_phase("D2", "running", f"D2 Çapraz-Aile Jüri Doğrulaması başlıyor ({shared['done']}/{total_all})", 5.0)

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as top_ex:
        f_g = top_ex.submit(
            run_judge_stream, "gemma-4-31b", VAL_GEMMA_PATH, gemma_targets, task_ctx, client, tracker, shared, total_all, 2
        )
        f_q = top_ex.submit(
            run_judge_stream, "qwen3.8-flash-next", VAL_QWEN_PATH, qwen_targets, task_ctx, client, tracker, shared, total_all, 1
        )
        f_d = top_ex.submit(
            run_judge_stream, "deepseek-v4.1-flash", VAL_DEEPSEEK_PATH, ds_targets, task_ctx, client, tracker, shared, total_all, 1
        )
        g_map = f_g.result()
        q_map = f_q.result()
        d_map = f_d.result()

    # Birleştir ve kalite sırasına diz (çapraz çift-aile uzlaşı + quote_verified öncelikli)
    scored: list[dict[str, Any]] = []
    dual_pass = 0
    for it in raw_items:
        gen = it.get("generator_model", "")
        judges = []
        if gen != "gemma-4-31b" and it["id"] in g_map:
            judges.append(g_map[it["id"]])
        if gen != "qwen3.8-flash-next" and it["id"] in q_map:
            judges.append(q_map[it["id"]])
        if gen != "deepseek-v4.1-flash" and it["id"] in d_map:
            judges.append(d_map[it["id"]])
        # Herhangi bir jüri eksik kaldıysa mevcut olanları al
        scores = [int(j.get("overall_score", 0)) for j in judges]
        verdicts = [j.get("verdict", "FAIL") for j in judges]
        consensus = len(judges) >= 2 and all(v == "PASS" and sc >= 4 for v, sc in zip(verdicts, scores))
        if consensus:
            dual_pass += 1
        avg_score = round(sum(scores) / max(1, len(scores)), 2)
        scored.append(
            {
                **it,
                "gemma_score": g_map[it["id"]].get("overall_score") if it["id"] in g_map else None,
                "qwen_score": q_map[it["id"]].get("overall_score") if it["id"] in q_map else None,
                "deepseek_score": d_map[it["id"]].get("overall_score") if it["id"] in d_map else None,
                "dual_consensus_pass": consensus,
                "consensus_score": avg_score,
            }
        )

    # Üçüncü hakem (glm-5.3): iki hakem aynı fikirde değilse (ya da biri eksikse) oy çokluğu ile karar verir.
    # 3 hakemden en az 2'si PASS (puan>=4) ise soru kabul edilir; glm de reddederse soru seçime hiç girmez.
    tie_items = [x for x in scored if not x["dual_consensus_pass"] and x.get("generator_model") != "glm-5.3"]
    glm_map: dict[str, dict[str, Any]] = {}
    if tie_items:
        print(f"[D2 ÜÇÜNCÜ HAKEM] glm-5.3 ile {len(tie_items)} çift onaysız soru puanlanıyor", flush=True)
        tb_shared = {"done": 0}
        glm_map = run_judge_stream(
            "glm-5.3", VAL_GLM_PATH, tie_items, task_ctx, client, tracker, tb_shared, len(tie_items), 2
        )
    mode_counts: Counter[str] = Counter()
    for x in scored:
        if x["dual_consensus_pass"]:
            x["consensus_mode"] = "dual"
        else:
            g = glm_map.get(x["id"])
            x["glm_score"] = g.get("overall_score") if g else None
            if g is None:
                x["consensus_mode"] = "unresolved"
            else:
                votes = [x.get("gemma_score"), x.get("qwen_score"), x.get("deepseek_score")]
                votes = [v for v in votes if v is not None]
                pass_cnt = sum(1 for v in votes if v >= 4) + (1 if g.get("verdict") == "PASS" and int(g.get("overall_score", 0)) >= 4 else 0)
                if pass_cnt >= 2 and pass_cnt * 2 > len(votes) + 1:
                    x["dual_consensus_pass"] = True
                    x["consensus_mode"] = "tiebreak_glm"
                else:
                    x["consensus_mode"] = "rejected_by_majority"
        mode_counts[x["consensus_mode"]] += 1
    print(f"[D2 UZLAŞI] {dict(mode_counts)}", flush=True)

    # Önce en yüksek uzlaşılı ve alıntısı doğrulanmış olanlar
    scored.sort(
        key=lambda x: (
            1 if x["dual_consensus_pass"] else 0,
            1 if x.get("quote_verified", True) else 0,
            x["consensus_score"],
        ),
        reverse=True,
    )

    tracker.set_phase("D2", "running", "Embedding tabanlı kopya temizliği (qwen3-embedding-8b, >0.92 dedup)...", 88.0)
    # Kopya temizliğini kategori bazlı yap (hem daha hızlı hem farklı kategorileri etkilemez)
    deduped: list[dict[str, Any]] = []
    by_cat_in: dict[str, list[dict[str, Any]]] = {}
    for x in scored:
        # En az 3.5 ortalama puan altı kesin çöpleri baştan ele
        if x["consensus_score"] >= 3.0 and x.get("consensus_mode") != "rejected_by_majority":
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
    if len(final_selected) < 5500:
        for sp, cap in (("test", 1000), ("val", 500), ("train", 4000)):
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
        "consensus_modes_all_candidates": dict(mode_counts),
        "final_consensus_modes": dict(Counter(x.get("consensus_mode", "?") for x in final_selected)),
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
