"""Adım 4B – LLM Destekli Belirsiz Atıf Çözümleme ve Atıf Türü İnce Doğrulaması.

Adım 4A (`data/step4a_citations/*.json`) çıktıları üzerinde `deepseek-v4.1-flash`
modelini iki hedefli görevde çalıştırır:
  1. Görev A (`ambiguous_resolution`): 4A'da `needs_llm_review == True` işaretli
     66 belirsiz atfı tam madde bağlamı + geçerli düğüm adaylarıyla çözümler.
     Model bir hedef önerirse, 16 gerçek norm için halüsinasyon engelleme
     doğrulaması (`valid_nodes_by_norm`) uygulanır. Gerçekten genel ifadeler
     ("ilgili mevzuat", "diğer kanunlar") `GENERAL_NON_SPECIFIC` olarak ayrılır.
  2. Görev B (`type_refinement`): Kural tabanlı ön sınıflandırmada ince hukuki
     ayrım barındıran atıfların (`ISTISNA`, `YETKI`, `YAPTIRIM`, `TANIM` adayları
     ve şartlı/istisnai bağlamlı `YOLLAMA` kayıtları) atıf türünü few-shot
     sınıflandırmayla doğrular ve kısayol kenarlarını günceller.

Çıktı:
  - `data/step4b_citations/<file_id>.json`
  - `data/step4b_citations/_summary.json`
  - `data/step4b_citations/_llm_metrics.json` (token, reasoning_tokens, süre, kredi)
  - `data/step4b_stub_norms.json` (4A + 4B yeni dış stub'ları birleşik)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import re
import time
from pathlib import Path
from typing import Any

from src.llm_client import EvrenLLMClient

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP3_DIR = ROOT_DIR / "data" / "step3_amendments"
STEP4A_DIR = ROOT_DIR / "data" / "step4a_citations"
STUB4A_PATH = ROOT_DIR / "data" / "step4a_stub_norms.json"
OUT_DIR = ROOT_DIR / "data" / "step4b_citations"
STUB4B_PATH = ROOT_DIR / "data" / "step4b_stub_norms.json"

TYPE_TO_EDGE: dict[str, str] = {
    "YOLLAMA": "REFERS_TO",
    "ISTISNA": "EXCEPTS",
    "YETKI": "DELEGATES_TO",
    "TANIM": "DEFINES_BY",
    "YAPTIRIM": "SANCTIONS_BY",
    "GECICI_UYGULAMA": "TRANSITIONAL_FOR",
}
VALID_ATIF_TYPES = set(TYPE_TO_EDGE.keys())

NUANCED_TRIGGER_RE = re.compile(
    r"\b(?:hariç|saklı|uygulanmaz|istisna|muaf|tabi\s+değil|yönetmelik|usul\s+ve\s+esas|"
    r"yetkilidir|ceza|disiplin|yaptırım|ifade\s+eder|anlamına\s+gelir|tanımlan|ancak|"
    r"kıyasen|aksine|hükümleri\s+saklı)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT_RESOLVE = """Sen Türk hukuku ve mevzuat bilgi grafı uzmanısın.
Sana Türk kanunlarından çıkarılmış belirsiz atıf adayları, içinde geçtikleri madde metni ve geçerli düğüm ID listesi verilecek.

Her atıf için SADECE geçerli bir JSON dizisi döndür (başka açıklama yazma).
Her eleman şu alanlara sahip olmalı:
{
  "id": "girdideki atıf id",
  "resolution": "RESOLVED" | "EXTERNAL_STUB" | "GENERAL_NON_SPECIFIC",
  "target_id": "kanonik hedef id veya null",
  "target_norm_id": "hedef norm id (ör. KANUN:5202, KHK:375, ANAYASA:1982) veya null",
  "atif_turu": "YOLLAMA" | "ISTISNA" | "TANIM" | "YETKI" | "YAPTIRIM" | "GECICI_UYGULAMA",
  "guven": 0.0 ile 1.0 arası sayı,
  "gerekce": "En fazla 1 kısa Türkçe cümle"
}

