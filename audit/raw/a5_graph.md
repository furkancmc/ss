# IP1 / Adım 6: Neo4j Yükleme ve Graf Şeması Denetim Raporu

## Ozet
- **Genel sağlık:** Çevrimdışı graf paketi topolojik olarak temizdir (`10.973` tekil düğüm, `0` kırık kenar, `0` yetim düğüm, `1` bağlı bileşen) ve `UNWIND + MERGE` + `:Entity {id}` indeksi ile ölçeklenebilir bir yükleme mimarisine sahiptir; ancak canlı Neo4j (`bolt://localhost:7687`) servisi kapalı olduğundan (`ConnectionRefusedError [WinError 10061]`) canlı veritabanı sorguları **DOGRULANAMADI**.
- **Kritik veri/sayım kayıpları (P0):** Kenar yüklemesinde `MERGE (a)-[r:{etype}]->(b)` paralel atıf kısayollarını ezerek `20` kenarı ve özelliklerini (`atif_id`, `guven`) sessizce yok etmekte (`19.181` vs `19.161`); `verify_step6_neo4j.py` kenar sayısını `assert` etmeyerek bu farkı gizlemektedir. Ayrıca 6 temel hukuki kavramın (`Sözleşme`, `Hizmet`, `İdare`, `İhale`, `İstekli`, `Yapım`) `KANUN:4734` tanımları sessizce atılmakta, `TARGETS` ilişkisi ise hem atıf hedefi hem de değişikliği yapan norm için aşırı yüklenmektedir.
- **Metin hijyeni ve veri kesilmesi (P1):** `clean_texts.get(...) or raw_metin` geri dönüşü `230` düğümde ham metni geri getirip `4` düğüme `[FN:...]` sızdırmakta, `4` `Bolum` başlığı `[FN:...]` taşımakta ve `56` `Degisiklik.raw_text` kaydı 500 karakterde kesilmektedir.
- **Güvenlik, indeksleme ve idempotentlik (P1):** `docker-compose.yml` zayıf parola (`neo4j/123`), `.env.example` parola uyumsuzluğu (`mevzuat12345`) ve `0.0.0.0` üzerinde kısıtsız APOC/GDS riski taşımaktadır; full-text indeksi Türkçe analyzer kullanmamakta, sık filtrelenen alanlar için range indeksi ve GraphRAG için aktif vektör indeksi bulunmamaktadır; `--load` yeniden çalıştırmada eski/silinen kayıtları temizlememektedir.

## Bulgular

