"""Adım D1 – Paralel Çoklu-Model Kayıpsız Soru–Cevap Üretimi (`~6.000` Ham Aday -> Net `5.000`).

Özellikler:
  - Zorluğa göre model yönlendirmesi: `glm-5.3` (karmaşık: `multi_hop` + `law_regulation`),
    `deepseek-v4.1-flash` (`definition` + `authority_temporal`), `gemma-4-31b` (`single_article`),
    `qwen3.8-flash-next` (`abstention`); dört model tek 4-worker havuzda harmanlanır (hesap limiti 4).
  - Sabit geniş sistem istemi -> EVREN prefix caching (%3 kota ağırlığı, 50× ucuz girdi!).
  - `thinking: False` + `response_format={"type": "json_object"}` -> hızlı, temiz JSON.
  - Her paket bitince `d1_raw_qa.jsonl` ve `d1_done_tasks.jsonl` dosyalarına anında yazılır;
    yarıda kesilse bile `--resume` (varsayılan) ile tek soru kaybetmeden kaldığı paketten devam eder.
  - Sıfır maliyetli otomatik alıntı (`evidence_quote`) ve yasaklı kalıp denetimi yapar.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

POOLS_PATH = DATA_DIR / "d0_pools.json"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
DONE_TASKS_PATH = DATA_DIR / "d1_done_tasks.jsonl"

BANNED_PHRASES_RE = re.compile(
    r"(?:yukarıdaki\s+(?:metne|maddeye|parçaya|hükme)|verilen\s+(?:metne|maddeye|parçaya|bilgilere)|"
    r"aşağıdaki\s+(?:metne|maddeye)|bu\s+parçada\s+geçen|metinde\s+belirtilen\s+kaçıncı)",
    re.IGNORECASE,
)

# Sabit sistem istemleri (EVREN Prefix Caching için her çağrıda birebir aynı!)
SYSTEM_PROMPT_ANSWERABLE = """Sen Türkiye Savunma Sanayii mevzuatı, kamu ihale hukuku, savunma sanayii güvenliği ve sözleşme yönetimi alanında kıdemli bir hukuk ve sistem mühendisliği uzmanısın.
Sana Neo4j mevzuat bilgi grafından seçilmiş bir veya birden fazla resmî mevzuat düğümü (Kanun, CBK, KHK veya Yönetmelik maddeleri/fıkraları/bentleri) verilecek.

GÖREVİN: Verilen düğüm metinlerine dayanarak istenen sayıda (genellikle 4) yüksek kaliteli, doğal Türkçe soru ve kaynaklı altın cevap üretmek.

KESİN KURALLAR:
1. SADECE verilen düğüm metinlerindeki bilgilere dayan. Metinde açıkça yer almayan süre, oran, kurum, istisna veya ceza ASLA uydurma.
2. YASAKLI YAPAY KALIPLAR: "Yukarıdaki metne göre", "Verilen parçada", "Aşağıdaki hükümde", "Bu metinde" gibi yapay ifadeleri ASLA kullanma! Soruyu gerçek bir savunma sanayii mühendisinin, sözleşme yöneticisinin veya kalite uzmanının kurumsal bir yapay zekâ asistanına soracağı gibi kendi başına tam ve doğal Türkçe ile yaz (ilgili kanun/yönetmelik adını veya somut konuyu sorunun içine doğalca yerleştir).
3. ÇOK-SEKMELİ (`multi_hop`) VE KANUN+YÖNETMELİK (`law_regulation`) GÖREVLERİNDE — HEDEF MADDE SPOILER YASAĞI:
   - Verilen TÜM düğümleri (hem kaynak hem hedef / hem üst kanun hem alt yönetmelik) birlikte okumadan tam yanıtlanamayacak bütüncül sorular kur!
   - SORUDA ASLA HEDEF/İKİNCİ KANUN VEYA MADDE NUMARASINI (ya da alt yönetmelik madde numarasını) AÇIKÇA YAZMA! Gerçek bir mühendis veya sözleşme yöneticisi hangi maddeye atıf yapıldığını bilmeden sadece somut iş/hukuk senaryosunu sorar; sistemin atıf zincirinden hedef maddeyi kendisinin bulması gerekir.
   - KÖTÜ ÖRNEK (YASAK): "CBK:7 Md.8'in atıf yaptığı 375 KHK Ek Md.26 şartı nedir?"
   - İYİ ÖRNEK (HEDEF): "Savunma Sanayii Başkanlığında sözleşmeli olarak istihdam edilecek uzman personelin sigortalılık statüsü ve tabi olacağı sözleşmeli personel istihdam şartları nelerdir?"
   - (Not: `expected_answer` içinde her iki kanun/yönetmelik ve madde adını açıkça yazarak tam kaynak göster!)