Kurallar:
1. "ilgili mevzuat", "diğer kanun hükümleri" gibi tek bir kanuna veya maddeye işaret etmeyen genel ifadeler için KESİNLİKLE uydurma hedef verme -> resolution="GENERAL_NON_SPECIFIC", target_id=null, target_norm_id=null yap.
2. "yukarıda belirtilen esaslar", "anılan Kanun", "söz konusu fıkra" gibi metin içinde açıkça belirli bir önceki fıkra/madde/kanuna gönderme yapıyorsa:
   - Bizdeki 16 normdan biriyse target_id mutlaka verilen kanonik ID biçiminde olsun: `MADDE`, `EK_MADDE`, `GECICI_MADDE`, `EK_GECICI_MADDE`, `FIKRA`, `BENT` (ör. `KANUN:5202:MADDE:11:FIKRA:1`, `KANUN:657:EK_MADDE:34:FIKRA:2`, `KANUN:5018:GECICI_MADDE:5`, `KANUN:657:MADDE:4:FIKRA:3:BENT:B`; `MADDE:EK:34` gibi şema dışı biçimler kullanma).
   - Dış bir kanun/KHK ise resolution="EXTERNAL_STUB", target_id="KANUN:2004" (veya madde belliyse "KANUN:2004:MADDE:26") ve target_norm_id="KANUN:2004" (veya "KHK:375") alanlarının ikisini de doldur.
3. atif_turu seçimi:
   - ISTISNA: hariç, uygulanmaz, saklı kalmak kaydıyla, muafiyet/istisna
   - YETKI: yönetmelik çıkarma, usul ve esas belirleme, görev/yetki devri
   - TANIM: kavram/terim tanımı yapan hükme atıf
   - YAPTIRIM: suç, ceza, disiplin veya idari para cezasına atıf
   - GECICI_UYGULAMA: geçici maddenin ana bir maddeye geçici uygulama/erteleme göndermesi
   - YOLLAMA: standart uygulama/gönderme atfı
"""

SYSTEM_PROMPT_TYPE = """Sen Türk hukuku ve mevzuat bilgi grafı uzmanısın.
Sana kanun cümlelerinden çıkarılmış atıflar ve kural tabanlı ön sınıflandırmaları verilecek.
Her atıfın GERÇEK hukuki işlevini cümledeki bağlamına göre 6 kategoriden birine sınıflandır:
- YOLLAMA: Normal uygulama, usul veya hüküm göndermesi ("... hükümleri uygulanır", "... göre", "... uyarınca", "... tabidir")
- ISTISNA: İstisna, muafiyet veya uygulama dışı bırakma ("... hariç", "... uygulanmaz", "... saklı kalmak kaydıyla", "... kapsamı dışındadır")
- YETKI: İkincil düzenleme/yönetmelik çıkarma veya idari yetki verme ("... yönetmelikle belirlenir", "... usul ve esasları belirlemeye yetkilidir")
- TANIM: Bir terimin veya kavramın tanımına gönderme ("... tanımlanan", "... ifade eder", "... kapsamında sayılır")
- YAPTIRIM: Ceza, hapis, adli/idari para cezası veya disiplin cezası göndermesi ("... cezalandırılır", "... disiplin hükümleri uygulanır")
- GECICI_UYGULAMA: Bir geçici maddenin mevcut ana maddeye geçici geçiş/erteleme/istisna uygulaması

