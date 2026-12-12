# IP1 / Adım 4B–5 P0 Doğrulama ve Düzeltme Raporu

Not: Bu alan için ajan turları başarısız oldu (Gemini kotası dolmuş, Sonnet komut izni nedeniyle çıktı üretememişti). Adım 4B düzeltmesi kesilen Gemini ajanının bıraktığı düzenlemedir; satır satır okunup birim testlerle doğrulandı. Adım 5 düzeltmeleri doğrudan yapıldı ve gerçek veriyle, veri yazılmadan ölçüldü.

## Özet
- 4 P0 bulgunun 4'ü **DOĞRULANDI**.
- Düzeltmeler `src/step4b_llm_citations.py` (2 P0) ve `src/step5_entities.py` (2 P0) içinde.
- LLM çağrısı yapılmadı; `data/step4b_*` ve `data/step5_entities` yeniden üretilmedi.

## Adım 4B (`step4b_llm_citations.py`)
| P0 | Düzeltme | Doğrulama |
|---|---|---|
| `EXTERNAL_STUB` çözümleri `GENERAL_NON_SPECIFIC` olarak eziliyor | `target_id` boşsa `target_norm_id` kullanılır; `GENERAL_NON_SPECIFIC` yalnızca model açıkça söylediğinde; prompt iki alanı da doldurmayı ister | Birim test: `EXTERNAL_STUB` + `target_id=None` → `RESOLVED_STUB_LLM` |
| `validate_llm_target` halüsinasyonu reddedemiyor (norm düzeyine inme) | `MADDE:EK:34` → `EK_MADDE:34` normalizasyonu; `target_id` ile `target_norm_id` uyumu zorunlu; var olmayan hedef norm düzeyine indirilmek yerine reddedilir; prompta `EK_MADDE`, `GECICI_MADDE`, `EK_GECICI_MADDE`, `BENT` biçimleri eklendi | Raporun 3 örneği geçti (`657:426` normalize edilip `RESOLVED_LLM`, `657:466` var olmayan `EK_MADDE` reddedildi, `657:219` `FIKRA:B` → üst madde), 9/9 birim test |

## Adım 5 (`step5_entities.py`)
| P0 | Düzeltme | Ölçüm (eski → yeni, geçici klasöre yazılarak) |
|---|---|---|
| `ASSIGNS` özne analizi yok | Kanun adları maskelenir; her deontik yüklem için yüklemden önceki en yakın kurum anılması özne sayılır, diğer kurumlar yetki/yasak almaz; `iznine tabidir` `YUKUMLULUK` değil `YETKI` | `ASSIGNS` 234 → 159; `YASAK` 16 → 2 (kalan 2'si doğru: "Bakanlığınca uçuştan men edilir"); `YUKUMLULUK` 29 → 16 |
| `KURUM:CUMHURBASKANI` "Cumhurbaşkanlığı Kararnamesi" yanlış pozitifi | Desene `Kararname` ve `Strateji ve Bütçe` negatif ileri-bakış | `MENTIONS` 287 → 239 (−48, rapor %16,4 ≈ 47 beklemişti); `Cumhurbaşkanlığınca`, `Cumhurbaşkanı` hâlâ eşleşiyor |

`kavramlar.json` çıktısı bayt bayt aynı kaldı (kavram çıkarımına dokunulmadı).

## Bilinen sınırlar
- Özne analizi "yüklemden önceki en yakın kurum" sezgisine dayanır; yüklemden sonra gelen özneler (ör. `... yapılır; Bakanlık yetkilidir` dışındaki ters sıralı cümleler) atanmaz. Kapsam kaybı yanlış pozitiften daha az zararlı kabul edildi.
- 4B düzeltmesi LLM ile uçtan uca denenmedi; yalnızca doğrulayıcı fonksiyon test edildi.

## Değişen dosyalar
- `src/step4b_llm_citations.py`
- `src/step5_entities.py`

## Sonraki adımlar
- Adım 4A yeniden üretildikten sonra Adım 4B (LLM) ve Adım 5 yeniden çalıştırılmalı (EVREN çağrısı, onay gerekir).
- Açık P1'ler: kavram `MENTIONS` anlam kayması, kurum sözlüğü boşlukları, 4B maliyet/süre (33 çağrı 57 dk), önbellek atomikliği, `verify_step4b` kör noktaları.