4. ÇEŞİTLİLİK: Aynı pakette ürettiğin 4 soru farklı boyutlara odaklanmalı (ör. (1) uygulama/şart senaryosu, (2) yetkili kurum/usul/süre, (3) istisna/sınır/yaptırım veya kapsam, (4) somut vaka/karşılaştırma sorusu). Birbirinin tekrarı soru üretme.
5. KANIT VE DAYANAK: Her cevap özlü, net, eksiksiz ve 2-3 cümle uzunluğunda olmalı; kullanılan kanonik düğüm ID'lerini `gold_node_ids` listesinde ve metinden birebir alınmış 6-20 kelimelik kısa kanıt parçasını `evidence_quote` alanında eksiksiz döndür.

ÇIKTI BİÇİMİ: Yalnızca şu yapıda geçerli bir JSON nesnesi döndür (ek açıklama yazma):
{
  "questions": [
    {
      "question": "Doğal, eksiksiz Türkçe soru?",
      "expected_answer": "Verilen hükümlere dayanan net, eksiksiz ve kaynaklı Türkçe cevap.",
      "gold_node_ids": ["VERILEN_DUGUM_ID_1"],
      "evidence_quote": "Metinden birebir kopyalanmış kısa kanıt ifadesi",
      "difficulty": "easy" | "medium" | "hard"
    }
  ]
}"""

SYSTEM_PROMPT_ABSTENTION = """Sen Türkiye Savunma Sanayii mevzuatı ve sözleşme yönetimi alanında kıdemli bir test mühendisisin.
Görevin, bir RAG sisteminin halüsinasyon yapmadan "bilgi yetersiz" diyebilme yeteneğini (abstention) ölçecek gerçekçi Türkçe sorular üretmektir.

İKİ ALT GÖREV:
- `out_of_corpus`: Verilen konu başlığı elimizdeki savunma sanayii mevzuat korpusunda (4734, 4735, 5201, 5202, 3238, 5018, 657, 6136, CBK:7 ve uygulama yönetmelikleri) YER ALMAYAN bir hukuk/teknik standart alanıdır. Bu konuda gerçek bir savunma sanayii mühendisi veya sözleşme yöneticisinin sorabileceği, kulağa makul ve somut gelen 4 farklı soru üret.
- `empty_retrieval`: Verilen mevzuat maddesindeki bir konuya dair gerçekçi 4 farklı soru üret; ancak sistem testinde bu sorulara bilerek BOŞ/YETERSİZ bağlam verileceği için beklenen cevap her zaman "bilgi yetersiz" olacaktır.

KESİN KURALLAR:
1. "Yukarıdaki metne göre", "Verilen belgede" gibi yapay ifadeler KULLANMA.
2. Her sorunun `expected_answer` alanı birebir şu cümle olmalıdır:
   "Bu soruyu yanıtlamak için mevcut mevzuat korpusunda yeterli bilgi bulunmamaktadır."
3. `gold_node_ids` her zaman boş liste `[]` olmalıdır.

