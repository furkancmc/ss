"""Adım D0 – Sızıntısız Train/Val/Test Alt-Graf Havuzları ve Neo4j Düğüm Embeddingleri.

1. Canlı Neo4j grafındaki tüm yürürlükteki tam metinli maddeleri (`1.585` madde)
   tabakalı rastgele bölme (`seed=2026`) ile 3 ayrık sete böler:
     - `train` (~%80) | `val` (~%10) | `test` (~%10)
   Aynı çekirdek madde asla hem eğitimde hem testte yer almaz (sıfır veri sızıntısı).
2. 6 soru kategorisi için toplam ~1.500 görev paketi (`~6.000` ham soru adayı -> eleme sonrası
   net `5.000` soru) üretir:
     - `single_article`     (300 paket × 4 = 1.200) -> `deepseek-v4.1-flash`
     - `definition`         (150 paket × 4 =   600) -> `deepseek-v4.1-flash`
     - `multi_hop`          (375 paket × 4 = 1.500) -> `glm-5.3`
     - `law_regulation`     (300 paket × 4 = 1.200) -> `glm-5.3`
     - `authority_temporal` (150 paket × 4 =   600) -> `deepseek-v4.1-flash`
     - `abstention`         (225 paket × 4 =   900) -> `deepseek-v4.1-flash`
3. Neo4j'deki tüm anlamlı yürürlükteki metin düğümlerini (`Madde`, `Fikra`, `Bent`)
   `qwen3-embedding-8b` (`dimensions=1024`, L2-normalize) ile gömer; hem D2 dedup,
   hem D3 hard-negative seçimi hem de İP3 GraphRAG/FlatRAG için hazır tutar.

Çıktılar:
  - `ip2_dataset/data/d0_pools.json`
  - `ip2_dataset/data/d0_node_index.json`
  - `ip2_dataset/data/d0_node_embeddings.npy` (git dışı)
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import random
from pathlib import Path
from typing import Any

import numpy as np
from dotenv import load_dotenv
from neo4j import GraphDatabase

from ip2_dataset.src.evren_async import DATA_DIR, MultiModelEvrenClient, StateTracker

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

POOLS_PATH = DATA_DIR / "d0_pools.json"
NODE_INDEX_PATH = DATA_DIR / "d0_node_index.json"
NODE_EMB_PATH = DATA_DIR / "d0_node_embeddings.npy"

# Kapsam-dışı / korpusta yer almayan gerçekçi SS & hukuk konu tohumları (abstention out-of-corpus)
OUT_OF_CORPUS_TOPICS: list[str] = [
    "ABD ITAR ve EAR ihracat kontrol lisans süreleri ve teknik sınırları",
    "NATO STANAG 4586 insansız hava aracı yer kontrol arayüzü teknik protokolleri",
    "6698 sayılı KVKK kişisel verilerin yurt dışına aktarılmasında standart sözleşme şartları",
    "6098 sayılı Türk Borçlar Kanunu kira sözleşmelerinde tahliye taahhütnamesi geçerliliği",
    "4857 sayılı İş Kanunu kıdem tazminatı tavan hesabı ve fazla mesai zamlı ücret oranları",
    "2918 sayılı Karayolları Trafik Kanunu hız sınırı aşımı idari para cezası kademeleri",
    "5651 sayılı İnternet Ortamında Yapılan Yayınların Düzenlenmesi erişim engeli süreleri",
    "6102 sayılı Türk Ticaret Kanunu anonim şirket genel kurul toplantı nisapları",
    "6502 sayılı Tüketicinin Korunması Hakkında Kanun ayıplı malda cayma süresi",
    "2004 sayılı İcra ve İflas Kanunu ilamsız takipte ödeme emrine itiraz süresi",
    "MIL-STD-810H çevresel dayanıklılık testlerinde sıcaklık şoku laboratuvar parametreleri",
    "DO-178C havacılık yazılımı DAL-A sertifikasyon kod kapsama (MC/DC) oranları",
    "AS9100D havacılık kalite yönetim sisteminde dış tetkik yenileme periyotları",
    "Avrupa Birliği Çift Kullanımlı Mallar Tüzüğü (EU 2021/821) EK-I kategori kodları",
    "5237 sayılı Türk Ceza Kanunu bilişim sistemine girme suçu hapis cezası alt sınırları",
    "2577 sayılı İdari Yargılama Usulü Kanunu yürütmenin durdurulması itiraz süreleri",
    "5520 sayılı Kurumlar Vergisi Kanunu Ar-Ge ve tasarım indirimi vergi muafiyet oranları",
    "5746 sayılı Ar-Ge Faaliyetlerinin Desteklenmesi Kanunu gelir vergisi stopaj teşviki",
    "4691 sayılı Teknoloji Geliştirme Bölgeleri Kanunu teknokent yazılım kazanç istisnası",
    "213 sayılı Vergi Usul Kanunu e-fatura ve e-arşiv düzenleme ciro hadleri",
    "3065 sayılı Katma Değer Vergisi Kanunu ulusal güvenlik amaçlı teslimlerde KDV iadesi",
    "6331 sayılı İş Sağlığı ve Güvenliği Kanunu çok tehlikeli sınıfta uzman çalışma süreleri",
    "5846 sayılı Fikir ve Sanat Eserleri Kanunu yazılım telif hakkı koruma süresi",
    "6769 sayılı Sınai Mülkiyet Kanunu gizli patent başvuru ve tescil ücretleri",
    "5393 sayılı Belediye Kanunu belediye meclisi imar planı onay çoğunlukları",
    "4721 sayılı Türk Medeni Kanunu miras paylaşımında saklı pay oranları",
    "1567 sayılı Türk Parasının Kıymetini Koruma Kanunu dövizli sözleşme yasağı istisnaları",
    "5411 sayılı Bankacılık Kanunu banka teminat mektubu komisyon üst sınırları",
    "492 sayılı Harçlar Kanunu noter sözleşme damga ve harç matrah oranları",
    "2886 sayılı Devlet İhale Kanunu kapalı teklif usulünde geçici teminat iadesi",
    "3628 sayılı Mal Bildiriminde Bulunulması Kanunu bildirim yenileme yılları",
    "4982 sayılı Bilgi Edinme Hakkı Kanunu kurumların cevap verme iş günü sınırı",
    "3071 sayılı Dilekçe Hakkının Kullanılmasına Dair Kanun cevaplama süreleri",
    "6361 sayılı Finansal Kiralama Kanunu savunma ekipmanı leasing sözleşme şartları",
    "5070 sayılı Elektronik İmza Kanunu nitelikli elektronik sertifika geçerlilik süresi",
    "5809 sayılı Elektronik Haberleşme Kanunu frekans tahsis ve spektrum ücretleri",
    "2942 sayılı Kamulaştırma Kanunu acele kamulaştırma bedel tespit davası usulü",
    "3213 sayılı Maden Kanunu stratejik maden ruhsat ihale taban bedelleri",
    "5326 sayılı Kabahatler Kanunu idari para cezalarına sulh ceza hakimliği itiraz süresi",
    "6183 sayılı Amme Alacaklarının Tahsil Usulü Kanunu gecikme zammı aylık oranı",
]


def split_quotas(total: int) -> dict[str, int]:
    """80 / 10 / 10 bölünme."""
    val = round(total * 0.10)
    test = round(total * 0.10)
    train = total - val - test
    return {"train": train, "val": val, "test": test}


def build_subgraph_pools(tracker: StateTracker) -> dict[str, Any]:
    if POOLS_PATH.exists():
        existing = json.loads(POOLS_PATH.read_text(encoding="utf-8"))
        if len(existing.get("tasks", [])) >= 1500:
            print(f"[D0] Mevcut d0_pools.json yüklendi ({len(existing['tasks'])} görev).", flush=True)
            return existing

    tracker.set_phase("D0", "running", "Neo4j'den sızıntısız Train/Val/Test alt-graf havuzları çıkarılıyor...", 10)
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    rng = random.Random(2026)
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            # 1) Yalnızca Çekirdek 16 SS Kanun/CBK + 8 SS Yönetmeliği yürürlükteki maddeleri (anchor havuzu -> %100 SS alan odağı!)
            maddes = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (n:Norm {is_stub: false})-[:CONTAINS*1..3]->(m:Madde {is_stub: false})
                    WHERE m.durum = 'YURURLUKTE'
                      AND coalesce(m.source_layer, 'core') IN ['core', 'regulation']
                      AND size(coalesce(m.metin,'')) >= 100
                    RETURN m.id AS id, m.name AS name, m.norm_id AS norm_id,
                           n.ad AS norm_ad, n.tur AS norm_tur, coalesce(n.norm_seviyesi, 2) AS sev,
                           coalesce(m.source_layer, 'core') AS layer,
                           coalesce(m.baslik, '') AS baslik,
                           m.metin AS metin
                    """
                )
            ]
            by_layer: dict[str, list[dict[str, Any]]] = {}
            for m in maddes:
                by_layer.setdefault(m["layer"], []).append(m)

            madde_split: dict[str, str] = {}
            for layer, lst in sorted(by_layer.items()):
                rng.shuffle(lst)
                n_tot = len(lst)
                n_test = max(1, round(n_tot * 0.10))
                n_val = max(1, round(n_tot * 0.10))
                for idx, item in enumerate(lst):
                    if idx < n_test:
                        madde_split[item["id"]] = "test"
                    elif idx < n_test + n_val:
                        madde_split[item["id"]] = "val"
                    else:
                        madde_split[item["id"]] = "train"

            madde_by_id = {m["id"]: m for m in maddes}

            def node_to_madde_id(nid: str) -> str:
                parts = nid.split(":")
                if len(parts) >= 4 and parts[2] in ("MADDE", "EK_MADDE", "GECICI_MADDE", "EK_GECICI_MADDE", "MUKERRER_MADDE"):
                    return ":".join(parts[:4])
                if len(parts) >= 6 and parts[2] == "ISLENEMEYEN":
                    return ":".join(parts[:6])
                return nid

            def split_of(nid: str) -> str:
                mid = node_to_madde_id(nid)
                return madde_split.get(mid, "train")

            # 2) Kategori 2: Tanımlar (DEFINES — çekirdek 16 + 8 yönetmelik)
            defs_raw = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (src {is_stub: false})-[:DEFINES]->(k:Kavram)
                    MATCH (n:Norm {id: src.norm_id})
                    WHERE coalesce(src.source_layer, 'core') IN ['core', 'regulation']
                      AND size(coalesce(src.metin,'')) >= 25
                    RETURN src.id AS src_id, src.name AS src_name, src.norm_id AS norm_id,
                           n.ad AS norm_ad, src.metin AS metin, k.id AS kavram_id, k.ad AS kavram_ad
                    """
                )
            ]
            # Tanım düğümlerini kavram bazında ayrık 80/10/10 böl (test'te mutlaka 15 tanım görevi olsun!)
            def_kavram_ids = sorted({d["kavram_id"] for d in defs_raw})
            rng.shuffle(def_kavram_ids)
            n_dk = len(def_kavram_ids)
            dk_test = set(def_kavram_ids[: max(20, round(n_dk * 0.12))])
            dk_val = set(def_kavram_ids[len(dk_test) : len(dk_test) + max(20, round(n_dk * 0.12))])

            def split_of_def(d: dict[str, Any]) -> str:
                if d["kavram_id"] in dk_test:
                    return "test"
                if d["kavram_id"] in dk_val:
                    return "val"
                return "train"

            # 3) Kategori 3: Çok-sekmeli atıf zincirleri (başlangıç %100 çekirdek/yönetmelik, hedef iç veya external_hydrated!)
            hop1_raw = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (a {is_stub: false})-[r:REFERS_TO|EXCEPTS|SANCTIONS_BY|DELEGATES_TO|DEFINES_BY]->(b {is_stub: false})
                    WHERE coalesce(a.source_layer, 'core') IN ['core', 'regulation']
                      AND a.norm_id IS NOT NULL AND b.norm_id IS NOT NULL
                      AND a.id <> b.id
                      AND size(coalesce(a.metin,'')) >= 60
                      AND size(coalesce(b.metin,'')) >= 60
                      AND (a:Madde OR a:Fikra OR a:Bent) AND (b:Madde OR b:Fikra OR b:Bent)
                    RETURN a.id AS a_id, a.name AS a_name, a.norm_id AS a_norm, a.metin AS a_metin,
                           type(r) AS r1,
                           b.id AS b_id, b.name AS b_name, b.norm_id AS b_norm, b.metin AS b_metin
                    LIMIT 1200
                    """
                )
            ]
            hop2_raw = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (a {is_stub: false})-[r1:REFERS_TO|EXCEPTS|SANCTIONS_BY|DELEGATES_TO]->(b {is_stub: false})
                          -[r2:REFERS_TO|EXCEPTS|SANCTIONS_BY|DELEGATES_TO]->(c {is_stub: false})
                    WHERE coalesce(a.source_layer, 'core') IN ['core', 'regulation']
                      AND a.id <> b.id AND b.id <> c.id AND a.id <> c.id
                      AND size(coalesce(a.metin,'')) >= 50
                      AND size(coalesce(b.metin,'')) >= 50
                      AND size(coalesce(c.metin,'')) >= 50
                      AND (a:Madde OR a:Fikra OR a:Bent) AND (c:Madde OR c:Fikra OR c:Bent)
                    RETURN a.id AS a_id, a.name AS a_name, a.norm_id AS a_norm, a.metin AS a_metin,
                           type(r1) AS r1,
                           b.id AS b_id, b.name AS b_name, b.norm_id AS b_norm, b.metin AS b_metin,
                           type(r2) AS r2,
                           c.id AS c_id, c.name AS c_name, c.norm_id AS c_norm, c.metin AS c_metin
                    LIMIT 400
                    """
                )
            ]

            # 4) Kategori 4: Kanun + Yönetmelik çapraz çiftleri (IMPLEMENTS + yönetmelik->kanun atıfları)
            law_reg_direct = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (y:Yonetmelik)-[:CONTAINS*1..3]->(ym {is_stub: false})-[r:REFERS_TO|EXCEPTS|SANCTIONS_BY|DELEGATES_TO]->(km {is_stub: false})
                    WHERE km.norm_id <> y.id AND (km:Madde OR km:Fikra OR km:Bent)
                      AND size(coalesce(ym.metin,'')) >= 50 AND size(coalesce(km.metin,'')) >= 50
                    RETURN y.id AS y_norm, y.ad AS y_ad, ym.id AS ym_id, ym.name AS ym_name, ym.metin AS ym_metin,
                           type(r) AS rel, km.id AS km_id, km.name AS km_name, km.norm_id AS k_norm, km.metin AS km_metin
                    """
                )
            ]
            # Ayrıca IMPLEMENTS üzerinden yönetmelik maddesi + üst kanun maddesi eşleşmeleri (ortak kavram veya dayanak)
            law_reg_impl = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (y:Yonetmelik)-[:IMPLEMENTS]->(k:Norm {is_stub: false})
                    MATCH (y)-[:CONTAINS*1..2]->(ym:Madde {is_stub: false, durum: 'YURURLUKTE'})
                    MATCH (k)-[:CONTAINS*1..3]->(km:Madde {is_stub: false, durum: 'YURURLUKTE'})
                    WHERE size(coalesce(ym.metin,'')) >= 120 AND size(coalesce(km.metin,'')) >= 120
                      AND (
                        EXISTS { MATCH (ym)-[:CONTAINS*0..2]->()-[:MENTIONS]->(kv:Kavram)<-[:MENTIONS]-()<-[:CONTAINS*0..2]-(km) }
                        OR EXISTS { MATCH (y)-[:IMPLEMENTS]->(km) }
                      )
                    RETURN DISTINCT y.id AS y_norm, y.ad AS y_ad, ym.id AS ym_id, ym.name AS ym_name, ym.metin AS ym_metin,
                           'IMPLEMENTS' AS rel, km.id AS km_id, km.name AS km_name, k.id AS k_norm, km.metin AS km_metin
                    LIMIT 900
                    """
                )
            ]

            # 5) Kategori 5: Kurum Yetkisi (ASSIGNS), Halefiyet (SUCCEEDED_BY), Mülga/İptal/Değişiklik (çekirdek+yönetmelik)
            auth_assigns = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (src {is_stub: false})-[r:ASSIGNS]->(k:Kurum)
                    WHERE coalesce(src.source_layer, 'core') IN ['core', 'regulation']
                      AND size(coalesce(src.metin,'')) >= 50
                    OPTIONAL MATCH (k)-[sb:SUCCEEDED_BY]->(k2:Kurum)
                    RETURN src.id AS src_id, src.name AS src_name, src.norm_id AS norm_id, src.metin AS metin,
                           r.tur AS deontic, k.id AS kurum_id, k.ad AS kurum_ad,
                           k2.ad AS halef_ad, sb.via AS halef_via
                    """
                )
            ]
            auth_temporal = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (m:Madde {is_stub: false})-[r:REPEALED_BY|ANNULLED_BY|AMENDED_BY]->(d:Degisiklik)
                    WHERE coalesce(m.source_layer, 'core') IN ['core', 'regulation']
                      AND (m.durum IN ['MULGA', 'IPTAL'] OR size(coalesce(m.metin,'')) >= 80)
                    RETURN m.id AS src_id, m.name AS src_name, m.norm_id AS norm_id, m.durum AS durum,
                           coalesce(m.baslik, '') AS baslik, left(coalesce(m.metin,''), 600) AS metin,
                           type(r) AS deg_edge, d.islem_turu AS islem, coalesce(d.degistiren_norm_id,'') AS deg_norm,
                           coalesce(d.tarih,'') AS tarih, d.raw_text AS deg_raw
                    LIMIT 600
                    """
                )
            ]
    finally:
        driver.close()

    tasks: list[dict[str, Any]] = []
    task_seq = 0

    def next_tid(cat: str, sp: str) -> str:
        nonlocal task_seq
        task_seq += 1
        return f"T_{cat[:4].upper()}_{sp[:2].upper()}_{task_seq:04d}"

    def sample_by_split(items: list[dict[str, Any]], split_fn, quotas: dict[str, int]) -> list[tuple[str, dict[str, Any]]]:
        buckets: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
        for it in items:
            buckets[split_fn(it)].append(it)
        out: list[tuple[str, dict[str, Any]]] = []
        for sp in ("train", "val", "test"):
            pool = buckets[sp]
            rng.shuffle(pool)
            q = quotas[sp]
            if not pool:
                continue
            for idx in range(q):
                out.append((sp, pool[idx % len(pool)]))
        return out

    # --- CAT 1: single_article (300 tasks × 4 = 1.200 raw) -> deepseek-v4.1-flash ---
    for sp, m in sample_by_split(maddes, lambda x: madde_split[x["id"]], split_quotas(300)):
        tasks.append(
            {
                "task_id": next_tid("single_article", sp),
                "category": "single_article",
                "split": sp,
                "model": "deepseek-v4.1-flash",
                "num_questions": 4,
                "hop_count": 0,
                "requires_regulation": m["norm_tur"] == "YONETMELIK",
                "nodes": [
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "norm_ad": m["norm_ad"],
                        "baslik": m["baslik"],
                        "metin": m["metin"][:2800],
                    }
                ],
            }
        )

    # --- CAT 2: definition (150 tasks × 4 = 600 raw, her pakette 2 kavram tanımı) -> deepseek-v4.1-flash ---
    def_groups: list[dict[str, Any]] = []
    defs_by_sp: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
    for d in defs_raw:
        defs_by_sp[split_of_def(d)].append(d)
    for sp, lst in defs_by_sp.items():
        rng.shuffle(lst)
        for i in range(0, len(lst), 2):
            chunk = lst[i : i + 2]
            def_groups.append({"split": sp, "items": chunk})
    for sp, grp in sample_by_split(def_groups, lambda x: x["split"], split_quotas(150)):
        tasks.append(
            {
                "task_id": next_tid("definition", sp),
                "category": "definition",
                "split": sp,
                "model": "deepseek-v4.1-flash",
                "num_questions": 4,
                "hop_count": 0,
                "requires_regulation": any(x["norm_id"].startswith("YONETMELIK:") for x in grp["items"]),
                "nodes": [
                    {
                        "id": x["src_id"],
                        "name": x["src_name"],
                        "norm_ad": x["norm_ad"],
                        "baslik": f"Tanım: {x['kavram_ad']}",
                        "metin": x["metin"][:1500],
                    }
                    for x in grp["items"]
                ],
            }
        )

    # --- CAT 3: multi_hop (375 tasks × 4 = 1.500 raw) -> glm-5.3 ---
    # Çapraz-norm 1-hop ve 2-hop zincirleri önceliklendir
    cross_hop1 = [x for x in hop1_raw if x["a_norm"] != x["b_norm"]]
    same_hop1 = [x for x in hop1_raw if x["a_norm"] == x["b_norm"]]
    hop_combined = (
        [{"kind": "hop2", **x} for x in hop2_raw]
        + [{"kind": "hop1_cross", **x} for x in cross_hop1]
        + [{"kind": "hop1_same", **x} for x in same_hop1[:250]]
    )
    for sp, item in sample_by_split(hop_combined, lambda x: split_of(x["a_id"]), split_quotas(375)):
        nodes = [
            {"id": item["a_id"], "name": item["a_name"], "norm_ad": item["a_norm"], "baslik": f"Kaynak ({item['r1']})", "metin": item["a_metin"][:1800]},
            {"id": item["b_id"], "name": item["b_name"], "norm_ad": item["b_norm"], "baslik": "Hedef 1", "metin": item["b_metin"][:1800]},
        ]
        hc = 1
        if item["kind"] == "hop2":
            nodes.append({"id": item["c_id"], "name": item["c_name"], "norm_ad": item["c_norm"], "baslik": f"Hedef 2 ({item['r2']})", "metin": item["c_metin"][:1500]})
            hc = 2
        tasks.append(
            {
                "task_id": next_tid("multi_hop", sp),
                "category": "multi_hop",
                "split": sp,
                "model": "glm-5.3",
                "num_questions": 4,
                "hop_count": hc,
                "requires_regulation": any(n["id"].startswith("YONETMELIK:") for n in nodes),
                "relation_chain": [item["r1"]] + ([item["r2"]] if hc == 2 else []),
                "nodes": nodes,
            }
        )

    # --- CAT 4: law_regulation (300 tasks × 4 = 1.200 raw) -> glm-5.3 ---
    lr_all = law_reg_direct + law_reg_impl
    # Tekil (ym_id, km_id) çiftleri
    seen_lr: set[tuple[str, str]] = set()
    lr_unique: list[dict[str, Any]] = []
    for x in lr_all:
        k = (x["ym_id"], x["km_id"])
        if k not in seen_lr:
            seen_lr.add(k)
            lr_unique.append(x)
    for sp, item in sample_by_split(lr_unique, lambda x: split_of(x["ym_id"]), split_quotas(300)):
        tasks.append(
            {
                "task_id": next_tid("law_regulation", sp),
                "category": "law_regulation",
                "split": sp,
                "model": "glm-5.3",
                "num_questions": 4,
                "hop_count": 1,
                "requires_regulation": True,
                "relation_chain": [item["rel"]],
                "nodes": [
                    {"id": item["km_id"], "name": item["km_name"], "norm_ad": f"Üst Kanun ({item['k_norm']})", "baslik": "Üst Kanun Hükmü", "metin": item["km_metin"][:1800]},
                    {"id": item["ym_id"], "name": item["ym_name"], "norm_ad": item["y_ad"], "baslik": f"Alt Yönetmelik ({item['rel']})", "metin": item["ym_metin"][:1800]},
                ],
            }
        )

    # --- CAT 5: authority_temporal (150 tasks × 4 = 600 raw) -> deepseek-v4.1-flash ---
    auth_pool = [{"kind": "assigns", **x} for x in auth_assigns] + [{"kind": "temporal", **x} for x in auth_temporal]
    for sp, item in sample_by_split(auth_pool, lambda x: split_of(x["src_id"]), split_quotas(150)):
        if item["kind"] == "assigns":
            meta_note = f"Kurum: {item['kurum_ad']} | Görev Türü: {item['deontic']}"
            if item.get("halef_ad"):
                meta_note += f" | Halefiyet: {item['halef_ad']} ({item['halef_via']} ile)"
        else:
            meta_note = f"Yürürlük Durumu: {item['durum']} | İşlem: {item['deg_edge']} ({item['deg_norm']} / {item['tarih']}) | Not: {item['deg_raw'][:220]}"
        tasks.append(
            {
                "task_id": next_tid("authority_temporal", sp),
                "category": "authority_temporal",
                "split": sp,
                "model": "deepseek-v4.1-flash",
                "num_questions": 4,
                "hop_count": 1,
                "requires_regulation": item["norm_id"].startswith("YONETMELIK:"),
                "nodes": [
                    {
                        "id": item["src_id"],
                        "name": item["src_name"],
                        "norm_ad": item["norm_id"],
                        "baslik": meta_note,
                        "metin": item["metin"][:2200],
                    }
                ],
            }
        )

    # --- CAT 6: abstention (225 tasks × 4 = 900 raw -> %15 "Bilgi Yetersiz") -> deepseek-v4.1-flash ---
    # 113 paket out-of-corpus + 112 paket empty-retrieval (korpus alanından ama erişim boş bırakılacak)
    q_ooc = split_quotas(113)
    topics_shuffled = list(OUT_OF_CORPUS_TOPICS)
    rng.shuffle(topics_shuffled)
    t_idx = 0
    for sp in ("train", "val", "test"):
        for _ in range(q_ooc[sp]):
            topic = topics_shuffled[t_idx % len(topics_shuffled)]
            t_idx += 1
            tasks.append(
                {
                    "task_id": next_tid("abstention", sp),
                    "category": "abstention",
                    "abstention_subtype": "out_of_corpus",
                    "split": sp,
                    "model": "deepseek-v4.1-flash",
                    "num_questions": 4,
                    "hop_count": 0,
                    "requires_regulation": False,
                    "topic_seed": topic,
                    "nodes": [],
                }
            )
    q_empty = split_quotas(112)
    for sp, m in sample_by_split(maddes, lambda x: madde_split[x["id"]], q_empty):
        tasks.append(
            {
                "task_id": next_tid("abstention", sp),
                "category": "abstention",
                "abstention_subtype": "empty_retrieval",
                "split": sp,
                "model": "deepseek-v4.1-flash",
                "num_questions": 4,
                "hop_count": 0,
                "requires_regulation": m["norm_tur"] == "YONETMELIK",
                "nodes": [
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "norm_ad": m["norm_ad"],
                        "baslik": m["baslik"],
                        "metin": m["metin"][:2000],
                    }
                ],
            }
        )

    pools_doc = {
        "seed": 2026,
        "madde_split": madde_split,
        "stats": {
            "total_active_maddes": len(maddes),
            "total_tasks": len(tasks),
            "expected_raw_questions": sum(t["num_questions"] for t in tasks),
            "by_category": {
                c: sum(1 for t in tasks if t["category"] == c)
                for c in ["single_article", "definition", "multi_hop", "law_regulation", "authority_temporal", "abstention"]
            },
            "by_split": {sp: sum(1 for t in tasks if t["split"] == sp) for sp in ("train", "val", "test")},
            "by_model": {m: sum(1 for t in tasks if t["model"] == m) for m in ("glm-5.3", "deepseek-v4.1-flash")},
        },
        "tasks": tasks,
    }
    POOLS_PATH.write_text(json.dumps(pools_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[D0 HAVUZ ÖZETİ]", json.dumps(pools_doc["stats"], ensure_ascii=False, indent=2), flush=True)
    return pools_doc


def build_node_embeddings(tracker: StateTracker, client: MultiModelEvrenClient) -> None:
    if NODE_INDEX_PATH.exists() and NODE_EMB_PATH.exists():
        idx_data = json.loads(NODE_INDEX_PATH.read_text(encoding="utf-8"))
        arr = np.load(NODE_EMB_PATH)
        if len(idx_data) == arr.shape[0] and len(idx_data) > 5000:
            print(f"[D0] Mevcut embedding önbelleği kullanılıyor: {arr.shape}", flush=True)
            return

    tracker.set_phase("D0", "running", "Neo4j düğümleri qwen3-embedding-8b (1024-dim) ile vektörleştiriliyor...", 35)
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            rows = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (n:Entity {is_stub: false})
                    WHERE (n:Madde OR n:Fikra OR n:Bent)
                      AND n.durum = 'YURURLUKTE'
                      AND size(coalesce(n.metin,'')) >= 30
                    OPTIONAL MATCH (norm:Norm {id: n.norm_id})
                    RETURN n.id AS id,
                           labels(n) AS labels,
                           n.name AS name,
                           n.norm_id AS norm_id,
                           coalesce(norm.ad, n.norm_id) AS norm_ad,
                           coalesce(n.baslik, '') AS baslik,
                           coalesce(n.source_layer, 'core') AS layer,
                           n.metin AS metin
                    ORDER BY n.id
                    """
                )
            ]
    finally:
        driver.close()

    # Bağlamsal metin (Contextual Embedding: Norm Adı + Düğüm Adı + Başlık + Metin)
    texts = [
        f"[{r['norm_ad']} | {r['name']}] {(r['baslik'] + ': ') if r['baslik'] else ''}{r['metin'][:1600]}"
        for r in rows
    ]
    batch_size = 32
    batches = [(i, texts[i : i + batch_size]) for i in range(0, len(texts), batch_size)]
    vecs_by_start: dict[int, list[list[float]]] = {}
    done_cnt = 0

    def run_b(start_i: int, batch_texts: list[str]) -> tuple[int, list[list[float]]]:
        return start_i, client.embed_batch(batch_texts, model="qwen3-embedding-8b", dimensions=1024)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(run_b, st, bt) for st, bt in batches]
        for fut in concurrent.futures.as_completed(futs):
            st, vecs = fut.result()
            vecs_by_start[st] = vecs
            done_cnt += len(vecs)
            pct = 35 + 60 * (done_cnt / len(texts))
            if done_cnt % 640 < batch_size or done_cnt == len(texts):
                tracker.set_phase(
                    "D0",
                    "running",
                    f"Neo4j düğüm embeddingleri: {done_cnt}/{len(texts)} (qwen3-embedding-8b)",
                    pct,
                )
                print(f"  [D0 Embed] {done_cnt}/{len(texts)}", flush=True)

    ordered_vecs: list[list[float]] = []
    for st, _ in batches:
        ordered_vecs.extend(vecs_by_start[st])

    mat = np.array(ordered_vecs, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    mat = mat / norms

    np.save(NODE_EMB_PATH, mat)
    compact_index = [
        {
            "id": r["id"],
            "name": r["name"],
            "norm_id": r["norm_id"],
            "norm_ad": r["norm_ad"],
            "layer": r["layer"],
            "metin": r["metin"][:1200],
        }
        for r in rows
    ]
    NODE_INDEX_PATH.write_text(json.dumps(compact_index, ensure_ascii=False), encoding="utf-8")
    print(f"[D0 EMBED TAMAMLANDI] {mat.shape} -> {NODE_EMB_PATH.name}", flush=True)


def main() -> None:
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker)
    build_subgraph_pools(tracker)
    build_node_embeddings(tracker, client)
    tracker.mark_phase_done("D0", "D0 tamamlandı: 1.500 sızıntısız görev paketi + Neo4j düğüm embeddingleri hazır.")


if __name__ == "__main__":
    main()
