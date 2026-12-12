# IP2 / D0–D1 P0 Doğrulama ve Düzeltme Raporu

Not: Bu alan için ajan turları kesildi (Gemini kotası). Kesilen ajanın `d0_pools_and_embed.py` içine bıraktığı konu listesi düzenlemesi satır satır okunup korundu; bölünme mantığı elle yazıldı. Neo4j o sırada kapalıydı, bu yüzden havuz büyüklükleri canlı grafla ölçülemedi; mevcut `d0_pools.json` üzerinde sınama yapıldı.

## Özet
- 3 P0 bulgunun 3'ü **DOĞRULANDI** (üçü de `d0_pools_and_embed.py` içinde).
- Düzeltme kod düzeyinde; `d0_pools.json`, D1 ve sonrası yeniden üretilmedi (EVREN çağrısı gerektirir, onay bekliyor).

## Bulgular
| P0 | Mevcut veride doğrulama | Düzeltme |
|---|---|---|
| Train/Val/Test sızıntısı | Mevcut görevlerde `train` ile `test` **53**, `train` ile `val` **50** ortak madde. Çok düğümlü görevlerde yalnızca ilk düğüm (`a_id` / `ym_id`) bölünmeye bakıyordu; `definition` kavram bazlı ayrı bölünüyordu; `out_of_corpus` 40 konuyu modülo ile `train`/`val`/`test`'e yeniden dağıtıyordu (113 görevde 40 benzersiz konu, 40'ı da birden fazla kullanılmış) | `split_of` artık bilinmeyen kimliği `train`'e atmıyor, maddeye bağlı deterministik hash kullanıyor. `group_split`: çok düğümlü görevde çekirdek düğümler farklı bölünmelerdeyse görev elenir; dış (`external_hydrated`) hedefler yalnızca atıf hedefi olduğu için muaf. `definition` tanımı içeren maddenin bölünmesini izler. Kapsam-dışı konular tekrarsız, her biri tek bir bölünmede kullanılır |
| 2886 + 12 `external_hydrated` kanunun `out_of_corpus` sayılması | Konu listesinde `2886`, `2004`, `213`, `4721`, `4857`, `5237`, `5326`, `5393`, `5411`, `5520`, `6098`, `6102`, `6183` vardı; hepsi grafta metinli normdu | Bu 13 konu listeden çıkarıldı, yerine 100'den fazla gerçek kapsam-dışı konu (NATO STANAG, MIL-STD, ITAR, FIDIC, ISO…) eklendi: 125 benzersiz konu, 113 gerekiyor. Çalışma anında `corpus_norm_ids` (stub olmayan `Norm` düğümleri) ile çakışma kontrolü yapılır, çakışırsa `ValueError`. Listedeki kalan 21 kanun numarası kontrol edildi: 6'sı (`3065`, `4691`, `492`, `5809`, `6698`) yalnızca atıf stub'ı, korpus dışı |
| `authority_temporal`: MULGA/IPTAL tamamı `train`'de | 37 mülga/iptal görevinin **37'si `train`**, hiçbiri `madde_split`'te yok (`val`/`test` = 0) | `MULGA`/`IPTAL` maddeleri (katman × durum tabakalı, ≥3 maddelik tabakada en az 1 `val` + 1 `test`) `madde_split`'e eklendi |

## Etki ve riskler
- Yeni kuralla mevcut örnekteki çok düğümlü görevlerin yaklaşık **%20-26'sı** elenirdi (definition 46/149, multi_hop 76/375, law_regulation 78/300). Ham adaylar 1200 / 400 / 900 olduğundan havuz doldurulabilir; yetmezse `[D0 UYARI]` satırı basılır ve örnekler tekrar kullanılır.
- Çekirdek madde sayısı sabit olduğu için `val`/`test` çok düğümlü havuzu küçük kalabilir. Gerekirse hop sorgusundaki `LIMIT` artırılmalı.
- D0'ın bölünmesi değiştiği için `d0_pools.json`, `d1_raw_qa.jsonl` ve D2→D5 çıktılarının tamamı eskiyor. Mevcut 5.000 soruluk set bu düzeltme sonrası yeniden üretilmelidir.

## Yeniden üretim sırası (onay gerekir)
`d0_pools.json` sil → `python -m ip2_dataset.src.run_ip2` (D0 → D1 → D2 → D3 → D4) → D5 L1 → L2 → L3/4. Neo4j çalışıyor ve adım 0–6 yeniden üretilmiş olmalı.

## Değişen dosya
- `ip2_dataset/src/d0_pools_and_embed.py`

## Açık P1'ler
- `d1_generate_qa.py` (`evren_async.py`, `run_ip2.py`, `dashboard_server.py`): bu turda yalnızca P0 ele alındı.