### [P0] Paralel atıf kenarlarının `MERGE` ile ezilmesi ve envanter-graf sayım uyumsuzluğu
- Konum: `src/step6_neo4j_load.py:653-667`, `src/verify_step6_neo4j.py:40,45-51`, `data/step6_graph_inventory.json:4,29,34`
- Kanit: `MERGE (a)-[r:{etype}]->(b)` ilişki anahtarı içermediğinden aynı `(src, dst)` çiftindeki paralel kısayolları tek kenarda birleştirir ve `SET r.atif_id = ..., r.guven = ...` ile öncekileri ezer. Gerçek payload sayımı:
  - `REFERS_TO`: `998` satır → `990` tekil çift (`8` kenar ezilir, `8` `atif_id` ve `3` `guven` kaybı; ör. `KANUN:3238:MADDE:13:FIKRA:2 -> KANUN:3065` için `ATIF:KANUN:3238:6` ve `7`).
  - `TRANSITIONAL_FOR`: `215` satır → `203` tekil çift (`12` kenar ezilir, `11` `atif_id` ve `2` `guven` kaybı; ör. `KANUN:4734:GECICI_MADDE:4:FIKRA:5 -> KANUN:4734:MADDE:3:FIKRA:1:BENT:G`).
  - Toplam `20` kenar kaybolur (`step6_graph_inventory.json`: `19181`, Neo4j'de oluşacak tekil kenar: `19161`). `ASSIGNS` de aynı `(src, dst)` için farklı `tur` değerleri gelirse aynı ezilmeye açıktır (mevcut veride `0` çakışma). `verify_step6_neo4j.py:45-51` `live_nodes` için `assert` yaparken `live_edges == inv["total_edges"]` kontrolünü atlamakta; `load_into_neo4j:667` gerçek yazılan yerine `len(rows)` yazdırmaktadır.
- Etki: Envanter ile canlı graf kenar sayısı tutmaz; aynı fıkra/madde arasındaki birden fazla atıf ve bunların `atif_id`/`guven` bağları kısayol kenarlarında sessizce kaybolur.
- Onerilen duzeltme:
```python
if etype in ("REFERS_TO", "EXCEPTS", "DELEGATES_TO", "DEFINES_BY", "SANCTIONS_BY", "TRANSITIONAL_FOR"):
    cypher = f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) MERGE (a)-[r:{etype} {{atif_id: row.atif_id}}]->(b) SET r.atif_turu = row.atif_turu, r.guven = row.guven"
elif etype == "ASSIGNS":
    cypher = "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[r:ASSIGNS {tur: row.tur}]->(b)"
```
  Ayrıca `verify_step6_neo4j.py` içine `assert live_edges == inv["total_edges"]` eklenmeli ve `load_into_neo4j` içinde `res.consume().counters` raporlanmalıdır.
- Duzeltme eforu: S

### [P0] Çoklu kanun tanımına sahip `Kavram` düğümlerinde sessiz tanım kaybı
- Konum: `src/step6_neo4j_load.py:566-577,585-586`
- Kanit: Satır 567 `first_def = kv["tanimlar"][0]["tanim"] if kv.get("tanimlar") else ""` yalnızca ilk tanımı almakta; satır 586 `edges["DEFINES"].append({"src": e["source_id"], "dst": e["target_id"]})` kenara tanım metni yazmamaktadır. `data/step5_entities/kavramlar.json` içinde **6 kavram** 2 farklı kanun tanımına sahiptir: `KAVRAM:SOZLESME`, `KAVRAM:HIZMET`, `KAVRAM:IDARE`, `KAVRAM:IHALE`, `KAVRAM:ISTEKLI`, `KAVRAM:YAPIM` (hepsinde ilk tanım `KANUN:2886`, ikinci tanım `KANUN:4734`). Örneğin 4734'ün `Sözleşme` ("...idare ile yüklenici arasında...") ve kapsamlı `Hizmet`/`Yapım` tanımları grafa hiç girmeden silinmektedir.
- Etki: Kamu İhale Kanunu (`4734`) tanım sorgularında graf eksik veya yanlış (`2886`) tanım döndürür.
- Onerilen duzeltme: `DEFINES` kenarına `tanim` ve `norm_id` özelliklerini yazmak (`MERGE (a)-[r:DEFINES]->(b) SET r.tanim = row.tanim, r.norm_id = row.norm_id`) ve `Kavram` düğümünde tüm tanımları `tanimlar_json` (veya liste) olarak saklamak.
- Duzeltme eforu: S

### [P0] `TARGETS` ilişki tipinin zıt semantiklerle aşırı yüklenmesi
- Konum: `src/step6_neo4j_load.py:494-495,537`, `data/step6_graph_inventory.json:28`
- Kanit: `4.104` adet `TARGETS` kenarının `2.765`'i `(Degisiklik)-[:TARGETS]->(Norm)` (satır 495: `deg_id -> deg_norm`), `1.339`'u `(Atif)-[:TARGETS]->(Madde|Norm|Fikra|Bent)` (satır 537) yönündedir. `Degisiklik` olayında `degistiren_norm_id` değişikliğin hedefi değil, değişikliği **yapan/ihdas eden** mevzuattır (hedef `ev["target_node_id"]` düğümüdür).
- Etki: `MATCH ()-[:TARGETS]->(n:Norm)` veya merkeziyet/derece analizleri atıf alan normlar ile değişiklik yapan kanun/AYM kararlarını birbirine karıştırır; çok-atlamalı (multi-hop) sorgularda semantik hata üretir.
- Onerilen duzeltme: Satır 495'te ayrı ilişki tipi kullanmak:
```python
if deg_norm:
    edges["ENACTED_BY"].append({"src": deg_id, "dst": deg_norm})
```
  `TARGETS` yalnızca `Atif -> Hedef` için bırakılmalıdır.
- Duzeltme eforu: M

### [P1] Zayıf parola politikası, `.env.example` uyumsuzluğu ve `0.0.0.0` üzerinde kısıtsız APOC/GDS
- Konum: `docker-compose.yml:6-13`, `.env.example:5-7`
- Kanit: `docker-compose.yml:10-11` `NEO4J_AUTH=neo4j/123` ve `NEO4J_dbms_security_auth__minimum__password__length=3` içerirken, `.env.example:7` `NEO4J_PASSWORD=mevzuat12345` tanımlar. Ayrıca `7474:7474` ve `7687:7687` tüm ağ arayüzlerine açıktır ve `NEO4J_dbms_security_procedures_unrestricted=apoc.*,gds.*` aktiftir.
- Etki: `.env.example` kopyalanarak yapılan temiz kurulum `AuthError` ile kırılır; aynı yerel ağdan zayıf parola (`123`) ile kısıtsız APOC prosedürlerine (`apoc.load.*`, dosya/ağ erişimi) ulaşılma riski oluşur.
- Onerilen duzeltme:
```yaml
ports:
  - "127.0.0.1:7474:7474"
  - "127.0.0.1:7687:7687"
environment:
  - NEO4J_AUTH=${NEO4J_USER:-neo4j}/${NEO4J_PASSWORD:-mevzuat12345}
```
  `minimum__password__length=3` satırı kaldırılmalı, APOC izinleri kullanılan prosedürlerle sınırlandırılmalıdır.
- Duzeltme eforu: S

### [P1] `Degisiklik.raw_text` alanının 500 karakterde sessiz kesilmesi
- Konum: `src/step6_neo4j_load.py:487`
- Kanit: `"raw_text": ev["raw_text"][:500]` satırı gerçek veride **56 `Degisiklik` düğümünü** kelime ortasından kesmektedir. Örnekler: `DEG:KANUN:657:FN:810` (`1.871` → `500` karakter, `'...Türkiye İstati'` noktasında `%73` kayıp), `DEG:KANUN:657:FN:808` (`1.593`), `DEG:KANUN:6136:FN:83` (`1.498`), `DEG:KANUN:657:TBL:975` (`1.303`).
- Etki: Uzun değişiklik dipnotları ve birden fazla maddeye etki eden yürürlük/değişiklik kayıtları Neo4j'de eksik kalır; zamansal (temporal) QA doğrulaması bozulur.
- Onerilen duzeltme: `raw_text` üzerindeki `[:500]` kesmesini kaldırmak (`"raw_text": ev["raw_text"]`); boyut koruması gerekiyorsa sınırı `>= 4000` yapıp `raw_text_truncated: bool` alanı eklemek.
- Duzeltme eforu: S

### [P1] Full-Text indeksinde Türkçe analyzer eksikliği, eksik sorgu indeksleri ve pasif vektör indeksi
- Konum: `cypher/schema.cypher:46-65`, `src/verify_step6_neo4j.py:33-35,68,91`
- Kanit:
  - `mevzuat_fulltext_idx` (`cypher/schema.cypher:58-60`) `analyzer` belirtmediğinden varsayılan `standard` Lucene analyzer'ını kullanır; Türkçe ekler (`ihale`/`ihaleler`) ve `İ/i`, `I/ı` harfleri için kök/normalizasyon yapmaz (canlı Neo4j kapalı olduğundan BM25 skor farkı `DOGRULANAMADI`). Ayrıca `Norm.ad`, `Kavram.ad/tanim`, `Kurum.ad`, `Tablo.markdown` ve `Degisiklik.raw_text` indekse dahil değildir.
  - Sık filtrelenen alanlarda indeks yoktur: `Madde.is_stub`, `Fikra.durum`, `Fikra.is_stub`, `Bent.durum`, `Degisiklik.norm_id`, `Degisiklik.islem_turu`, `Atif.source_norm_id`, `Atif.resolution_status`, `Kavram.ad`, `Kurum.ad` (`verify_step6_neo4j.py:33,35,68` doğrudan `is_stub`/`durum` filtreler).
  - `fikra_embedding_idx` (`cypher/schema.cypher:62-65`) yorum satırındadır; vektör/hibrit arama henüz aktif değildir.
- Etki: Türkçe mevzuat aramalarında BM25 geri çağırma düşer, tablo/kavram/kurum metinleri full-text ile bulunamaz, `durum`/`is_stub` sorguları etiket taraması (LabelScan) yapar.
- Onerilen duzeltme:
```cypher
CREATE FULLTEXT INDEX mevzuat_fulltext_idx IF NOT EXISTS
FOR (n:Madde|Fikra|Bent) ON EACH [n.baslik, n.metin]
OPTIONS { indexConfig: { `fulltext.analyzer`: 'turkish' } };

CREATE FULLTEXT INDEX varlik_tablo_fulltext_idx IF NOT EXISTS
FOR (n:Norm|Kavram|Kurum|Tablo) ON EACH [n.ad, n.tanim, n.markdown]
OPTIONS { indexConfig: { `fulltext.analyzer`: 'turkish' } };

CREATE INDEX fikra_stub_durum_idx IF NOT EXISTS FOR (f:Fikra) ON (f.is_stub, f.durum);
CREATE INDEX madde_stub_durum_idx IF NOT EXISTS FOR (m:Madde) ON (m.is_stub, m.durum);
CREATE INDEX degisiklik_norm_idx IF NOT EXISTS FOR (d:Degisiklik) ON (d.norm_id);
CREATE INDEX atif_source_status_idx IF NOT EXISTS FOR (a:Atif) ON (a.source_norm_id, a.resolution_status);
```
- Duzeltme eforu: M

### [P1] Yeniden yüklemede tam idempotentlik eksikliği ve doğrulamasız batch yazımı
- Konum: `src/step6_neo4j_load.py:609-669`
- Kanit: `load_into_neo4j` yalnızca `MERGE` ile yazar; önceki yüklemeden kalan fakat yeni JSON'larda kaldırılmış düğüm/kenarları temizlemez. Kenar sorgusu `MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE ...` uç düğüm eksikse hata vermeden satırı atlar; `session.run(...)` çağrıları `execute_write` / `.consume()` sayım kontrolü içermez ve `schema.cypher` sonrasında `CALL db.awaitIndexes(300)` beklemez.
- Etki: Tekrarlı `--load` çalıştırmalarında hayalet (stale) düğüm/kenar birikir; taze veritabanında hemen ardından `verify_step6_neo4j.py` çalıştırılırsa `mevzuat_fulltext_idx` henüz `POPULATING` durumunda kalıp eksik sonuç verebilir.
- Onerilen duzeltme: `--reset` (veya `load_run_id` damgalama + eski kayıtları budama) mekanizması eklemek; `schema.cypher` sonrası `session.run("CALL db.awaitIndexes(300)").consume()` çağırmak; kenar yüklemesinde `created` sayacını batch satır sayısıyla doğrulamak.
- Duzeltme eforu: M

### [P1] `clean_texts` falsy geri dönüşü ve temizlenmeyen `Bolum` başlıkları nedeniyle `[FN:...]` sızıntısı
- Konum: `src/step6_neo4j_load.py:383,398,407,427,446`
- Kanit:
  - `clean_texts.get(id, "") or raw_metin` (satır 407, 427, 446) Adım 3'te bilinçli olarak `""` üretilen **230 düğümde** (142 mülga + 5 iptal `Madde`, 48 mülga + 9 iptal + 4 yürürlükte `Fikra`, 18 mülga + 2 iptal + 2 yürürlükte `Bent`) ham metne geri dönmekte ve **4 düğümde** ham `[FN:...]` etiketini grafa geri sızdırmaktadır (`KANUN:4734:MADDE:62:FIKRA:1:BENT:E`, `KANUN:657:MADDE:146:FIKRA:3`, `KANUN:657:MADDE:152:FIKRA:32:BENT:C`, `KANUN:657:MADDE:152:FIKRA:61:BENT:C`).
  - `clean_heading()` yalnızca `Madde.baslik` (satır 415) için çağrılıp `Kisim.baslik` (383) ve `Bolum.baslik` (398) için atlandığından **4 `Bolum` başlığında** `[FN:...]` kalmaktadır (`KANUN:2920:KISIM:2:BOLUM:3` → `'Ticari Hava İşletmeleri[FN:7]'`, `KANUN:4734:KISIM:3:BOLUM:2` → `'İhalelere Yönelik Başvurular ve İnceleme[FN:57]'`, `KANUN:4749:BOLUM:4`, `KANUN:4749:BOLUM:5`).
- Etki: Ham dipnot belirteçleri hem graf metinlerini hem full-text indeksini kirletir; mülga/değişik açıklama metinleri temizlenmemiş haliyle düğümlerde kalır.
- Onerilen duzeltme: `clean_heading()` çağrısını `Kisim` ve `Bolum` başlıklarına da uygulamak; metin geri dönüşünde `[FN:\d+]` etiketlerini her durumda soyup `m["id"] in clean_texts` kontrolünü açıkça yapmak (yürürlükteki boş `clean_texts` için yalnızca ham metinden `[FN:\d+]` temizleyerek fallback).
- Duzeltme eforu: S

### [P2] `ensure_stub_target_node` sabit ID parçalama kırılganlığı ve şema asimetrisi
- Konum: `src/step6_neo4j_load.py:225-315`
- Kanit: `parts = target_id.split(":")` norm ID'sinin daima 2 parça olduğunu varsayar (oysa `43` `AYM` stub norm ID'si 3 parçalıdır: `AYM:2013/71:2013/77`). Ayrıca `parts[4] == "FIKRA"` ve `parts[6] == "BENT"` kontrolü nedeniyle fıkrasız doğrudan madde altı bent (`...:MADDE:4:BENT:A`) geldiğinde bent düğümü hiç oluşturulmaz (mevcut veride `0` örnek). Ek olarak `6` stub `Bent` düğümünün tamamı sabit `sira: 1` (satır 306) almakta, `187` stub `Madde` düğümünde ise gerçek maddelerdeki `bitis_sayfa` özelliği eksik kalmaktadır.
- Etki: Yeni/dış veri eklendiğinde kırık kenar riski doğar; stub bentlerin sıralaması ve stub/gerçek `Madde` şeması tutarsızdır.
- Onerilen duzeltme: `target_id` ayrıştırmasını `target_norm_id` önekini çıkarıp `(tag, val)` çiftleri üzerinde yürüyecek biçimde yazmak; stub `Madde` sözlüğüne `"bitis_sayfa": None` eklemek; stub `Bent` için `sira` değerini bent harfinden türetmek.
- Duzeltme eforu: S

