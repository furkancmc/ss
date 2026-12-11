# a5_graph P0 Dogrulama ve Duzeltme Raporu

## Ozet
- İncelenen P0 bulgu sayısı: **3** (`3` **DOGRULANDI**, `0` KISMEN, `0` YANLIS-ALARM).
- Uygulanan düzeltme: **3/3** P0 bulgusu için izinli dosyalar içinde minimal ve güvenli düzeltmeler uygulandı; sözdizimi ve girintiler düzeltme sonrası dosyalar tekrar okunarak kontrol edildi.
- Bu modda terminal/komut çalıştırılmadığı için `step6_neo4j_load.py --dry-run/--load` ve `verify_step6_neo4j.py` çalıştırılmadı; mevcut `data/` ve canlı Neo4j çıktıları güncellenmedi.

## P0 Sonuclari

### P0-1: Paralel atıf kenarlarının `MERGE` ile ezilmesi ve envanter-graf sayım uyumsuzluğu
- Dogrulama: DOGRULANDI — [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L670-L698) içindeki `load_into_neo4j` fonksiyonunda kenarlar `MERGE (a)-[r:{etype}]->(b)` ile ilişki anahtarı olmadan yazılıyordu. Bu nedenle aynı `(src, dst)` çiftine sahip paralel atıf kısayol kenarları tek ilişkide birleşip `r.atif_id`, `r.atif_turu`, `r.guven` özelliklerini üzerine yazıyordu. Gerçek veri kanıtları:
  - [data/step4b_citations/kanun_3238.json](../../data/step4b_citations/kanun_3238.json#L127-L165): `ATIF:KANUN:3238:6` ve `ATIF:KANUN:3238:7` aynı `("KANUN:3238:MADDE:13:FIKRA:2", "KANUN:3065")` uçları ve `REFERS_TO` tipiyle paralel kenar üretmektedir.
  - [data/step4b_citations/kanun_4734.json](../../data/step4b_citations/kanun_4734.json#L2534-L2572): `ATIF:KANUN:4734:124` ve `ATIF:KANUN:4734:125` aynı `("KANUN:4734:GECICI_MADDE:4:FIKRA:5", "KANUN:4734:MADDE:3:FIKRA:1:BENT:G")` uçları ve `TRANSITIONAL_FOR` tipiyle paralel kenar üretmektedir (aynı dosyada `ATIF:KANUN:4734:11`/`12` ve `153`/`154` de paralel `REFERS_TO` çiftleridir).
  - [src/verify_step6_neo4j.py](../../src/verify_step6_neo4j.py#L45-L52): `live_nodes == inv["total_nodes"]` (`10973`) doğrulanırken `live_edges` (`19181`) için `assert` bulunmuyordu; `load_into_neo4j` ise `res.consume().counters` yerine `len(rows)` raporluyordu. (Not: Tüm 16 dosya üzerinde global sayım komutu çalıştırılmadığından rapordaki toplam `20` ezilen kenar sayısının mekanizması örneklerle doğrulandı.)
- Duzeltme: YAPILDI ([src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L670-L698) `load_into_neo4j`: `REFERS_TO`, `EXCEPTS`, `DELEGATES_TO`, `DEFINES_BY`, `SANCTIONS_BY`, `TRANSITIONAL_FOR` için `MERGE (a)-[r:{etype} {{atif_id: row.atif_id}}]->(b)`, `ASSIGNS` için `MERGE (a)-[r:ASSIGNS {tur: row.tur}]->(b)` eklendi ve `res.consume().counters.relationships_created` raporlandı; [src/verify_step6_neo4j.py](../../src/verify_step6_neo4j.py#L46) `main`: `assert live_edges == inv["total_edges"]` eklendi)
- Veri etkisi: Mevcut `data/step6_graph_inventory.json` toplam kenar sayısı değişmez (`19181`), ancak **canlı Neo4j veritabanı** Adım 6'dan itibaren (`python -m src.step6_neo4j_load --load`) yeniden yüklenmelidir (LLM çağrısı gerekmez).

### P0-2: Çoklu kanun tanımına sahip `Kavram` düğümlerinde sessiz tanım kaybı
- Dogrulama: DOGRULANDI — [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L567-L603) içinde önceki kod `first_def = kv["tanimlar"][0]["tanim"]` ile yalnızca ilk tanımı `Kavram.tanim` alanına yazıyor, `DEFINES` kenarına ise hiçbir tanım metni veya `norm_id` eklemiyordu. Veri kanıtları:
  - [data/step6_graph_inventory.json](../../data/step6_graph_inventory.json#L16-L36): `120` `Kavram` düğümüne karşılık `126` `DEFINES` kenarı bulunmaktadır.
  - [data/step5_entities/kavramlar.json](../../data/step5_entities/kavramlar.json): Tam **6 kavram** (`KAVRAM:SOZLESME` satır 3-22, `KAVRAM:HIZMET` satır 1644-1663, `KAVRAM:IDARE` satır 1665-1684, `KAVRAM:IHALE` satır 1686-1705, `KAVRAM:ISTEKLI` satır 1707-1726, `KAVRAM:YAPIM` satır 1818-1837) iki farklı kanun tanımına sahiptir; hepsinde ilk tanım `KANUN:2886`, ikinci tanım `KANUN:4734` olduğu için 4734 tanımları grafa aktarılmıyordu.
- Duzeltme: YAPILDI ([src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L567-L603) `build_graph_payload` ve [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L689-L690) `load_into_neo4j`: geriye dönük uyumluluk için `Kavram.tanim` korunarak tüm tanımları içeren `tanimlar_json` JSON dizgesi özelliği eklendi; `DEFINES` kenarlarına `(source_id, target_id)` eşleşmesiyle `norm_id` ve `tanim` özellikleri `SET r.tanim = row.tanim, r.norm_id = row.norm_id` ile eklendi)
- Veri etkisi: Adım 0–5 JSON çıktılarının yeniden üretilmesi gerekmez (`kavramlar.json` ve `relations.json` zaten tam veriyi içerir). Yalnızca **Adım 6** (`--load`) ile canlı Neo4j güncellenmelidir (LLM çağrısı gerekmez).

### P0-3: `TARGETS` ilişki tipinin zıt semantiklerle aşırı yüklenmesi
- Dogrulama: DOGRULANDI — [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L495-L538) içinde hem Adım 3 değişiklik olaylarından `(Degisiklik)-[:TARGETS]->(degistiren_norm_id)` hem Adım 4 atıflarından `(Atif)-[:TARGETS]->(target_id)` kenarları aynı `edges["TARGETS"]` listesine ekleniyordu. Veri kanıtları:
  - [data/step3_amendments/_summary.json](../../data/step3_amendments/_summary.json): 16 mevzuat genelinde `resolved_instrument_events` toplamı `2.765`'tir (`0+10+8+70+84+35+75+4+393+50+242+477+7+7+109+1194`; örn. [data/step3_amendments/kanun_244.json](../../data/step3_amendments/kanun_244.json#L21-L33) içindeki `DEG:KANUN:244:INLINE:1` olayında `degistiren_norm_id: "KHK:703"` değişikliği yapan mevzuattır).
  - [data/step4b_citations/_summary.json](../../data/step4b_citations/_summary.json): 16 mevzuat genelinde `1.389` atıftan `50` `GENERAL_NON_SPECIFIC` çıkarıldığında `1.339` atıf hedef kenarı oluşur.
  - `2.765 + 1.339 = 4.104`, [data/step6_graph_inventory.json](../../data/step6_graph_inventory.json#L28) içindeki `"TARGETS": 4104` sayımıyla birebir örtüşmektedir.
- Duzeltme: YAPILDI ([src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L74-L76) ve [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py#L495-L496) `build_graph_payload`: `edges` sözlüğüne `"ENACTED_BY": []` eklendi; `Degisiklik -> deg_norm` bağlantısı `edges["ENACTED_BY"]` altına taşındı, `TARGETS` yalnızca `Atif -> target_id` için bırakıldı)
- Veri etkisi: **Adım 6** (`data/step6_graph_inventory.json` ve canlı Neo4j) yeniden üretilmeli ve yüklenmelidir (`TARGETS: 4104` → `TARGETS: 1339`, `ENACTED_BY: 2765`). Canlı Neo4j'de önceki yüklemeden kalan eski `(Degisiklik)-[:TARGETS]->(Norm)` ve eski anahtarsız kısayol/değişiklik kenarlarını temizlemek için veritabanı sıfırlanarak (veya ilgili eski kenarlar silinerek) yeniden `--load` yapılmalıdır (LLM çağrısı gerekmez).

## Degisen Dosyalar
- [src/step6_neo4j_load.py](../../src/step6_neo4j_load.py)
- [src/verify_step6_neo4j.py](../../src/verify_step6_neo4j.py)

## Capraz / Sonraki Adimlar
- **CAPRAZ (IP2 QA / GraphRAG / Downstream Cypher sorguları):** `(Degisiklik)-[:TARGETS]->(Norm)` ilişkisi `(Degisiklik)-[:ENACTED_BY]->(Norm)` olarak ayrıştırıldığı ve `Kavram` çoklu tanımları `tanimlar_json` + `(:Fikra|Bent)-[:DEFINES {tanim, norm_id}]->(:Kavram)` üzerine taşındığı için, Neo4j grafı üzerinden çalışan IP2 (`ip2_dataset/src/d0..d5`, özellikle `definition` ve `multi_hop` / `authority_temporal` sorguları) ve varsa Adım 7 GraphRAG Cypher sorguları bu yeni şema ile hizalanmalıdır.
- **Kapsam dışı bırakılan P1/P2/P3 bulguları:** Bu görev kapsamında yalnızca P0 bulguları düzeltildi; [audit/raw/a5_graph.md](../../audit/raw/a5_graph.md) içindeki P1/P2/P3 bulguları (`docker-compose.yml` / `.env.example` parola uyumsuzluğu, `cypher/schema.cypher` Türkçe analyzer ve eksik indeksler, `clean_texts` falsy geri dönüşü, `Degisiklik.raw_text[:500]` kesilmesi, `--dry-run` diske yazma vb.) henüz uygulanmamıştır.
- **Doğrulama çalıştırması:** Komut çalıştırma kısıtı kalktıktan sonra sırasıyla:
  1. `python -m src.step6_neo4j_load --dry-run` ile [data/step6_graph_inventory.json](../../data/step6_graph_inventory.json) envanterinin güncellenmesi,
  2. Mevcut Neo4j verisi varsa eski `TARGETS` ve anahtarsız kenarların temizlenip `python -m src.step6_neo4j_load --load` çalıştırılması,
  3. `python -m src.verify_step6_neo4j` ile `live_edges == inv["total_edges"]` dahil canlı graf bütünlüğünün doğrulanması önerilir.
