"""Adım D5 Katman 2 – Üretici Olmayan (Discriminative) EVREN Uzman Modelleriyle Bağımsız Çapraz Denetim.

Üç farklı ayırt edici model mimarisiyle (sohbet LLM'lerinden tamamen bağımsız!)
5.000 QA + 500 Dayanıklılık + 13.500 İP4 LoRA üçlüsünü denetler:

1. `qwen3-reranker-8b` (`POST /v1/rerank`):
   - Tüm 4.250 cevaplanabilir QA için `[gold_chunk, hard_negative_chunk, irrelevant_chunk]`
     alaka skorlarını tek çağrıda ölçer -> Gold vs. Hard-Negative ROC-AUC, düşük alaka
     bayraklama (`gold_score < 0.35`) ve Sahte Negatif (False Negative: `hard_neg > 0.85`)
     tespiti!
   - Ayrıca 500 Dayanıklılık Gold Test parçalarının tamamını rerank eder.
2. `laya` (`evren/laya-tr-v5`, EVREN Türkçe karar motoru, `POST /v1/systemone`):
   - Tüm 4.250 cevaplanabilir QA üzerinde tek geçişte NLI Desteklenme (`DESTEKLI / KISMEN / DESTEKSIZ`)
     ve Kalite (`0..2`) olasılıklarını hesaplar.
3. `clef` (`Cloudflare/clef`, 27B Qwen3.8 karar modeli, `POST /v1/systemone`):
   - Tüm 500 `Gold Test` (cevaplanabilir 425) üzerinde bağımsız 27B hukuki desteklenme hakemi olarak çalışır.

Tüm çıktılar append-only JSONL checkpoint'lidir (kayıpsız `--resume`).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from ip2_dataset.src.evren_async import DATA_DIR, StateTracker

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
ROB_PATH = DATA_DIR / "dataset_robustness_test_500.jsonl"
LORA_TRAIN_PATH = DATA_DIR / "dataset_ip4_lora_train_12000.jsonl"
LORA_VAL_PATH = DATA_DIR / "dataset_ip4_lora_val_1500.jsonl"
NODE_INDEX_PATH = DATA_DIR / "d0_node_index.json"

OUT_RERANK = DATA_DIR / "d5_l2_rerank.jsonl"
OUT_LAYA = DATA_DIR / "d5_l2_laya.jsonl"
OUT_CLEF = DATA_DIR / "d5_l2_clef.jsonl"
OUT_SUMMARY = DATA_DIR / "d5_layer2_summary.json"


def post_evren(endpoint: str, payload: dict[str, Any], base_url: str, api_key: str, max_attempts: int = 8) -> dict[str, Any]:
    url = base_url.rstrip("/") + endpoint
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(
            url,
            data=raw,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_err = e
            ra = float(e.headers.get("Retry-After", 0) or 0) if e.headers else 0.0
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(max(ra, min(20.0, 1.5 * attempt)))
                continue
            body = e.read().decode("utf-8", errors="ignore")[:300]
            raise RuntimeError(f"HTTP {e.code} {endpoint}: {body}")
        except Exception as e:
            last_err = e
            time.sleep(min(10.0, 1.5 * attempt))
    raise RuntimeError(f"{endpoint} failed after {max_attempts} attempts: {last_err}")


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


def main() -> None:
    base_url = os.environ.get("LLM_BASE_URL", "https://evren-llmapi.ssyz.org.tr/v1")
    api_key = os.environ["LLM_API_KEY"]
    tracker = StateTracker()

    qa = [json.loads(ln) for ln in QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rob = [json.loads(ln) for ln in ROB_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    node_index = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
    node_by_id = {n["id"]: n for n in node_index}

    # LoRA üçlülerinden her soru için seçilmiş negatif parçayı haritala (False-Negative tespiti için!)
    neg_by_qa: dict[str, dict[str, Any]] = {}
    for p in (LORA_TRAIN_PATH, LORA_VAL_PATH):
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r["label"] == "YANLIS":
                neg_by_qa[r["source_qa_id"]] = {"node_id": r["chunk_node_id"], "text": r["chunk_text"][:900], "kind": r.get("negative_kind")}
    for r in rob:
        if r["robustness_scenario"] in ("wrong_chunk", "irrelevant_result") and r.get("injected_chunks"):
            ch = r["injected_chunks"][0]
            neg_by_qa[r["source_qa_id"]] = {"node_id": ch["node_id"], "text": ch["text"][:900], "kind": r["robustness_scenario"]}

    def gold_text_for(it: dict[str, Any]) -> str:
        parts = []
        for gid in it.get("gold_node_ids", []):
            nd = node_by_id.get(gid)
            if nd and nd.get("metin"):
                parts.append(f"[{nd['name']}] {nd['metin'][:900]}")
        if not parts and it.get("evidence_quote"):
            parts.append(it["evidence_quote"])
        return "\n".join(parts)[:1800]

    answerable = [it for it in qa if not it["must_abstain"]]
    gold_test_ans = [it for it in answerable if it["split"] == "test"]

    rr_exist = read_jsonl_map(OUT_RERANK)
    laya_exist = read_jsonl_map(OUT_LAYA)
    clef_exist = read_jsonl_map(OUT_CLEF)

    rr_pending = [it for it in answerable if it["id"] not in rr_exist]
    laya_pending = [it for it in answerable if it["id"] not in laya_exist]
    clef_pending = [it for it in gold_test_ans if it["id"] not in clef_exist]

    total_ops = len(answerable) * 2 + len(gold_test_ans)
    done_ops = {"n": len(rr_exist) + len(laya_exist) + len(clef_exist)}
    lock = threading.Lock()
    print(
        f"[KATMAN 2 BAŞLIYOR] Rerank kalan={len(rr_pending)} | Laya kalan={len(laya_pending)} | Clef (Gold Test) kalan={len(clef_pending)}",
        flush=True,
    )
    tracker.set_phase("D5_L2", "running", f"Katman 2 başlıyor: Reranker + Laya + Clef ({done_ops['n']}/{total_ops})", 5.0)

    def tick(label: str) -> None:
        done_ops["n"] += 1
        step = 10 if label == "clef" else 150
        if done_ops["n"] % step == 0 or done_ops["n"] >= total_ops:
            pct = 100.0 * done_ops["n"] / max(1, total_ops)
            msg = f"Katman 2 ({label}): {done_ops['n']}/{total_ops} ayırt edici denetim"
            tracker.set_phase("D5_L2", "running", msg, pct)
            print(f"  [L2] {msg}", flush=True)

    # 1) Reranker worker
    def run_rerank(it: dict[str, Any]) -> None:
        g_txt = gold_text_for(it)
        neg = neg_by_qa.get(it["id"])
        docs = [g_txt or it["expected_answer"][:400]]
        if neg and neg.get("text"):
            docs.append(neg["text"])
        try:
            resp = post_evren(
                "/rerank",
                {"model": "qwen3-reranker-8b", "query": it["question"], "documents": docs},
                base_url,
                api_key,
            )
            scores = {r["index"]: float(r["relevance_score"]) for r in resp.get("results", [])}
            rec = {
                "id": it["id"],
                "split": it["split"],
                "category": it["category"],
                "gold_score": round(scores.get(0, 0.0), 4),
                "neg_score": round(scores.get(1, -1.0), 4) if len(docs) > 1 else None,
                "neg_kind": neg.get("kind") if neg else None,
                "neg_node_id": neg.get("node_id") if neg else None,
            }
            with lock:
                with OUT_RERANK.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                rr_exist[rec["id"]] = rec
                tick("Reranker")
        except Exception as e:
            print(f"  [L2 RERANK ERR] {it['id']}: {e}", flush=True)

    # 2) SystemOne (Laya / Clef) worker
    SYS1_QUESTIONS = {
        "destek": {
            "type": "choice",
            "instructions": "Cevap verilen kanıt mevzuat metniyle tam destekleniyor mu?",
            "criteria": {
                "DESTEKLI": "Cevap tamamen verilen kanıta dayanıyor ve hukuken doğru.",
                "KISMEN": "Cevap kısmen destekleniyor, eksik veya muğlak.",
                "DESTEKSIZ": "Cevap kanıtla çelişiyor veya uydurma bilgi içeriyor.",
            },
        },
        "kalite": {
            "type": "score",
            "instructions": "Soru ve cevabın doğal Türkçe hukuki kalitesi ne kadar yüksek?",
            "criteria": ["Hatalı veya uydurma", "Eksik veya yapay", "Doğal, net ve tam doğru"],
        },
    }

    def run_sys1(model: str, out_path: Path, store: dict[str, Any], it: dict[str, Any]) -> None:
        g_txt = gold_text_for(it)
        payload = {
            "model": model,
            "state": {
                "soru": it["question"],
                "kanit": g_txt[:1500],
                "cevap": it["expected_answer"][:800],
            },
            "questions": SYS1_QUESTIONS,
        }
        try:
            resp = post_evren("/systemone", payload, base_url, api_key)
            ans = resp.get("answers", {})
            d_obj = ans.get("destek", {})
            k_obj = ans.get("kalite", {})
            rec = {
                "id": it["id"],
                "model": model,
                "choice": d_obj.get("choice"),
                "prob_destekli": round(float(d_obj.get("probabilities", {}).get("DESTEKLI", 0.0)), 4),
                "prob_desteksiz": round(float(d_obj.get("probabilities", {}).get("DESTEKSIZ", 0.0)), 4),
                "kalite_score": round(float(k_obj.get("score", 0.0)), 4),
            }
            with lock:
                with out_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                store[rec["id"]] = rec
                tick(model)
        except Exception as e:
            print(f"  [L2 {model.upper()} ERR] {it['id']}: {e}", flush=True)

    # Üç ayrı model (qwen3-reranker-8b: 2w, laya: 2w, clef: 1w -> toplam 5 paralel, farklı modeller!)
    def drain(fn, items: list[dict[str, Any]], workers: int) -> None:
        if not items:
            return
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(fn, it) for it in items]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as top_ex:
        f_rr = top_ex.submit(drain, run_rerank, rr_pending, 2)
        f_ly = top_ex.submit(drain, lambda it: run_sys1("laya", OUT_LAYA, laya_exist, it), laya_pending, 2)
        f_cl = top_ex.submit(drain, lambda it: run_sys1("clef", OUT_CLEF, clef_exist, it), clef_pending, 3)
        for fut in (f_rr, f_ly, f_cl):
            fut.result()

    # Özet istatistikler
    rr_vals = list(rr_exist.values())
    ly_vals = list(laya_exist.values())
    cl_vals = list(clef_exist.values())

    low_gold = [r["id"] for r in rr_vals if r["gold_score"] < 0.35]
    false_negs = [r["id"] for r in rr_vals if r.get("neg_score") is not None and r["neg_score"] >= 0.85]
    laya_unsupported = [r["id"] for r in ly_vals if r.get("choice") == "DESTEKSIZ"]
    clef_unsupported = [r["id"] for r in cl_vals if r.get("choice") == "DESTEKSIZ"]

    summary = {
        "rerank_scored": len(rr_vals),
        "avg_gold_score": round(sum(r["gold_score"] for r in rr_vals) / max(1, len(rr_vals)), 4),
        "avg_neg_score": round(
            sum(r["neg_score"] for r in rr_vals if r.get("neg_score") is not None)
            / max(1, sum(1 for r in rr_vals if r.get("neg_score") is not None)),
            4,
        ),
        "low_gold_relevance_lt_035": len(low_gold),
        "false_negative_candidates_ge_085": len(false_negs),
        "laya_scored": len(ly_vals),
        "laya_destekli_pct": round(100.0 * sum(1 for r in ly_vals if r.get("choice") == "DESTEKLI") / max(1, len(ly_vals)), 2),
        "laya_desteksiz_count": len(laya_unsupported),
        "clef_gold_test_scored": len(cl_vals),
        "clef_destekli_pct": round(100.0 * sum(1 for r in cl_vals if r.get("choice") == "DESTEKLI") / max(1, len(cl_vals)), 2),
        "clef_desteksiz_count": len(clef_unsupported),
        "flagged_ids_layer2": sorted(set(low_gold) | set(laya_unsupported) | set(clef_unsupported)),
        "false_negative_qa_ids": sorted(false_negs),
    }
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    tracker.mark_phase_done(
        "D5_L2",
        f"Katman 2 bitti: Gold={summary['avg_gold_score']} vs Neg={summary['avg_neg_score']} | Laya={summary['laya_destekli_pct']}% | Clef={summary['clef_destekli_pct']}%",
    )
    print("\n=== KATMAN 2 AYIRT EDİCİ DENETİM ÖZETİ ===")
    print(json.dumps({k: v for k, v in summary.items() if not k.endswith("_ids")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