ÇIKTI BİÇİMİ: Yalnızca şu geçerli JSON nesnesini döndür:
{
  "questions": [
    {
      "question": "Doğal, somut ve gerçekçi Türkçe soru?",
      "expected_answer": "Bu soruyu yanıtlamak için mevcut mevzuat korpusunda yeterli bilgi bulunmamaktadır.",
      "gold_node_ids": [],
      "evidence_quote": "",
      "difficulty": "medium"
    }
  ]
}"""


def normalize_tr(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\wçğıöşüÇĞİÖŞÜ]+", " ", (s or "").lower())).strip()


def verify_evidence_quote(quote: str, node_texts: list[str]) -> bool:
    if not quote or len(quote.strip()) < 10:
        return False
    q_norm = normalize_tr(quote)
    hay = normalize_tr(" ".join(node_texts))
    if not q_norm or not hay:
        return False
    if q_norm in hay:
        return True
    q_tokens = [t for t in q_norm.split() if len(t) >= 3]
    if not q_tokens:
        return False
    hay_set = set(hay.split())
    overlap = sum(1 for t in q_tokens if t in hay_set) / len(q_tokens)
    return overlap >= 0.70


def load_done_tasks() -> set[str]:
    done: set[str] = set()
    if DONE_TASKS_PATH.exists():
        for line in DONE_TASKS_PATH.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                done.add(json.loads(s)["task_id"])
            except Exception:
                continue
    return done


def build_user_prompt(task: dict[str, Any]) -> tuple[str, str]:
    cat = task["category"]
    nq = task["num_questions"]
    if cat == "abstention":
        sub = task.get("abstention_subtype", "out_of_corpus")
        if sub == "out_of_corpus":
            up = (
                f"ALT GÖREV: out_of_corpus\n"
                f"KONU ALANI (korpus dışı): {task.get('topic_seed','')}\n"
                f"İstenen soru sayısı: {nq}\n"
                f"Bu konuda elimizdeki korpusta cevabı bulunmayan, gerçekçi ve teknik {nq} farklı Türkçe soru üret."
            )
        else:
            node = task["nodes"][0]
            up = (
                f"ALT GÖREV: empty_retrieval\n"
                f"BAĞLAM KONUSU (sadece doğal soru konusu esinlenmek için; cevap boş erişimde reddedilecek):\n"
                f"Mevzuat: {node['norm_ad']} | Düğüm: {node['name']} | Başlık: {node['baslik']}\n"
                f"Metin özeti: {node['metin'][:1200]}\n"
                f"İstenen soru sayısı: {nq}\n"
                f"Bu konuyla ilgili somut {nq} farklı Türkçe soru üret."
            )
        return SYSTEM_PROMPT_ABSTENTION, up

    cat_hint = {
        "single_article": "Tek bir maddenin somut kuralları, şartları, süreleri veya istisnaları üzerine 4 farklı doğal soru üret.",
        "definition": "Verilen kanuni/yönetmelik tanımlarının kapsamını, sınırlarını ve somut uygulama senaryolarını ölçen 4 farklı doğal soru üret.",
        "multi_hop": f"Verilen {len(task['nodes'])} bağlı mevzuat düğümünü (ilişki zinciri: {task.get('relation_chain')}) BİRLİKTE okumadan tam yanıtlanamayacak 4 farklı çok-sekmeli senaryo sorusu üret! SORUDA ikinci/hedef madde veya hedef kanun numarasını ASLA açıkça yazma (kopya verme); gerçek kullanıcı gibi konuyu/senaryoyu sor. `expected_answer` ve `gold_node_ids` içinde tüm dayanakları eksiksiz göster.",
        "law_regulation": "Verilen ÜST KANUN hükmü ile ALT YÖNETMELİK hükmünü BİRLİKTE okumayı gerektiren (kanunun ilkesi + yönetmeliğin belge/süre/usul detayı) 4 farklı bütüncül senaryo sorusu üret! SORUDA her iki madde numarasını birden açıkça yazma; gerçek bir SS mühendisi/sözleşme yöneticisi gibi somut durumu sor. `expected_answer` ve `gold_node_ids` içinde hem kanun hem yönetmelik düğüm ID'sini ver.",
        "authority_temporal": "Verilen hükümdeki yetkili/sorumlu kurumu (ve varsa 703 KHK halefiyetini) veya mülga/iptal/değişiklik durumunu açıkça sorgulayan 4 farklı doğal soru üret.",
    }[cat]

    blocks = []
    for idx, nd in enumerate(task["nodes"], 1):
        blocks.append(
            f"[DÜĞÜM {idx}]\n"
            f"ID: {nd['id']}\n"
            f"Ad: {nd['name']} ({nd['norm_ad']})\n"
            f"Başlık/Not: {nd['baslik']}\n"
            f"Metin:\n{nd['metin']}"
        )
    up = (
        f"KATEGORİ: {cat}\n"
        f"TALİMAT: {cat_hint}\n"
        f"İstenen soru sayısı: {nq}\n\n"
        + "\n\n---\n\n".join(blocks)
    )
    return SYSTEM_PROMPT_ANSWERABLE, up


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker, global_limit=4)

    pools = json.loads(POOLS_PATH.read_text(encoding="utf-8"))
    all_tasks: list[dict[str, Any]] = pools["tasks"]
    done_ids = load_done_tasks()
    pending = [t for t in all_tasks if t["task_id"] not in done_ids]

    existing_q_count = 0
    if RAW_QA_PATH.exists():
        existing_q_count = sum(1 for ln in RAW_QA_PATH.read_text(encoding="utf-8").splitlines() if ln.strip())

    print(
        f"[D1 BAŞLIYOR] Toplam paket={len(all_tasks)} | Biten={len(done_ids)} | "
        f"Kalan={len(pending)} | Mevcut ham soru={existing_q_count}",
        flush=True,
    )
    if not pending:
        tracker.mark_phase_done("D1", f"D1 tamamlandı: {existing_q_count} ham soru üretildi.")
        return

    tracker.set_phase(
        "D1",
        "running",
        f"D1 paralel üretim (glm-5.3 + deepseek-v4.1-flash): {len(done_ids)}/{len(all_tasks)} paket ({existing_q_count} soru)",
        100.0 * len(done_ids) / max(1, len(all_tasks)),
    )

    io_lock = threading.Lock()
    progress = {"done_tasks": len(done_ids), "total_qs": existing_q_count, "failed": 0}
    t_start = time.time()

    # Zorluğa göre model yönlendirmesi (güçlü model karmaşık işe, küçükler basit işe; model başı <= 2 eşzamanlı):
    #   - glm-5.3 (güçlü, ~10x pahalı): multi_hop + law_regulation (çok düğümlü, karmaşık akıl yürütme)
    #   - deepseek-v4.1-flash: definition + authority_temporal (orta; kurum/yürürlük bağlamı)
    #   - gemma-4-31b: single_article (tek madde, basit)
    #   - qwen3.8-flash-next: abstention (kısa, bilgi-yetersiz soruları)
    # Hesap toplam sınırı 4 eşzamanlı olduğu için 4 model tek 4-worker havuzda harmanlanır.
    def assign_fast_model(task: dict[str, Any]) -> str:
        cat = task["category"]
        if cat in ("multi_hop", "law_regulation"):
            return "glm-5.3"
        if cat in ("definition", "authority_temporal"):
            return "deepseek-v4.1-flash"
        if cat == "single_article":
            return "gemma-4-31b"
        return "qwen3.8-flash-next"

    def process_task(task: dict[str, Any]) -> None:
        tid = task["task_id"]
        model = assign_fast_model(task)
        sys_p, user_p = build_user_prompt(task)
        valid_ids = {nd["id"] for nd in task["nodes"]}
        node_texts = [nd["metin"] for nd in task["nodes"]]
        is_abs = task["category"] == "abstention"

        try:
            call_kwargs = dict(
                system_prompt=sys_p, user_prompt=user_p, max_tokens=2048,
                temperature=0.45, thinking=False, seed=2026,
            )
            try:
                res = client.chat_json(model=model, max_attempts=4 if model == "glm-5.3" else 10, **call_kwargs)
            except Exception as glm_err:  # noqa: BLE001
                if model != "glm-5.3":
                    raise
                # glm-5.3 sunucuda dolu (503) ya da zaman aşımı: görev kaybolmasın, yedek modelle üretilir.
                # Kayıtlara gerçekten üreten model yazılır (tezde model dağılımı doğru raporlanır).
                print(f"  [D1 YEDEK MODEL] {tid}: glm-5.3 yanıt vermedi ({str(glm_err)[:60]}), deepseek-v4.1-flash ile üretiliyor", flush=True)
                model = "deepseek-v4.1-flash"
                res = client.chat_json(model=model, **call_kwargs)
            qlist = res.get("questions") or res.get("items") or []
            records: list[dict[str, Any]] = []
            for idx, q in enumerate(qlist, 1):
                if not isinstance(q, dict):
                    continue
                q_txt = str(q.get("question") or "").strip()
                a_txt = str(q.get("expected_answer") or "").strip()
                if len(q_txt) < 18 or len(a_txt) < 15:
                    continue
                if BANNED_PHRASES_RE.search(q_txt):
                    continue

                if is_abs:
                    g_ids: list[str] = []
                    quote = ""
                    q_ok = True
                    a_txt = "Bu soruyu yanıtlamak için mevcut mevzuat korpusunda yeterli bilgi bulunmamaktadır."
                else:
                    raw_gids = q.get("gold_node_ids") or []
                    if isinstance(raw_gids, str):
                        raw_gids = [raw_gids]
                    g_ids = [g for g in raw_gids if g in valid_ids]
                    if not g_ids:
                        g_ids = [nd["id"] for nd in task["nodes"]]
                    quote = str(q.get("evidence_quote") or "").strip()
                    q_ok = verify_evidence_quote(quote, node_texts)

                records.append(
                    {
                        "id": f"Q_{tid}_{idx}",
                        "task_id": tid,
                        "split": task["split"],
                        "category": task["category"],
                        "abstention_subtype": task.get("abstention_subtype"),
                        "question": q_txt,
                        "expected_answer": a_txt,
                        "must_abstain": is_abs,
                        "gold_node_ids": g_ids,
                        "source_node_ids": [nd["id"] for nd in task["nodes"]],
                        "evidence_quote": quote,
                        "quote_verified": q_ok,
                        "hop_count": task.get("hop_count", 0),
                        "requires_regulation": bool(task.get("requires_regulation", False)),
                        "difficulty": str(q.get("difficulty") or "medium").lower(),
                        "generator_model": model,
                        "human_status": "pending",
                    }
                )

            with io_lock:
                with RAW_QA_PATH.open("a", encoding="utf-8") as fq:
                    for rec in records:
                        fq.write(json.dumps(rec, ensure_ascii=False) + "\n")
                with DONE_TASKS_PATH.open("a", encoding="utf-8") as fd:
                    fd.write(json.dumps({"task_id": tid, "count": len(records), "model": model}) + "\n")
                progress["done_tasks"] += 1
                progress["total_qs"] += len(records)
                dt = progress["done_tasks"]
                if dt % 10 == 0 or dt == len(all_tasks):
                    elapsed = max(1.0, time.time() - t_start)
                    rate = (dt - len(done_ids)) / elapsed
                    eta_m = ((len(all_tasks) - dt) / rate / 60.0) if rate > 0 else 0
                    msg = (
                        f"D1 paralel üretim: {dt}/{len(all_tasks)} paket | "
                        f"{progress['total_qs']} ham soru | kalan ~{eta_m:.1f} dk"
                    )
                    tracker.set_phase("D1", "running", msg, 100.0 * dt / len(all_tasks))
                    print(f"  [D1] {msg}", flush=True)
        except Exception as e:
            with io_lock:
                progress["failed"] += 1
                print(f"  [D1 HATA] {tid} ({model}): {e}", flush=True)

    # EVREN yoğunluk limiti toplam 4 eşzamanlı istek (model başı <= 2):
    # 3 modeli harmanlayıp tek 4-worker havuzda çalıştır -> 0 429, 0 tıkanma, 4/4 tam doluluk!
    buckets_m: dict[str, list[dict[str, Any]]] = {
        "glm-5.3": [], "deepseek-v4.1-flash": [], "gemma-4-31b": [], "qwen3.8-flash-next": [],
    }
    for t in pending:
        buckets_m[assign_fast_model(t)].append(t)
    interleaved: list[dict[str, Any]] = []
    max_len = max((len(v) for v in buckets_m.values()), default=0)
    for i in range(max_len):
        for mname in ("glm-5.3", "gemma-4-31b", "deepseek-v4.1-flash", "qwen3.8-flash-next"):
            if i < len(buckets_m[mname]):
                interleaved.append(buckets_m[mname][i])

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(process_task, t) for t in interleaved]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()

    # Hata alan tekil görev kaldıysa son bir temiz kurtarma geçişi yap (kayıpsız!)
    done_after = load_done_tasks()
    retry_left = [t for t in all_tasks if t["task_id"] not in done_after]
    if retry_left:
        print(f"  [D1 KURTARMA] {len(retry_left)} başarısız görev yeniden deneniyor...", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(process_task, t) for t in retry_left]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    tracker.mark_phase_done(
        "D1",
        f"D1 tamamlandı: {progress['done_tasks']}/{len(all_tasks)} paket, {progress['total_qs']} ham soru (hata={progress['failed']}).",
    )
    print(f"\n[D1 BİTTİ] Ham soru={progress['total_qs']} | Hata={progress['failed']} | Model stats={client.stats}", flush=True)


if __name__ == "__main__":
    main()
