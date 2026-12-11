# a2_hierarchy P0 Doğrulama ve Düzeltme Raporu

## Özet
- Komut çalıştırmak yasak olduğu için hiçbir şeyi çalıştırıp karşılaştıramadım. Doğrulamayı yalnızca kod okuyarak yaptım, rapordaki veri sayılarını yeniden hesaplamadım. Düzeltmelerin hiçbirini çalıştırarak test etmedim.
- 5 P0 var: 4'ü DOĞRULANDI, 1'i KISMEN. Yanlış alarm yok.
- P0-2 ve P0-3'ün düzeltmesi önceki yarım çalışmadan kodda zaten vardı. Bunları tekrar uygulamadım.
- Bu oturumda P0-1 ve P0-5 için yeni düzeltme yaptım. P0-4'ün önceki düzeltmesi kodda mevcut, ona dokunmadım.

## P0 Sonuçları

### P0-1: `ISLENEMEYEN_SUBHEADER_RE` madde satırlarını alt başlık sanıyor, 18 madde siliniyor
- **Doğrulama:** DOĞRULANDI.
  - Kontrol `match_madde`'den önce çalışıyordu ve uzunluk sınırı yoktu.
  - Önceki yarım çalışma regex'in başındaki öneki zorunlu yapmıştı, ama `match_madde` ve uzunluk koruması eksik kalmıştı.
  - Yedek dalda `text[2:]` içinden ilk sayı alınıyordu. Bu, kanun numarası yerine tarihin gününü yakalayabilirdi.
- **Düzeltme:** YAPILDI, `src/step2_hierarchy.py:parse_norm_hierarchy`.
  - Alt başlık kontrolü artık `if in_islenemeyen and not match_madde(text) and len(text) < 260:` koşuluna bağlı.
  - Yedek dalda önce `(\d{1,4})\s+sayılı` aranıyor. Bulunamazsa eski `text[2:]` araması devreye giriyor.
- **Veri etkisi:** `data/step2_hierarchy/*.json` yeniden üretilmeli. Etkilenen normlar: 3238, 4734, 4735, 6136 ve 657.

### P0-2: `4749:MADDE:14/A` ve `657:GECICI_MADDE:32` kayboluyor
- **Doğrulama:** DOĞRULANDI. Kodda ayırıcı `[FN:n]` ve `Madde 14 /A(Ek:...)` biçimini desteklemiyordu.
- **Düzeltme:** Kodda zaten vardı, bu oturumda tekrar uygulamadım. `_MADDE_SEP_PAT` opsiyonel `[FN:\d+]` kabul ediyor, ayırıcı olarak tire/iki nokta veya doğrudan `(Ek|Değişik|Mülga...` geliyor. Bu kalıp `MADDE_PATTERNS` ve `LINE_STARTS_STRUCTURE_RE`'de kullanılıyor.
- **Veri etkisi:** Normlar 4749 ve 657 yeniden üretilmeli.
- **Açık nokta:** `Madde 14 /A` boşluklu yazım `\s*/\s*` ile destekleniyor. Ancak `Madde 14 /A(Ek:` satırında ayırıcının `(?=\(...Ek` ile eşleşip eşleşmediğini çalıştırmadan doğrulayamadım.

### P0-3: `657` `BÖLÜM: 6[FN:176]` atlanıyor, 15 madde yanlış bölüme bağlanıyor
- **Doğrulama:** DOĞRULANDI.
- **Düzeltme:** Kodda zaten vardı, tekrar uygulamadım. `KISIM_RE`, `BOLUM_RE` ve `LINE_STARTS_STRUCTURE_RE` sonlarında `(?:\s*\[FN:\d+\])*` var.
- **Veri etkisi:** Norm 657 yeniden üretilmeli. `BOLUM:6` oluşacak ve `MADDE:109..123` ona bağlanacak.

### P0-4: `3238` kompakt düzende 4 mülga madde `YURURLUKTE` işaretleniyor
- **Doğrulama:** DOĞRULANDI. Veri örnekleri raporda var. Madde başlığı bir önceki bloğa yapışıyordu.
- **Düzeltme:** Önceki yarım çalışmada yapılmış, bu oturumda dokunmadım. `split_body_into_blocks` sonuna "son geçiş" eklenmiş. Sonraki blok Madde/Kısım/Bölüm ise ve bloğun son satırı `looks_like_heading` olup `:` ile bitiyorsa, o satır ayrı blok oluyor. Ayrıca `_line_starts_inline_item` tek `\n` ile ayrılmış bent ve fıkraları bölüyor.
- **Veri etkisi:** Norm 3238 yeniden üretilmeli.
- **Açık nokta:** Mülga maddelerin gerçekten `MULGA` çıkıp çıkmadığını çalıştırarak teyit edemedim.

