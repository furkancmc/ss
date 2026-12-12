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
import re
import zlib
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

# Kapsam-dışı / korpusta yer almayan gerçekçi SS & hukuk konu tohumları (abstention out-of-corpus; 125+ benzersiz konu)
OUT_OF_CORPUS_TOPICS: list[str] = [
    "ABD ITAR ve EAR ihracat kontrol lisans süreleri ve teknik sınırları",
    "NATO STANAG 4586 insansız hava aracı yer kontrol arayüzü teknik protokolleri",
    "6698 sayılı KVKK kişisel verilerin yurt dışına aktarılmasında standart sözleşme şartları",
    "2918 sayılı Karayolları Trafik Kanunu hız sınırı aşımı idari para cezası kademeleri",
    "5651 sayılı İnternet Ortamında Yapılan Yayınların Düzenlenmesi erişim engeli süreleri",
    "6502 sayılı Tüketicinin Korunması Hakkında Kanun ayıplı malda cayma süresi",
    "MIL-STD-810H çevresel dayanıklılık testlerinde sıcaklık şoku laboratuvar parametreleri",
    "DO-178C havacılık yazılımı DAL-A sertifikasyon kod kapsama (MC/DC) oranları",
    "AS9100D havacılık kalite yönetim sisteminde dış tetkik yenileme periyotları",
    "Avrupa Birliği Çift Kullanımlı Mallar Tüzüğü (EU 2021/821) EK-I kategori kodları",
    "2577 sayılı İdari Yargılama Usulü Kanunu yürütmenin durdurulması itiraz süreleri",
    "5746 sayılı Ar-Ge Faaliyetlerinin Desteklenmesi Kanunu gelir vergisi stopaj teşviki",
    "4691 sayılı Teknoloji Geliştirme Bölgeleri Kanunu teknokent yazılım kazanç istisnası",
    "6331 sayılı İş Sağlığı ve Güvenliği Kanunu çok tehlikeli sınıfta uzman çalışma süreleri",
    "5846 sayılı Fikir ve Sanat Eserleri Kanunu yazılım telif hakkı koruma süresi",
    "6769 sayılı Sınai Mülkiyet Kanunu gizli patent başvuru ve tescil ücretleri",
    "1567 sayılı Türk Parasının Kıymetini Koruma Kanunu dövizli sözleşme yasağı istisnaları",
    "492 sayılı Harçlar Kanunu noter sözleşme damga ve harç matrah oranları",
    "3628 sayılı Mal Bildiriminde Bulunulması Kanunu bildirim yenileme yılları",
    "4982 sayılı Bilgi Edinme Hakkı Kanunu kurumların cevap verme iş günü sınırı",
    "3071 sayılı Dilekçe Hakkının Kullanılmasına Dair Kanun cevaplama süreleri",
    "6361 sayılı Finansal Kiralama Kanunu savunma ekipmanı leasing sözleşme şartları",
    "5070 sayılı Elektronik İmza Kanunu nitelikli elektronik sertifika geçerlilik süresi",
    "5809 sayılı Elektronik Haberleşme Kanunu frekans tahsis ve spektrum ücretleri",
    "2942 sayılı Kamulaştırma Kanunu acele kamulaştırma bedel tespit davası usulü",
    "3213 sayılı Maden Kanunu stratejik maden ruhsat ihale taban bedelleri",
    "Wassenaar Düzenlemesi Müşterek Askeri Liste (ML) kategori sınıflandırma kriterleri",
    "Füze Teknolojisi Kontrol Rejimi (MTCR) Kategori I faydalı yük ve menzil eşik değerleri",
    "ABD DFARS 252.204-7012 kontrollü sınıflandırılmamış bilgi (CUI) olay bildirim süresi",
    "ABD FAR Part 15 rekabetçi savunma ihalelerinde maliyet ve fiyatlandırma verisi eşikleri",
    "ABD CMMC 2.0 Seviye 2 siber güvenlik olgunluk modeli üçüncü taraf değerlendirme sıklığı",
    "ABD DDTC ITAR Part 129 savunma aracılığı (brokering) yıllık kayıt ve raporlama şartları",
    "ABD EAR Ticaret Kontrol Listesi ECCN 9A610 askeri hava aracı parça ihracat istisnaları",
    "ABD TAA (Technical Assistance Agreement) yabancı uyruklu teknik personel erişim sınırları",
    "ABD Buy American Act ve Berry Amendment savunma tedarikinde yerli metal oranları",
    "Birleşik Krallık Defence and Security Public Contracts Regulations 2011 tek kaynak muafiyetleri",
    "Avrupa Birliği 2009/81/EC Savunma ve Güvenlik Tedarik Direktifi eşik değerleri",
    "Avrupa Birliği PESCO projelerinde üçüncü devlet katılımına ilişkin idari koşullar",
    "Avrupa Birliği EDF (European Defence Fund) konsorsiyum fikri mülkiyet paylaşım kuralları",
    "Avrupa Savunma Ajansı (EDA) ortak tedarik düzenlemelerinde gizlilik sınıflandırması",
    "OCCAR program yönetim sözleşmelerinde fiyat revizyonu ve gecikme cezası formülleri",
    "NATO Destek ve Tedarik Ajansı (NSPA) tedarikçi uygunluk ve güvenlik klerans süreci",
    "NATO AQAP-2110 tasarım, geliştirme ve üretim için kalite güvence doğrulama gereksinimleri",
    "NATO AQAP-2210 AQAP-2110'a ek yazılım kalite güvence planı onay kriterleri",
    "NATO AQAP-2310 havacılık, uzay ve savunma tedarikçileri kalite yönetim ek şartları",
    "NATO SDIP-27 TEMPEST Seviye A elektromanyetik sızıntı zayıflatma test mesafeleri",
    "NATO STANAG 4609 elektro-optik/kızılötesi tam hareketli video (FMV) üstveri profili",
    "NATO STANAG 5516 Link-16 taktik veri bağı J-serisi mesaj formatı ve kripto anahtar döngüsü",
    "NATO STANAG 4591 MELPe düşük bit hızlı askeri ses kodlama standardı bant genişliği",
    "NATO STANAG 4175 taktik füze fırlatma arayüzü elektriksel uyumluluk şartları",
    "NATO STANAG 4671 insansız hava aracı sistemleri uçuşa elverişlilik yapısal emniyet katsayısı",
    "NATO STANAG 4703 hafif insansız hava sistemleri yer çarpma enerjisi sınıflandırması",
    "NATO STANAG 7085 müşterek istihbarat görüntü veri bağı yüksek bant genişliği frekansları",
    "MIL-STD-461G RE102 ışıma yoluyla elektromanyetik emisyon sınır eğrileri",
    "MIL-STD-1553B çift yedekli askeri aviyonik veri yolu veri iletim hızı ve kelime yapısı",
    "MIL-STD-1760E hava aracı-mühimmat elektriksel arayüz konnektör pin atamaları",
    "MIL-STD-882E sistem güvenliği tehlike risk matrisi ve artık risk onay makamları",
    "MIL-STD-129R askeri sevkiyat ambalajlarında RFID ve IUID barkod etiketleme kuralları",
    "MIL-STD-498 savunma yazılımı geliştirme döngüsünde kritik tasarım gözden geçirme (CDR) çıktıları",
    "MIL-PRF-38535 askeri sınıf radyasyona dayanıklı tümleşik devre QML kalifikasyon sınıfı",
    "MIL-HDBK-217F elektronik ekipman güvenilirlik tahmininde parça gerilim ve MTBF hesabı",
    "RTCA DO-254 havacılık elektronik donanımı DAL-B tasarım güvence doğrulama adımları",
    "RTCA DO-160G Bölüm 22 yıldırım kaynaklı geçici gerilim duyarlılık test dalga formları",
    "RTCA DO-330 yazılım doğrulama araçları için TQL-1'den TQL-5'e araç kalifikasyon seviyeleri",
    "SAE ARP4754A sivil hava aracı ve sistem geliştirme sürecinde güvenlik değerlendirme tahsisi",
    "SAE ARP4761 arıza ağacı analizi (FTA) ve fonksiyonel tehlike değerlendirmesi (FHA)",
    "EASA Part-21 Altbölüm J Tasarım Organizasyonu Onayı (DOA) bağımsız izleme gereklilikleri",
    "FAA TSO-C129a GPS aviyonik ekipman teknik standart onayı çevresel dayanım koşulları",
    "ICAO Ek 10 (Annex 10) Cilt III havacılık telekomünikasyonu VHF veri bağı kanal aralığı",
    "EUROCAE ED-12C yazılım yapılandırma yönetimi ve izlenebilirlik matrisi kuralları",
    "ASD S1000D IETP teknik yayın veri modülü kodlama şeması ve SNS numaralandırma yapısı",
    "ASD S2000M uluslararası savunma malzeme yönetimi ve yedek parça tedarik mesaj tipleri",
    "ASD S3000L lojistik destek analizi (LSA) bakım görev analizi ve arıza modu kodlaması",
    "ISO/IEC 15408 Ortak Kriterler (Common Criteria) EAL4+ güvenlik hedefi değerlendirmesi",
    "ISO/IEC 27001 Ek-A bilgi güvenliği kontrollerinde kriptografik anahtar yaşam döngüsü",
    "ISO 22301 iş sürekliliği yönetim sisteminde kurtarma süresi hedefi (RTO) doğrulaması",
    "ISO 14001 savunma üretim tesislerinde tehlikeli atık yaşam döngüsü denetim aralığı",
    "ISO 45001 savunma sanayii mühimmat dolum tesisleri iş güvenliği risk değerlendirmesi",
    "IEEE 802.1AE MACsec katman-2 savunma ağı şifrelemesinde AES-GCM-256 oturum anahtarı süresi",
    "IEEE 1588v2 PTP hassas zaman senkronizasyonu radar faz dizili anten gecikme toleransı",
    "FIPS 140-3 Seviye 3 donanım güvenlik modülü fiziksel kurcalama algılama ve sıfırlama şartları",
    "NIST SP 800-171 Rev. 3 çok faktörlü kimlik doğrulama ve medya imha standartları",
    "NIST SP 800-53 Rev. 5 yüksek etki temel hattı erişim kontrolü AC-2 denetim gereksinimleri",
    "IEC 61508 SIL-3 emniyetle ilişkili endüstriyel sistemlerde donanım hata toleransı hesabı",
    "IEC 62443-4-2 savunma üretim PLC bileşenleri için güvenlik seviyesi SL-3 gereksinimleri",
    "CMMI-DEV v3.0 Olgunluk Seviyesi 3 süreç alanı değerlendirme SCAMPI A ekibi nitelikleri",
    "ESA ECSS-Q-ST-70-08C uzay sınıfı elektronik kartlarda kurşunlu lehimleme kalite muayenesi",
    "ESA ECSS-E-ST-10-03C uydu fırlatma öncesi akustik ve sinüs titreşim kabul testi süreleri",
    "NASA-STD-8739.4 uzay araçları kablo demeti ve kıvrımlı konnektör işçilik standartları",
    "ITU Radyo Tüzüğü Madde 9 jeosenkron uydu yörünge koordinasyon ve bildirim süresi",
    "IMO SOLAS Bölüm V gemi otomatik tanımlama sistemi (AIS) ve ECDIS yedekleme zorunluluğu",
    "IMO MARPOL Ek VI askeri destek gemileri dışındaki ticari filolarda kükürt oksit emisyon sınırı",
    "UN Birleşmiş Milletler Silah Ticareti Antlaşması (ATT) Madde 6 ve 7 ihracat risk değerlendirmesi",
    "Kimyasal Silahların Yasaklanması Örgütü (OPCW) Çizelge 1 kimyasal bildirim eşikleri",
    "Avustralya Grubu çift kullanımlı biyolojik ekipman ihracat kontrol eşik parametreleri",
    "Nükleer Tedarikçiler Grubu (NSG) Bölüm 2 çift kullanımlı yüksek hızlı kamera kontrol sınırları",
    "WTO Kamu Alımları Anlaşması (GPA) merkezi hükümet mal alımı eşik değerlerinin SDR hesabı",
    "UNCITRAL Kamu Alımları Model Kanunu elektronik eksiltme ve çerçeve anlaşma ilkeleri",
    "FIDIC Gümüş Kitap (Silver Book) anahtar teslimi projelerde yükleniciye geçen zemin riski",
    "FIDIC Kırmızı Kitap (Red Book) Madde 20.1 yüklenici süre uzatımı ve maliyet talep bildirim süresi",
    "ICC Incoterms 2020 CIF ve CIP teslim şekillerinde asgari sigorta teminat klozu farkları",
    "ICC UCP 600 akreditif incelemesinde bankaların belge kontrolü için beş iş günü kuralı",
    "ICSID Tahkim Kuralları uyarınca savunma altyapı yatırımı uyuşmazlıklarında yürütmenin durdurulması",
    "LCIA Londra Uluslararası Tahkim Divanı acil hakem atama başvuru ücret ve süreleri",
    "Avrupa İnsan Hakları Sözleşmesi Ek 1 No'lu Protokol mülkiyet hakkı kamulaştırma bedeli ölçütü",
    "Avrupa Birliği GDPR Madde 33 kişisel veri ihlalinin 72 saat içinde denetim otoritesine bildirimi",
    "Avrupa Birliği AI Act (EU 2024/1689) yüksek riskli yapay zeka sistemleri uygunluk beyanı şartları",
    "Avrupa Birliği NIS2 Direktifi kritik savunma tedarik zinciri siber olay erken uyarı süreleri",
    "Avrupa Birliği CBAM Sınırda Karbon Düzenleme Mekanizması geçiş dönemi üç aylık raporlama yükümlülüğü",
    "Avrupa Birliği REACH Tüzüğü savunma sanayii özel muafiyet başvurularında üye devlet bildirimi",
    "ABD FedRAMP High etki seviyesi bulut sağlayıcılarının sürekli izleme aylık tarama gereklilikleri",
    "ABD Sarbanes-Oxley (SOX) Bölüm 404 iç kontrol etkinliği bağımsız denetçi onay raporu",
    "ABD FCPA (Foreign Corrupt Practices Act) yabancı kamu görevlilerine kolaylaştırma ödemesi yasağı",
    "Birleşik Krallık Bribery Act 2010 ticari kuruluşların rüşveti önleme prosedürü savunması",
    "Almanya KrWaffKontrG Savaş Silahları Kontrol Yasası kapsamında ihracat izni bakanlık onayı",
    "Fransa Code de la commande publique savunma ve güvenlik alımlarında pazarlık usulü şartları",
    "İsviçre Federal Kamu Alımları Yasası (BöB) uluslararası tahkim ve itiraz başvuru süreleri",
    "Japonya Dış Ticaret ve Kambiyo Yasası (FEFTA) savunma teknolojisi transferi ön bildirim eşiği",
    "Güney Kore Savunma Tedarik Programı Yasası (DAPA) offset yükümlülüğü asgari oranı",
    "Singapur Stratejik Mallar Kontrol Yasası (SGCA) aktarma ve transit lisanslama istisnaları",
    "Kanada Controlled Goods Program (CGP) savunma projelerinde güvenlik değerlendirme geçerlilik süresi",
    "Avustralya Defence Trade Controls Act 2012DSGL Liste 1 somut olmayan teknoloji transferi izni",
    "Brezilya Ulusal Sivil Havacılık Ajansı (ANAC) RBAC 21 askeri türev sivil sertifikasyon süreci",
    "Hindistan Savunma Tedarik Prosedürü (DAP 2020) Buy Indian-IDDM asgari yerli içerik oranı",
]


