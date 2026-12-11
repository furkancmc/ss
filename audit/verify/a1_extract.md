# a1_extract P0 Dogrulama ve Duzeltme Raporu

## Ozet
- Toplam **3 P0** bulgusu incelendi: **3/3 DOGRULANDI** (0 kismen, 0 yanlis-alarm).
- Yalnizca izinli dosya olan [src/step0_extract.py](../../src/step0_extract.py) icinde **3 P0 duzeltmesi** uygulandi; [src/ocr_winrt.py](../../src/ocr_winrt.py) ve [src/verify_step0.py](../../src/verify_step0.py) dosyalarinda P0 bulgusu olmadigi icin degisiklik yapilmadi.
- Komut calistirma yasagi nedeniyle PDF'ler yeniden islenmedi; mevcut `data/` ciktilari guncel degildir ve Adim 0'dan baslayarak yeniden uretim gerekir.

## P0 Sonuclari

### P0-1: Blok duzeyinde `rect_overlaps` kontrolu ve 1-satirli tablo filtresi mevzuat metnini sessizce siliyor
- Dogrulama: **DOGRULANDI** —
  - Kod kaniti: Eski [src/step0_extract.py](../../src/step0_extract.py) icinde `extract_page_tables()` `len(rows) < 2` ve `non_empty_cells < 4` kosullariyla 1-satirli (`1x2+`) tablolari eliyordu; `extract_digital_pdf()` icindeki blok duzeyindeki `if any(rect_overlaps(bb, tuple(tb), margin=1.0) for tb in table_bboxes): continue` kontrolu ise tabloyla ayni PyMuPDF blogunda birlesen tablo disi govde satirlarini tamamen dusuruyordu.
  - Veri kaniti:
    - [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) s.16'da `T16_1` hemen ardindan `1 – ...` bendi yok (`[TABLE:T16_1]\n\n2 – Dört yıl süreli...`, [kanun_657.json](../../data/step0_parsed/kanun_657.json#L7070)); s.30'da `T30_1` sonrasinda `B) ... Ek Gösterge` basligi/hukmu eksik ve dogrudan `"Bu ek göstergeler..."` ile basliyor ([kanun_657.json](../../data/step0_parsed/kanun_657.json#L7196)); s.111'de `T111_1` sonrasinda Ek Madde 33/2'nin baslangici eksik ([kanun_657.json](../../data/step0_parsed/kanun_657.json#L7896)); s.142 (`T142_1`, [kanun_657.json](../../data/step0_parsed/kanun_657.json#L8141)), s.177 (`T177_1` sonrasinda `Geçici Madde 1` yok, dogrudan `Geçici Madde 2` geliyor, [kanun_657.json](../../data/step0_parsed/kanun_657.json#L8468)), s.179 (`T179_1` sonrasinda `Geçici Madde 6` oncesi fıkra yok, [kanun_657.json](../../data/step0_parsed/kanun_657.json#L8486)) ve s.186 (`T186_1..T186_3` cevresindeki `Geçici Madde 4` yok, [kanun_657.json](../../data/step0_parsed/kanun_657.json#L8541)) metinleri eksik.
    - [data/step0_parsed/kanun_4734.json](../../data/step0_parsed/kanun_4734.json#L2427-L2439) s.74'te `tables` dizisi yalnizca `["T74_1", "T74_2", "T74_5", "T74_7", "T74_9"]` iceriyor (`T74_3`, `T74_4`, `T74_6`, `T74_8`, `T74_10` eksik); `body_text` icinde `MADDE 8`, `MADDE 3 (g)`, `MADDE 13 (b)`, `MADDE 21 (f)`, `MADDE 22 (d)`, `MADDE 53 (j)/1`, `MADDE 53 (j)/2`, `MADDE 62 (h)` basliklari ve tek satirli parasal limit degerleri bulunmuyor.
- Duzeltme: **YAPILDI** ([src/step0_extract.py](../../src/step0_extract.py#L97-L109) `line_in_tables`, [src/step0_extract.py](../../src/step0_extract.py#L155-L176) `extract_page_tables`, [src/step0_extract.py](../../src/step0_extract.py#L351-L413) `extract_digital_pdf`) —
  - `extract_page_tables` icinde `len(rows) < 2` kisiti kaldirildi; tek satirli (`len(rows) == 1`) `1x2+` tablolar icin `min_cells = 2`, cok satirli tablolar icin `min_cells = 4` uygulandi.
  - `extract_digital_pdf` icinde blok duzeyindeki `rect_overlaps` atlamasi kaldirildi; hem standart 12pt hem 9pt kompakt sablon dongulerinde satir merkez noktasiyla `line_in_tables(line["bbox"], table_bboxes)` kontrolu getirildi.
- Veri etkisi: Evet, mevcut `data/step0_parsed/*.json` ciktilari eksik metin/tablo iceriyor; Adim 0'dan (`step0` -> `step1`..`step6` ve sonrasinda `ip2_dataset`) itibaren yeniden uretim gerekir.

### P0-2: Blok duzeyinde dipnot ayrimi ve `wide_hlines` ihmali nedeniyle dipnotlar `body_text`'e siziyor
- Dogrulama: **DOGRULANDI** —
  - Kod kaniti: Eski [src/step0_extract.py](../../src/step0_extract.py) icinde `fn_line_y = short_hlines[-1] if (short_hlines and not is_compact_template) else None` tam genislik devam cizgilerini (`wide_hlines`) yok sayiyor, dipnot karari ise satir yerine blok baslangicina (`bb[1]`) ve blok maksimum puntosuna (`block_max_sz`) gore `is_fn_block` olarak veriliyordu.
  - Veri kaniti:
    - [kanun_2886.json](../../data/step0_parsed/kanun_2886.json): s.5 (`[FN:5]`, [L430](../../data/step0_parsed/kanun_2886.json#L430)), s.12 (`[FN:12]`, [L487](../../data/step0_parsed/kanun_2886.json#L487)), s.23 (`[FN:21]`, `[FN:22]`, `[FN:23]`, [L574](../../data/step0_parsed/kanun_2886.json#L574)) `body_text` icine dusmus ve `footnote_blocks: []` kalmis (toplam 5 eksik dipnot).
    - [kanun_4734.json](../../data/step0_parsed/kanun_4734.json): s.8 (`[FN:16]`, [L1893](../../data/step0_parsed/kanun_4734.json#L1893)), s.13 (`[FN:20]`, [L1932](../../data/step0_parsed/kanun_4734.json#L1932)), s.42 (`FN_50` devami + `[FN:51]`, [L2171](../../data/step0_parsed/kanun_4734.json#L2171)), s.46 (`[FN:60]`, [L2205](../../data/step0_parsed/kanun_4734.json#L2205)), s.49 (`[FN:63]`, [L2230](../../data/step0_parsed/kanun_4734.json#L2230)), s.63 (`[FN:81]`, [L2346](../../data/step0_parsed/kanun_4734.json#L2346)) `body_text` icinde, `footnote_blocks: []` (toplam 6 eksik dipnot + 1 devam blogu).
    - [kanun_657.json](../../data/step0_parsed/kanun_657.json#L7098-L7100) s.19: `FN_40` devam satirlari + `[FN:41]..[FN:47]` `body_text` icine yazilmis, `footnote_blocks: []`.
- Duzeltme: **YAPILDI** ([src/step0_extract.py](../../src/step0_extract.py#L112-L123) `_line_starts_with_fn_marker`, [src/step0_extract.py](../../src/step0_extract.py#L310-L407) `extract_digital_pdf`) —
  - `short_hlines` bossa `wide_hlines` icinden altinda tablo disi metin bulunan ve altindaki tum tablo disi satirlar `<= body_font_size - 0.5` olan ilk cizgi `fn_line_y` olarak secildi.
  - Standart 12pt sablonda dipnot karari satir bazli `is_fn_line` olarak yeniden yazildi (`fn_line_y` altinda ve `line_max_sz <= body_font_size - 0.5`, ya da `fn_line_y is None` iken `ly0 > 380.0`, `line_max_sz <= body_font_size - 0.8`, altinda tablo yok ve dipnot baglami/`_line_starts_with_fn_marker` saglaniyorsa). Tablo basliklarinin (`kanun_4734` s.74 gibi) dipnot sayilmamasi icin `fn_line_y is None` yedek kosulu korundu.
- Veri etkisi: Evet, `kanun_2886`, `kanun_4734` ve `kanun_657` ciktilari Adim 0'dan itibaren yeniden uretilmelidir.

### P0-3: `kanun_3238` s.6'daki Kararnameler Cetveli ASCII cizgisi dipnot saniliyor ve `FN_8`'e yapisiyor
- Dogrulama: **DOGRULANDI** —
  - Veri kaniti: [kanun_3238.json](../../data/step0_parsed/kanun_3238.json#L322-L333) s.6 `footnote_blocks` icinde `["____________         __________ _______________      _______________", "30/12/1987 87/12468 31/12/1987 19681 Mük. 12", "1/4/1994 94/5367 5/4/1994 21896 12"]` yer aliyor, `body_text` ise yalnizca baslikta kesiliyor. [kanun_3238.json](../../data/step0_parsed/kanun_3238.json#L91-L95) icinde s.3'teki `FN_8` sonuna bu 3 satir eklenmis durumda: `"...şeklinde değiştirilmiştir. ____________         __________ _______________      _______________ 30/12/1987 ... 1/4/1994 ..."`.
  - Kod kaniti: `DASH_SEP_RE = re.compile(r"^[–—\-_]{5,}\s*")` satir sonunu kisitlamadigi icin sutunlu alt cizgi satirini dipnot ayiricisi sayip `in_compact_fn = True` yapiyordu; `parse_structured_footnotes()` ise sayfa boslugu (`pnum > last_page + 1`) kontrolu yapmadigi icin s.6 satirlarini s.3'teki `FN_8`'e ekliyordu.
- Duzeltme: **YAPILDI** ([src/step0_extract.py](../../src/step0_extract.py#L427-L438) `extract_digital_pdf`, [src/step0_extract.py](../../src/step0_extract.py#L511-L555) `parse_structured_footnotes`) —
  - `extract_digital_pdf` kompakt sablon kolunda `DASH_SEP_RE` eslesmesi sonrasi kalan kismin (`cleaned_after_dash`) yalnizca cizgi/bosluk karakterlerinden (`[–—\-_\s]+`) olusup olusmadigini denetleyen `is_multi_col_rule` korumasi eklendi; sutunlu cizgilerde `in_compact_fn` tetiklenmezken tekli ayiricilar ve varsa satir ici dipnot metni korunur.
  - `parse_structured_footnotes` icinde `last_page` takip edilerek etiketsiz satirlarda `pnum > last_page + 1` oldugunda onceki `current` dipnotu kapatilir ve ardisik olmayan sayfa satirlarinin eski dipnota yapismasi engellenir.
- Veri etkisi: Evet, [data/step0_parsed/kanun_3238.json](../../data/step0_parsed/kanun_3238.json) Adim 0'dan itibaren yeniden uretilmelidir.

## Degisen Dosyalar
- [src/step0_extract.py](../../src/step0_extract.py) (`line_in_tables`, `_line_starts_with_fn_marker`, `extract_page_tables`, `extract_digital_pdf`, `parse_structured_footnotes`)

## Capraz / Sonraki Adimlar
- **Yeniden uretim & dogrulama (komut yasagi nedeniyle calistirilmadi):** Duzeltilen [src/step0_extract.py](../../src/step0_extract.py) ile `python -m src.step0_extract` (ve ardindan `python src/verify_step0.py`) calistirilarak 16 PDF icin `data/step0_parsed/` ciktilari yeniden uretilmeli ve `kanun_657`, `kanun_4734` (s.74), `kanun_2886`, `kanun_3238` (s.6 & `FN_8`) ciktilari dogrulanmalidir.
- **CAPRAZ (IP1 Adim 1..6 & IP2 `ip2_dataset`):** Adim 0 ciktilari degiseceginden IP1 sonraki adimlarinin (`src/step1`..`src/step6`, Neo4j grafi) ve IP2 QA veri setinin (`ip2_dataset/src/d0`..`d5`) yeniden uretilmesi gerekir; ozellikle `kanun_4734` s.74 parasal limitleri, `kanun_657` Ek Gosterge/gecici maddeleri, `kanun_3238` Kararnameler Cetveli ve dipnotlardan temizlenen govde metinleri tum alt akisi etkiler.
- **Kapsam disi P1/P2/P3 notu:** Rapordaki P1/P2/P3 bulgulari (bitisik coklu ust simgeler, `kanun_657` s.28 dipnot `104`/`105`, `is_amendment_table` Turkce `İ.lower()`/devam sayfalari, `ocr_winrt.py` `"Başkamna"` ve PowerShell iyilestirmeleri, `verify_step0.py` ek kontrolleri) yalnizca P0 kapsami nedeniyle bu adimda degistirilmemistir.