ÖNEMLİ: Aynı cümlede iki farklı atıf olabilir; sadece `raw_match` ile belirtilen atfın kendi işlevine bak!
SADECE şu formatta geçerli bir JSON dizisi döndür:
[{"id": "ATIF:...", "atif_turu": "YOLLAMA|ISTISNA|YETKI|TANIM|YAPTIRIM|GECICI_UYGULAMA", "guven": 0.90}]
"""


def _normalize_target_id(tid: str) -> str:
    """LLM'in sık yaptığı ID şema sapmalarını kanonik biçime çevirir."""
    tid = re.sub(r":MADDE:(?:EK_GECICI_MADDE|EK_GECICI):", ":EK_GECICI_MADDE:", tid)
    tid = re.sub(r":MADDE:(?:GECICI_MADDE|GECICI):", ":GECICI_MADDE:", tid)
    tid = re.sub(r":MADDE:(?:EK_MADDE|EK):", ":EK_MADDE:", tid)
    return tid


def validate_llm_target(
    target_id: str | None,
    target_norm_id: str | None,
    resolution: str,
    real_norms: set[str],
    valid_nodes_by_norm: dict[str, set[str]],
) -> tuple[str, str, str, bool, bool]:
    """LLM'in önerdiği hedefi halüsinasyona karşı doğrular.

    Returns:
        (final_target_id, final_norm_id, final_status, is_stub, validated_ok)
    """
    if resolution == "GENERAL_NON_SPECIFIC":
        return "GENERAL_NON_SPECIFIC", "GENERAL_NON_SPECIFIC", "GENERAL_NON_SPECIFIC", False, True

    raw_tid = (target_id or "").strip().upper()
    tnid = (target_norm_id or "").strip().upper()
    tid = raw_tid or tnid
    if not tid:
        return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False

    tid = _normalize_target_id(tid)
    if not tnid and ":" in tid:
        parts = tid.split(":")
        if len(parts) >= 2:
            tnid = f"{parts[0]}:{parts[1]}"

    # Norm ID formatı geçerli mi? (KANUN:123, KHK:375, CBK:7, ANAYASA:1982)
    if not re.fullmatch(r"(?:KANUN|KHK|CBK|ANAYASA|TUZUK):\d+", tnid):
        return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False

    # target_id ile target_norm_id aynı norma işaret etmeli
    if tid != tnid and not tid.startswith(f"{tnid}:"):
        return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False

    if tnid in real_norms:
        vset = valid_nodes_by_norm.get(tnid, set())
        if tid in vset:
            return tid, tnid, "RESOLVED_LLM", False, True
        # En yakın geçerli madde/fıkra üst düğümüne inmeyi dene (ör. FIKRA yoksa MADDE; norm düzeyine inme!)
        parts = tid.split(":")
        while len(parts) > 4:
            parts = parts[:-2]
            cand = ":".join(parts)
            if cand != tnid and cand in vset:
                return cand, tnid, "RESOLVED_LLM_PARENT", False, True
        return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False

    # Dış stub norm -> formatı temizse kabul et
    if re.fullmatch(r"(?:KANUN|KHK|CBK|ANAYASA|TUZUK):\d+(?::[A-Z0-9_/]+)*", tid):
        return tid, tnid, "RESOLVED_STUB_LLM", True, True
    return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False