def split_quotas(total: int) -> dict[str, int]:
    """80 / 10 / 10 bölünme."""
    val = round(total * 0.10)
    test = round(total * 0.10)
    train = total - val - test
    return {"train": train, "val": val, "test": test}


def build_subgraph_pools(
    tracker: StateTracker,
    frozen_split: dict[str, str] | None = None,
    write: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Alt-graf görev havuzlarını üretir.

    frozen_split: verilirse madde bölünmesi aynen korunur (yeni maddeler hash ile atanır); böylece
    zaten üretilmiş sağlam sorular yeni bölünmeyle çelişmez. write=False: dosyaya yazmaz (hedefli kip birleştirir).
    """
    if POOLS_PATH.exists() and not force and frozen_split is None:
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

            if frozen_split is not None:
                # Dondurulmuş bölünme: eski atamalar aynen kalır, yalnız yeni maddeler (ör. 4749 m.14/A) hash ile atanır.
                madde_split = dict(frozen_split)
                for m in maddes:
                    if m["id"] not in madde_split:
                        h = zlib.crc32(m["id"].encode("utf-8")) % 100
                        madde_split[m["id"]] = "test" if h < 10 else "val" if h < 20 else "train"

            # Mülga / iptal maddeler de aynı 80/10/10 bölünmeye girer (durum x katman tabakalı);
            # aksi halde authority_temporal'da MULGA/IPTAL'in tamamı sessizce train'e düşer.
            inactive = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (n:Norm {is_stub: false})-[:CONTAINS*1..3]->(m:Madde {is_stub: false})
                    WHERE m.durum IN ['MULGA', 'IPTAL']
                      AND coalesce(m.source_layer, 'core') IN ['core', 'regulation']
                    RETURN m.id AS id, m.durum AS durum, coalesce(m.source_layer, 'core') AS layer
                    """
                )
            ]
            by_strata: dict[tuple[str, str], list[str]] = {}
            for r in inactive:
                if r["id"] not in madde_split:
                    by_strata.setdefault((r["layer"], r["durum"]), []).append(r["id"])
            for _key, ids in sorted(by_strata.items()):
                ids.sort()
                rng.shuffle(ids)
                n_tot = len(ids)
                n_test = max(1, round(n_tot * 0.10)) if n_tot >= 3 else 0
                n_val = max(1, round(n_tot * 0.10)) if n_tot >= 3 else 0
                for idx, mid_ in enumerate(ids):
                    madde_split[mid_] = "test" if idx < n_test else "val" if idx < n_test + n_val else "train"

            # Korpusta metni bulunan (stub olmayan; çekirdek + external_hydrated) normlar.
            # Kapsam-dışı konu listesi bunlarla çakışmamalı; yalnızca atıf stub'ı olanlar gerçekten korpus dışıdır.
            corpus_norm_ids = {r["id"] for r in s.run("MATCH (n:Norm {is_stub: false}) RETURN n.id AS id")}

            madde_by_id = {m["id"]: m for m in maddes}

            def node_to_madde_id(nid: str) -> str:
                parts = nid.split(":")
                if len(parts) >= 4 and parts[2] in ("MADDE", "EK_MADDE", "GECICI_MADDE", "EK_GECICI_MADDE", "MUKERRER_MADDE"):
                    return ":".join(parts[:4])
                if len(parts) >= 6 and parts[2] == "ISLENEMEYEN":
                    return ":".join(parts[:6])
                return nid

            def split_of(nid: str) -> str:
                """Bir düğümün bölünmesi = bağlı olduğu maddenin bölünmesi (bilinmeyen: deterministik hash)."""
                mid = node_to_madde_id(nid)
                sp = madde_split.get(mid)
                if sp is not None:
                    return sp
                h = zlib.crc32(mid.encode("utf-8")) % 100
                return "test" if h < 10 else "val" if h < 20 else "train"

            def group_split(node_ids: list[str]) -> str | None:
                """Çok düğümlü görevin bölünmesi. Çekirdek düğümler farklı bölünmelerdeyse None (görev elenir:
                aksi halde aynı madde hem eğitimde hem testte görünür). Dış (external_hydrated) hedefler yalnız
                atıf hedefi olduğu için bu kontrolden muaftır."""
                splits = {madde_split[mid] for mid in map(node_to_madde_id, node_ids) if mid in madde_split}
                if len(splits) > 1:
                    return None
                return next(iter(splits)) if splits else split_of(node_ids[0])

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
            # Tanım görevleri, tanımı içeren maddenin bölünmesini izler (kavram bazlı bölme, aynı maddeyi hem
            # train hem test yapıyordu: test tanım görevlerinin %100'ü train ile madde paylaşıyordu).
            def split_of_def(d: dict[str, Any]) -> str:
                return split_of(d["src_id"])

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
                    LIMIT 20000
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
                    LIMIT 20000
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
                    LIMIT 20000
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
                    LIMIT 5000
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
            sp_it = split_fn(it)
            if sp_it is not None:  # None = bölünmeler arası sızıntı riski, eleniyor
                buckets[sp_it].append(it)
        out: list[tuple[str, dict[str, Any]]] = []
        for sp in ("train", "val", "test"):
            pool = buckets[sp]
            rng.shuffle(pool)
            q = quotas[sp]
            if len(pool) < q:
                # Sızıntı filtresi val/test havuzunu daraltabilir; tekrar kullanımın boyutu görünür olsun
                print(f"[D0 UYARI] {sp}: havuz {len(pool)} < kota {q} (örnekler tekrar kullanılacak)", flush=True)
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
    def hop_split(x: dict[str, Any]) -> str | None:
        ids = [x["a_id"], x["b_id"]] + ([x["c_id"]] if x["kind"] == "hop2" else [])
        return group_split(ids)

    for sp, item in sample_by_split(hop_combined, hop_split, split_quotas(375)):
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
    for sp, item in sample_by_split(lr_unique, lambda x: group_split([x["ym_id"], x["km_id"]]), split_quotas(300)):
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
    # Konu listesi korpustaki bir kanunla çakışırsa o konu "kapsam dışı" olamaz (2886 / 4857 vakası)
    clash = []
    for topic_ in OUT_OF_CORPUS_TOPICS:
        for num in re.findall(r"\b(\d{1,5})\s+sayılı", topic_):
            if any(f"{pref}:{num}" in corpus_norm_ids for pref in ("KANUN", "KHK", "CBK")):
                clash.append(topic_)
    if clash:
        raise ValueError(f"Kapsam-dışı konu listesi korpustaki kanunlarla çakışıyor: {clash}")
    topics_shuffled = list(dict.fromkeys(OUT_OF_CORPUS_TOPICS))
    if len(topics_shuffled) < 113:
        raise ValueError(f"En az 113 benzersiz kapsam-dışı konu gerekli, {len(topics_shuffled)} var")
    rng.shuffle(topics_shuffled)
    t_idx = 0
    for sp in ("train", "val", "test"):
        for _ in range(q_ooc[sp]):
            # Modulo yok: her konu tek bir bölünmede, bir kez kullanılır (bölünmeler arası konu sızıntısı yok)
            topic = topics_shuffled[t_idx]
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
    pools_doc["_aux"] = {"corpus_norm_ids": sorted(corpus_norm_ids)}
    if not write:
        return pools_doc
    pools_doc.pop("_aux")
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