### P0-5: Cetvel, değişiklik tablosu ve imza bloğu madde/fıkra içine sızıyor
- **Doğrulama:** KISMEN. Önceki çalışmadan `find_amendment_table_cutoff` ve sabitler (`CETVEL_START_RE`, `ANNEX_TABLE_CUT_RE`, `SIGNATURE_BLOCK_RE`) tanımlı kalmıştı, ama `parse_norm_hierarchy` hiçbirini kullanmıyordu. Düzeltme pratikte etkisizdi.
- **Düzeltme:** YAPILDI, `parse_norm_hierarchy`.
  - Başlangıçta `step0_doc["tables"]` içinden `is_amendment_table` olan veya başlığı `AMENDMENT_TABLE_HEADER_RE` ile eşleşen tablo kimlikleri toplanıyor (`amend_table_ids`).
  - Döngüde, yapısal olmayan bir blok kuyruk başlangıcıysa `skipping_tail` bayrağı açılıyor. Kuyruk başlangıcı şunlardan biri:
    - `CETVEL_START_RE` eşleşmesi,
    - kısa blokta `ANNEX_TABLE_CUT_RE` eşleşmesi,
    - değişiklik tablosu yer tutucusu,
    - tek başına `CUMHURBAŞKANI` satırı veya hemen öncesindeki imza adı bloğu.
  - Bayrak açıkken sonraki bloklar atlanıyor. Bayrak, sonraki Kısım, Bölüm veya Madde başlığında kapanıyor.
  - Tüm gövdeyi kesmediğim için sonraki işlenemeyen maddeler korunuyor.
- **Veri etkisi:** 657, 5018, 4734, 2920, 244 ve CBK:7 yeniden üretilmeli.
- **Riskler:**
  - Bayrak yalnızca Kısım/Bölüm/Madde başlığında kapanıyor. İşlenemeyen-hüküm alt başlığı bayrağı kapatmıyor (alt başlık dalı bayraktan önce çalışıyor ve `continue` ediyor), bu yüzden onu izleyen paragraflar bir sonraki madde başlığına kadar atlanabilir.
  - `657:MADDE:239` ve `5018:...5793:GECICI_MADDE:2` için `CETVEL_START_RE` kalıbının gerçek veriyle eşleşip eşleşmediğini bilmiyorum. Eşleşmezse sızıntı sürer.
  - Yeniden üretimden sonra `fikra_count` ve `bent_count` değerlerini ve ilgili dosyalarda cetvel metni kalıp kalmadığını kontrol etmek gerekir.

## Değişen Dosyalar
- [src/step2_hierarchy.py](../../src/step2_hierarchy.py) (bu oturumda P0-1 ve P0-5; P0-2, P0-3, P0-4 önceki çalışmadan)

`src/step1_norms.py` ve `src/verify_step2.py` değişmedi.

## Çapraz / Sonraki Adımlar
- `python src/step2_hierarchy.py` ile `data/step2_hierarchy/*.json` yeniden üretilmeli. Bunu bu modda yapmadım.
- Yeniden üretimin ardından Adım 3'ten itibaren bağımlı çıktılar da yenilenmeli. IP2 d0..d5 ve QA seti etkilenir: 3238 yürürlük durumu, 4749 `MADDE:14/A`, 657 bölüm ağacı ve cetvellerin çıkarılması.
- [src/verify_step2.py](../../src/verify_step2.py) P1 bulgularını (sessiz fıkra/bent ID çakışmaları, numara atlama, `is_amendment_table` sızıntısı) hâlâ yakalamıyor. P0 kapsamı dışında olduğu için dokunmadım.
- Adım 0 tarafı (CAPRAZ): `cbk_7` imza satırları ve `657` `T186_3..T189_*` tabloları `is_amendment_table:false` işaretli. Adım 2'de başlık metniyle yakalıyorum ama kaynak Adım 0'da düzeltilmeli.