def chunk_list(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def main() -> None:
    parser = argparse.ArgumentParser(description="Adım 4B LLM Atıf Zenginleştirme")
    parser.add_argument(
        "--all-types",
        action="store_true",
        help="Yalnızca nüanslı adayları değil tüm 1.389 atıfın türünü LLM ile doğrula.",
    )
    parser.add_argument("--workers", type=int, default=2, help="Paralel istek sayısı (Evren limiti: 2)")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = OUT_DIR / "_llm_cache.json"
    cache: dict[str, Any] = (
        json.loads(cache_path.read_text(encoding="utf-8"))
        if cache_path.exists()
        else {"resolve": {}, "types": {}}
    )
    import threading
    cache_lock = threading.Lock()

    def save_cache() -> None:
        with cache_lock:
            cache_path.write_text(
                json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    real_norms = {n["norm_id"] for n in norms}
    stubs_4a = json.loads(STUB4A_PATH.read_text(encoding="utf-8"))
    stub_map: dict[str, dict[str, Any]] = {s["norm_id"]: copy.deepcopy(s) for s in stubs_4a}

    # Step 2 geçerli düğümleri ve madde bağlamlarını yükle
    valid_nodes_by_norm: dict[str, set[str]] = {}
    madde_context_by_id: dict[str, str] = {}
    madde_children_by_id: dict[str, list[str]] = {}

    for n in norms:
        fid = n["file_id"]
        d2 = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d3 = json.loads((STEP3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        clean_texts = d3["clean_texts"]

        vset = {n["norm_id"]} | {
            x["id"]
            for x in (
                d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"]
            )
        }
        valid_nodes_by_norm[n["norm_id"]] = vset
        for m in d2["maddes"]:
            madde_context_by_id[m["id"]] = clean_texts.get(m["id"], m["metin"])[:900]
            madde_children_by_id[m["id"]] = [m["id"]]
        for f in d2["fikras"]:
            madde_children_by_id.setdefault(f["parent_id"], []).append(f["id"])

    # Step 4A atıflarını yükle
    step4a_by_fid: dict[str, dict[str, Any]] = {}
    ambiguous_items: list[dict[str, Any]] = []
    type_candidates: list[dict[str, Any]] = []

    for n in norms:
        fid = n["file_id"]
        d4a = json.loads((STEP4A_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        step4a_by_fid[fid] = copy.deepcopy(d4a)
        for c in d4a["citations"]:
            if c["needs_llm_review"]:
                ambiguous_items.append(c)
            elif args.all_types:
                type_candidates.append(c)
            else:
                # 1) Tüm non-YOLLAMA/non-GECICI (ISTISNA, YETKI, YAPTIRIM, TANIM) kayıtları
                # 2) Cümlesinde istisna/yetki/yaptırım/tanım ipucu geçen YOLLAMA kayıtları
                if c["atif_turu"] in ("ISTISNA", "YETKI", "YAPTIRIM", "TANIM") or (
                    c["atif_turu"] == "YOLLAMA"
                    and NUANCED_TRIGGER_RE.search(c["context_sentence"])
                ):
                    type_candidates.append(c)

    print(
        f"Adım 4B başlıyor -> Görev A (belirsiz çözüm): {len(ambiguous_items)} atıf | "
        f"Görev B (tür doğrulama): {len(type_candidates)} atıf | workers={args.workers}"
    )

    llm = EvrenLLMClient()
    t_start = time.time()

    # ------------------------------------------------------------------
    # GÖREV A: 66 belirsiz atfı tam madde bağlamıyla çözümle (batch=4, hızlı + checkpoint'li)
    # ------------------------------------------------------------------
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
            f"16 gerçek norm: {sorted(real_norms)}\n"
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
        print(f"  [Görev A] Batch {b_idx+1}/{len(amb_batches)} bitti ({len(res)} kayıt, toplam={len(cache['resolve'])}/{len(ambiguous_items)})", flush=True)
        return res

    if amb_batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_resolve_batch, i, b) for i, b in enumerate(amb_batches)]
            for fut in concurrent.futures.as_completed(futs):
                for item in fut.result():
                    if isinstance(item, dict) and item.get("id"):
                        resolve_results[item["id"]] = item

    # ------------------------------------------------------------------
    # GÖREV B: Nüanslı atıfların türünü few-shot LLM ile doğrula (batch=15, hızlı + checkpoint'li)
    # ------------------------------------------------------------------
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
        print(f"  [Görev B] Batch {b_idx+1}/{len(type_batches)} bitti ({len(res)} kayıt, toplam={len(cache['types'])}/{len(type_candidates)})", flush=True)
        return res

    if type_batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_type_batch, i, b) for i, b in enumerate(type_batches)]
            for fut in concurrent.futures.as_completed(futs):
                for item in fut.result():
                    if isinstance(item, dict) and item.get("id"):
                        type_results[item["id"]] = item

    # ------------------------------------------------------------------
    # Sonuçları birleştir, halüsinasyon kontrolü uygula ve kaydet
    # ------------------------------------------------------------------
    summary: list[dict[str, Any]] = []
    ablation = {
        "ambiguous_total": len(ambiguous_items),
        "ambiguous_resolved_to_target": 0,
        "ambiguous_general_non_specific": 0,
        "ambiguous_still_unresolved": 0,
        "llm_hallucination_rejected": 0,
        "type_reviewed_count": len(type_candidates),
        "type_changed_count": 0,
        "type_changes_matrix": {},
    }

    for n in norms:
        fid = n["file_id"]
        doc = step4a_by_fid[fid]
        source_norm_id = doc["norm_id"]

        for c in doc["citations"]:
            cid = c["id"]
            c["rule_atif_turu"] = c["atif_turu"]
            c["llm_updated"] = False

            # Görev A sonucunu uygula
            if cid in resolve_results:
                r = resolve_results[cid]
                res_kind = str(r.get("resolution") or "UNRESOLVED").upper()
                tid, tnid, new_status, is_stub, ok = validate_llm_target(
                    r.get("target_id"),
                    r.get("target_norm_id"),
                    res_kind,
                    real_norms,
                    valid_nodes_by_norm,
                )
                if not ok:
                    ablation["llm_hallucination_rejected"] += 1
                    c["llm_rejected_proposal"] = r.get("target_id") or r.get("target_norm_id")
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
                        if is_stub and tnid not in stub_map:
                            parts = tnid.split(":")
                            stub_map[tnid] = {
                                "norm_id": tnid,
                                "tur": parts[0],
                                "no": parts[1] if len(parts) > 1 else "",
                                "ad_observed": f"(LLM ile çözümlendi: {c['raw_match']})",
                                "is_stub": True,
                                "citation_count": 0,
                                "cited_by_norms": [],
                            }
                        if is_stub and tnid in stub_map:
                            stub_map[tnid]["citation_count"] += 1
                            if source_norm_id not in stub_map[tnid]["cited_by_norms"]:
                                stub_map[tnid]["cited_by_norms"].append(source_norm_id)

                new_type = str(r.get("atif_turu") or "").upper()
                if new_type in VALID_ATIF_TYPES:
                    c["atif_turu"] = new_type
                    c["edge_type"] = TYPE_TO_EDGE[new_type]

            # Görev B sonucunu uygula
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

        # Belge istatistiklerini güncelle
        by_type: dict[str, int] = {}
        by_status: dict[str, int] = {}
        needs_llm = 0
        for c in doc["citations"]:
            by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
            by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
            if c["needs_llm_review"]:
                needs_llm += 1

        doc["stats"]["by_type"] = by_type
        doc["stats"]["by_status"] = by_status
        doc["stats"]["needs_llm_review"] = needs_llm
        doc["stats"]["llm_updated_count"] = sum(1 for c in doc["citations"] if c["llm_updated"])

        (OUT_DIR / f"{fid}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        summary.append({"norm_id": source_norm_id, "file_id": fid, **doc["stats"]})

    wall_sec = round(time.time() - t_start, 2)
    metrics_out = {
        **llm.metrics,
        "wall_clock_sec": wall_sec,
        "ablation": ablation,
    }
    (OUT_DIR / "_llm_metrics.json").write_text(
        json.dumps(metrics_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    stubs_out = sorted(stub_map.values(), key=lambda x: (-x["citation_count"], x["norm_id"]))
    STUB4B_PATH.write_text(
        json.dumps(stubs_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n=== ADIM 4B TAMAMLANDI ===")
    print(f"  Süre (wall): {wall_sec}s | Çağrı: {llm.metrics['calls']} | Hatalı retry: {llm.metrics['failed_calls']}")
    print(
        f"  Token: prompt={llm.metrics['prompt_tokens']}, completion={llm.metrics['completion_tokens']} "
        f"(reasoning={llm.metrics['reasoning_tokens']}), toplam={llm.metrics['total_tokens']} "
        f"| kredi={llm.metrics['credits_charged']}"
    )
    print(f"  Ablation: {json.dumps(ablation, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