PRE_POOLS_PATH = DATA_DIR / "d0_pools.pre_incremental.json"
DROPPED_PATH = DATA_DIR / "d0_dropped_tasks.json"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
DONE_TASKS_PATH = DATA_DIR / "d1_done_tasks.jsonl"


def _madde_id(nid: str) -> str:
    parts = nid.split(":")
    if len(parts) >= 4 and parts[2] in ("MADDE", "EK_MADDE", "GECICI_MADDE", "EK_GECICI_MADDE", "MUKERRER_MADDE"):
        return ":".join(parts[:4])
    if len(parts) >= 6 and parts[2] == "ISLENEMEYEN":
        return ":".join(parts[:6])
    return nid


def _rewrite_jsonl_without(path: Path, task_ids: set[str]) -> int:
    """JSONL'den `task_id` kümesine ait satırları atar (orijinal git geçmişinde durur). Atılan satır sayısı döner."""
    if not path.exists():
        return 0
    kept: list[str] = []
    dropped = 0
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        if json.loads(ln).get("task_id") in task_ids:
            dropped += 1
        else:
            kept.append(ln)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    tmp.replace(path)
    return dropped


def build_incremental(tracker: StateTracker) -> dict[str, Any]:
    """Hedefli yenileme: sağlam görevleri korur, sızıntılı/hatalı olanları eler, yalnız boşlukları yeni görevle doldurur."""
    if not PRE_POOLS_PATH.exists():
        PRE_POOLS_PATH.write_text(POOLS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    old = json.loads(PRE_POOLS_PATH.read_text(encoding="utf-8"))
    tracker.set_phase("D0", "running", "Hedefli yenileme: dondurulmuş bölünmeyle yeni aday havuzu çıkarılıyor...", 10)
    fresh = build_subgraph_pools(tracker, frozen_split=old["madde_split"], write=False, force=True)
    split_map: dict[str, str] = fresh["madde_split"]
    corpus_ids = set(fresh["_aux"]["corpus_norm_ids"])

    # 1) Eski görevlerin düğümleri grafta hâlâ var mı?
    all_ids = sorted({n["id"] for t in old["tasks"] for n in t["nodes"]})
    driver = GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
    )
    try:
        with driver.session() as s:
            present = {r["id"] for r in s.run("MATCH (n) WHERE n.id IN $ids RETURN n.id AS id", ids=all_ids)}
    finally:
        driver.close()

    # 2) Eski OOC konuları: korpusla çakışan ve bölünmeler arası tekrar edenler
    topic_pref = {"test": 0, "val": 1, "train": 2}
    topic_splits: dict[str, set[str]] = {}
    for t in old["tasks"]:
        if t.get("abstention_subtype") == "out_of_corpus":
            topic_splits.setdefault(t["topic_seed"], set()).add(t["split"])
    topic_home = {tp: min(sp, key=lambda x: topic_pref[x]) for tp, sp in topic_splits.items()}

    def topic_in_corpus(topic: str) -> bool:
        return any(
            f"{pref}:{num}" in corpus_ids
            for num in re.findall(r"\b(\d{1,5})\s+sayılı", topic)
            for pref in ("KANUN", "KHK", "CBK")
        )

    # 3) Görev bazlı karar
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for t in old["tasks"]:
        reason = None
        if t.get("abstention_subtype") == "out_of_corpus":
            if topic_in_corpus(t["topic_seed"]):
                reason = "konu_korpusta_var"
            elif topic_home[t["topic_seed"]] != t["split"]:
                reason = "konu_birden_fazla_bolunmede"
        else:
            if any(n["id"] not in present for n in t["nodes"]):
                reason = "dayanak_dugum_kayip"
            else:
                core = {split_map[m] for m in (_madde_id(n["id"]) for n in t["nodes"]) if m in split_map}
                if core and core != {t["split"]}:
                    reason = "bolunme_uyumsuz_sizinti"
        if reason:
            dropped.append({"task_id": t["task_id"], "reason": reason, "category": t["category"], "split": t["split"]})
        else:
            kept.append(t)

    # 4) Hücre bazında eksik (bölünme x kategori x alt tür)
    def cell(t: dict[str, Any]) -> tuple[str, str, str]:
        return (t["category"], t.get("abstention_subtype", ""), t["split"])

    need: dict[tuple[str, str, str], int] = {}
    for t in old["tasks"]:
        need[cell(t)] = need.get(cell(t), 0) + 1
    for t in kept:
        need[cell(t)] -= 1

    used_ids = {n["id"] for t in kept for n in t["nodes"]}
    kept_topics = {t["topic_seed"] for t in kept if t.get("abstention_subtype") == "out_of_corpus"}
    seq = max(int(re.search(r"(\d+)$", t["task_id"]).group(1)) for t in old["tasks"])
    new_tasks: list[dict[str, Any]] = []
    rng = random.Random(4242)

    def new_id(cat: str, sp: str) -> str:
        nonlocal seq
        seq += 1
        return f"T_{cat[:4].upper()}_{sp[:2].upper()}_{seq:04d}"

    fresh_by_cell: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for t in fresh["tasks"]:
        fresh_by_cell.setdefault(cell(t), []).append(t)

    free_topics = [x for x in dict.fromkeys(OUT_OF_CORPUS_TOPICS) if x not in kept_topics and not topic_in_corpus(x)]
    rng.shuffle(free_topics)
    short: dict[str, int] = {}
    for key, n_need in sorted(need.items()):
        if n_need <= 0:
            continue
        cat, sub, sp = key
        if sub == "out_of_corpus":
            for _ in range(n_need):
                if not free_topics:
                    short[str(key)] = short.get(str(key), 0) + 1
                    continue
                topic = free_topics.pop()
                new_tasks.append({
                    "task_id": new_id(cat, sp), "category": cat, "abstention_subtype": "out_of_corpus", "split": sp,
                    "model": "deepseek-v4.1-flash", "num_questions": 4, "hop_count": 0,
                    "requires_regulation": False, "topic_seed": topic, "nodes": [],
                })
            continue
        cands = [c for c in fresh_by_cell.get(key, []) if not ({n["id"] for n in c["nodes"]} & used_ids)]
        rng.shuffle(cands)
        if cat == "authority_temporal" and sp in ("val", "test"):
            # val/test'te mülga/iptal kapsamı olsun (eski sette sıfırdı): bunlar öne alınır
            cands.sort(key=lambda c: 0 if re.search(r"Durumu: (MULGA|IPTAL)", c["nodes"][0].get("baslik", "")) else 1)
        for c in cands[:n_need]:
            c = {**c, "task_id": new_id(cat, sp)}
            used_ids |= {n["id"] for n in c["nodes"]}
            new_tasks.append(c)
        if len(cands) < n_need:
            short[str(key)] = n_need - len(cands)
            print(f"[D0 UYARI] {key}: {n_need} görev gerekli, aday havuzunda {len(cands)} var", flush=True)

    tasks = kept + new_tasks
    pools_doc = {
        "seed": 2026,
        "madde_split": split_map,
        "stats": {
            "total_tasks": len(tasks),
            "kept": len(kept),
            "dropped": len(dropped),
            "new": len(new_tasks),
            "unfilled_cells": short,
            "dropped_by_reason": {r: sum(1 for d in dropped if d["reason"] == r) for r in {d["reason"] for d in dropped}},
            "by_category": {c: sum(1 for t in tasks if t["category"] == c) for c in
                            ["single_article", "definition", "multi_hop", "law_regulation", "authority_temporal", "abstention"]},
            "by_split": {sp: sum(1 for t in tasks if t["split"] == sp) for sp in ("train", "val", "test")},
            "val_test_mulga_iptal_tasks": sum(
                1 for t in new_tasks if t["split"] in ("val", "test")
                and re.search(r"Durumu: (MULGA|IPTAL)", (t["nodes"][0].get("baslik", "") if t["nodes"] else ""))
            ),
        },
        "tasks": tasks,
    }
    drop_ids = {d["task_id"] for d in dropped}
    # Soru değişimi panelinin "eski/yeni" karşılaştırması için ham soruların eski halini repo dışında sakla
    snap = ROOT_DIR / "ops" / "backup"
    snap.mkdir(parents=True, exist_ok=True)
    if RAW_QA_PATH.exists() and not (snap / "d1_raw_qa.pre_incremental.jsonl").exists():
        (snap / "d1_raw_qa.pre_incremental.jsonl").write_text(RAW_QA_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    n_raw = _rewrite_jsonl_without(RAW_QA_PATH, drop_ids)
    n_done = _rewrite_jsonl_without(DONE_TASKS_PATH, drop_ids)
    DROPPED_PATH.write_text(json.dumps(dropped, ensure_ascii=False, indent=2), encoding="utf-8")
    POOLS_PATH.write_text(json.dumps(pools_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[D0 HEDEFLİ ÖZET]", json.dumps(pools_doc["stats"], ensure_ascii=False, indent=2), flush=True)
    print(f"[D0] ham sorulardan atılan: {n_raw} satır, done kaydından atılan: {n_done} görev", flush=True)
    return pools_doc


def patch_mulga_coverage() -> dict[str, int]:
    """val/test authority_temporal hücreleri dolu olduğu için MULGA/IPTAL görevi girmemişti: aday varsa,
    aynı sayıda sıradan görev çıkarılıp yerine konur (yeni görevler 9xxx numarasıyla, diğer kimlikler değişmez)."""
    pools = json.loads(POOLS_PATH.read_text(encoding="utf-8"))
    fresh = build_subgraph_pools(
        type("T", (), {"set_phase": staticmethod(lambda *a, **k: None)})(),
        frozen_split=pools["madde_split"], write=False, force=True,
    )
    pat = re.compile(r"Durumu: (MULGA|IPTAL)")

    def is_mulga(t: dict[str, Any]) -> bool:
        return bool(t["nodes"]) and bool(pat.search(t["nodes"][0].get("baslik", "")))

    used = {n["id"] for t in pools["tasks"] for n in t["nodes"]}
    rng = random.Random(777)
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for sp in ("val", "test"):
        cands = [t for t in fresh["tasks"] if t["category"] == "authority_temporal" and t["split"] == sp
                 and is_mulga(t) and not ({n["id"] for n in t["nodes"]} & used)]
        have = [t for t in pools["tasks"] if t["category"] == "authority_temporal" and t["split"] == sp]
        if any(is_mulga(t) for t in have):
            continue  # yama daha önce uygulanmış
        ordinary = [t for t in have if not is_mulga(t)]
        rng.shuffle(cands)
        rng.shuffle(ordinary)
        k = min(len(cands), len(ordinary), 5)
        for i in range(k):
            new_t = {**cands[i], "task_id": f"T_AUTH_{sp[:2].upper()}_{9000 + len(added)}"}
            added.append(new_t)
            removed.append(ordinary[i])
    drop_ids = {t["task_id"] for t in removed}
    pools["tasks"] = [t for t in pools["tasks"] if t["task_id"] not in drop_ids] + added
    s = pools["stats"]
    s["total_tasks"] = len(pools["tasks"])
    s["mulga_patch"] = {"added": len(added), "removed": len(removed)}
    s["val_test_mulga_iptal_tasks"] = sum(1 for t in pools["tasks"] if t["split"] in ("val", "test") and is_mulga(t))
    n_raw = _rewrite_jsonl_without(RAW_QA_PATH, drop_ids)
    n_done = _rewrite_jsonl_without(DONE_TASKS_PATH, drop_ids)
    dropped = json.loads(DROPPED_PATH.read_text(encoding="utf-8")) if DROPPED_PATH.exists() else []
    dropped += [{"task_id": t["task_id"], "reason": "mulga_kapsami_icin_degisim", "category": t["category"],
                 "split": t["split"]} for t in removed]
    DROPPED_PATH.write_text(json.dumps(dropped, ensure_ascii=False, indent=2), encoding="utf-8")
    POOLS_PATH.write_text(json.dumps(pools, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[D0 MÜLGA YAMASI] eklenen={len(added)} çıkarılan={len(removed)} ham={n_raw} done={n_done}", flush=True)
    return {"added": len(added), "removed": len(removed)}


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--incremental", action="store_true", help="Sağlam görevleri koru, yalnız hatalıları değiştir")
    ap.add_argument("--mulga-patch", action="store_true", help="val/test'e MULGA/IPTAL authority görevleri ekle")
    args = ap.parse_args()
    if args.mulga_patch:
        patch_mulga_coverage()
        return
    tracker = StateTracker()
    client = MultiModelEvrenClient(tracker=tracker)
    if args.incremental:
        build_incremental(tracker)
        # Graf yeniden yüklendiği için düğüm embeddingleri eskidi: yeniden üret (ucuz, yalnız embedding)
        for p in (NODE_INDEX_PATH, NODE_EMB_PATH):
            p.unlink(missing_ok=True)
    else:
        build_subgraph_pools(tracker)
    build_node_embeddings(tracker, client)
    tracker.mark_phase_done("D0", "D0 tamamlandı: görev havuzları + Neo4j düğüm embeddingleri hazır.")


if __name__ == "__main__":
    main()