### [P2] `clean_stub_norm_ad` regex'inin Türkçe çekim eklerini kaçırması
- Konum: `src/step6_neo4j_load.py:186-188`
- Kanit: `r"\bKanun(?:unun|una|unda|undan|un|ları|larında|larına|lar)\b$"` deseni `Kanuna`, `Kanunda`, `Kanundan`, `Kanunlara`, `Kanunlarda`, `Kanunlardan` eklerini eşleştirmez. Gerçek veride **18 dış stub norm** çekimli adla grafa girmektedir (ör. `KANUN:6940` → `'6940 Sayılı Kanuna'`, `KANUN:2443` → `'2443 sayılı Kanunda'`, `KANUN:1005` → `'... Hakkında Kanuna'`, `KANUN:3268` → `'... Bazı Kanunlarda'`).
- Etki: Dış norm adları kanonik (yalın) değildir; kullanıcıya dönen yanıtlar ve ad eşleştirmeleri bozulur.
- Onerilen duzeltme:
```python
raw = re.sub(
    r"\bKanun(?:unun|una|unda|undan|un|u|a|da|dan|ları|lara|larda|lardan|lar)\b$",
    "Kanunu",
    raw,
    flags=re.IGNORECASE,
)
```
- Duzeltme eforu: S

### [P2] Şema-kod uyumsuzlukları, çifte benzersizlik kısıtı ve özellik adlandırma tutarsızlığı
- Konum: `cypher/schema.cypher:6-43,62-65`, `src/step6_neo4j_load.py:366,508,629-633,646`
- Kanit:
  - `schema.cypher:42-43` IP1'de hiç oluşturulmayan `Topluluk` için kısıt tanımlar; buna karşılık `step6_neo4j_load.py:646` tarafından eklenen `:AYMKarari` etiketi `schema.cypher`'da yoktur.
  - Tüm düğümlerde hem `entity_id_unique` hem `<Label>_id_unique` kısıtı bulunduğu için her düğüm yazımında aynı `id` alanı için 2 indeks güncellenir (11k düğümde düşük maliyetli, büyümede gereksiz yazma yükü).
  - Özellik adları tutarsızdır: hiyerarşi/değişiklik düğümleri `norm_id` ve `kaynak_sayfa` kullanırken `Atif` `source_norm_id` (satır 508), `Tablo` ise `page` (satır 366) kullanır.
  - `schema_sql.split(";")` (satır 629) yorum satırlarını ayırmadan böldüğü için yorum içinde geçen `;` karakterine karşı kırılgandır (satır 65'te yorumlu `;` mevcuttur).
- Etki: Genelleyici Cypher sorguları düğüm tipine göre farklı alan adları (`norm_id` vs `source_norm_id`, `kaynak_sayfa` vs `page`) kullanmak zorunda kalır; şema dosyasına yorum içi `;` eklendiğinde yükleyici kırılabilir.
- Onerilen duzeltme: Yorum satırlarını `split(";")` öncesinde filtrelemek; `:AYMKarari` etiketini `schema.cypher`'da belgelemek; `Atif` ve `Tablo` için standart `norm_id`/`kaynak_sayfa` alanlarını eklemek.
- Duzeltme eforu: S

### [P2] `--dry-run` modunun diske yazması, ölü RAM önbellekleri ve Adım 5 eksikliğinde sessiz atlama
- Konum: `src/step6_neo4j_load.py:341-354,552,674-708`, `src/verify_step6_neo4j.py:22`
- Kanit:
  - `--dry-run` bayrağı kodda hiç okunmaz (`args.dry_run` kullanılmıyor); çalıştırıldığında `data/step6_graph_inventory.json` üzerine yazar, üstelik `broken_edges` tespit edilip `sys.exit(1)` çağrılmadan önce bozuk envanteri diske kaydeder (satır 692–702).
  - `step0_cache` ve `step2_cache` (satır 341–342, 354) doldurulup Pass 2'de (`464-468`) hiç okunmaz; 16 mevzuatın ham PDF/hiyerarşi JSON'ları gereksiz yere RAM'de tutulur.
  - Satır 552 `if (STEP5_DIR / "kurumlar.json").exists():` false ise Adım 5 uyarı vermeden sessizce atlanır; `kurumlar.json` olup `kavramlar.json`/`relations.json` yoksa yakalanmayan `FileNotFoundError` atar.
  - `verify_step6_neo4j.py:22` `os.environ["NEO4J_PASSWORD"]` eksikse temiz mesaj yerine ham `KeyError` fırlatır.
- Etki: Salt-okunur sanılan `--dry-run` çalışma dizinini değiştirir; eksik Adım 5 verisiyle kısmi graf sessizce yüklenebilir.
- Onerilen duzeltme: `broken_edges` kontrolünü `OUT_SUMMARY.write_text` öncesine almak ve `--dry-run` ile dosya yazımını atlamak; `step0_cache`/`step2_cache`'i kaldırmak; Adım 5 dosyalarının tamamını kontrol edip eksikse açık uyarı/hata vermek; `verify_step6_neo4j.py:22`'de `os.environ.get` + açıklayıcı çıkış kullanmak.
- Duzeltme eforu: S

### [P3] Çakışan `name` görüntü etiketleri, zayıf `dirty_baslik` kontrolü ve kullanılmayan `import sys`
- Konum: `src/step6_neo4j_load.py:96-107,395`, `src/verify_step6_neo4j.py:7,34`
- Kanit: `short_madde_name()` `ISLENEMEYEN` maddelerde değiştiren kanun no'sunu ve `GECICI` ayrımını düşürdüğünden `43` madde çakışan `name` alır (ör. `657 İşl.Md.2` 7 kez, `3238 İşl.Md.1` hem `3704` hem `3824` için aynı; oysa `Fikra` `short_node_name_from_id` ile `3238 İşl.3704 Geç.Md.1 F.1` üretir). Benzer biçimde `37` `Bolum` düğümü üst `Kisim` no'su olmadan aynı `name`'i paylaşır (ör. `4734 Bölüm 1` 3 kez). Ayrıca `verify_step6_neo4j.py:7` `import sys` kullanılmamakta ve satır 34'teki `dirty_baslik` yalnızca `Madde` üzerinde `[0-9]{2,9}$` bakmakta, `[FN:` kalıntılarını ve `Bolum`/`Kisim` başlıklarını denetlememektedir.
- Etki: Neo4j Browser görselleştirmesinde farklı düğümler ayırt edilemez; doğrulama betiği `[FN:` kirlenmesini yakalayamaz.
- Onerilen duzeltme: `ISLENEMEYEN` maddelerde `short_node_name_from_id` kullanmak, `Bolum.name` içine varsa üst `Kisim` no'sunu eklemek, `verify_step6_neo4j.py:7`'den `import sys`'i kaldırmak ve tüm başlık/metinlerde `CONTAINS '[FN:'` kontrolü eklemek.
- Duzeltme eforu: S

## Dogrulanan Saglam Noktalar
- **Çevrimdışı envanter ve yukarı akış tutarlılığı:** `build_graph_payload()` yeniden çalıştırıldığında `data/step6_graph_inventory.json` ile birebir örtüşmektedir (`10.973` düğüm, `19.181` kenar, `0` kırık kenar). Tüm Adım 0–5 kaynakları eksiksiz taşınmıştır: `16` gerçek `Norm`, `91` `Tablo`, `41` `Kisim`, `66` `Bolum`, `1.198` gerçek `Madde`, `2.923` gerçek `Fikra`, `1.349` gerçek `Bent`, `2.880` `Degisiklik`, `1.389` `Atif`, `34` `Kurum`, `120` `Kavram`.
- **Düğüm benzersizliği ve stub izolasyonu:** `10.973` düğümün tamamı tekil ID'ye sahiptir (`0` etiket-içi, `0` etiketler-arası ID çakışması). 16 gerçek normun altında yanlışlıkla oluşturulmuş stub `Madde`/`Fikra`/`Bent` sayısı `0`'dır; yanlış formatlı (`:FIKRA:`/`:BENT:` içeren) stub `Madde` sayısı `0`'dır; düşürülen `edge_type` sayısı `0`'dır.
- **Graf topolojisi:** `0` yetim düğüm (`deg=0`), `0` öz-döngü (self-loop), tüm graf tek bağlı bileşenden (`10.973` düğüm) oluşur. Yürürlükte olup hem metni boş hem de `:Bent` alt düğümü olmayan `Fikra` sayısı `0`'dır (boş metinli `13` yürürlükte fıkranın tamamı `:Bent` içerir). `Tablo.markdown[:12000]` limiti mevcut `91` tablonun hiçbirini kesmemiştir (`0` kesilme).
- **Toplu yükleme tasarımı:** `UNWIND` (`batch_size=500`) + ortak `:Entity {id}` kısıtı sayesinde düğüm ve kenar yüklemesi `O(1)` indeks aramasıyla `O(n^2)` darboğazı olmadan kurgulanmıştır; iki geçişli (Pass 1 hiyerarşi → Pass 2 değişiklik/atıf) yapı gerçek çapraz atıfların stub olarak açılmasını başarıyla engellemektedir.
- **Canlı Neo4j durumu:** `bolt://localhost:7687` bağlantı reddi (`ConnectionRefusedError [WinError 10061]`) nedeniyle canlı Neo4j üzerinde düğüm/kenar sayısı, kısıt/indeks durumu ve BM25 sorguları **DOGRULANAMADI**.

## Capraz-Notlar
- **IP1 / Adım 2 (`data/step2_hierarchy/*.json`):** `4` `Bolum` başlığı (`KANUN:2920`, `KANUN:4734`, `KANUN:4749`) ham `[FN:...]` dipnot etiketi içermektedir; temizlik Adım 2 veya Adım 3 katmanında da yapılmalıdır.
- **IP1 / Adım 3 (`data/step3_amendments/*.json`):** `clean_texts` içinde `4` yürürlükte `Fikra` ve `2` yürürlükte `Bent` (ör. `KANUN:4734:MADDE:62:FIKRA:1:BENT:E`) boş string (`""`) olarak üretilmiştir; ayrıca `115` `Degisiklik` olayında `degistiren_norm_id` boştur (`Dipnot` olarak kalmaktadır).
- **IP1 / Adım 4B (`data/step4b_citations/*.json`, `data/step4b_stub_norms.json`):** `50` `GENERAL_NON_SPECIFIC` `Atif` düğümünün giden `TARGETS` kenarı yoktur; `18` dış stub normun `ad_observed` değeri çekim ekli gelmektedir; `640` stub normun `433`'ü `step4b_stub_norms.json` dışında (çoğunlukla Adım 3 değişiklik yapan normlardan) on-the-fly üretilmektedir.
- **IP1 / Adım 5 & IP2 QA (`data/step5_entities/kavramlar.json`, `ip2_dataset/data/_ip2_summary.json`):** `6` temel ihale kavramının `KANUN:4734` tanımlarının Adım 6'da düşmesi ve `TARGETS` ilişkisinin aşırı yüklenmesi, Neo4j grafı üzerinden çalışan IP2 `definition` (`500` QA) ve `multi_hop` (`1.249` QA) / GraphRAG boru hatlarını doğrudan etkileyebilir.
- **Adım 7 GraphRAG:** `cypher/schema.cypher` içindeki `Topluluk` kısıtı ve yorum satırındaki `fikra_embedding_idx` vektör indeksi henüz aktif değildir; GraphRAG katmanı devreye alınırken etkinleştirilmelidir.
