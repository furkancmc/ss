# IP1 / Adım 0: PDF Çıkarımı ve OCR Denetim Raporu

## Özet
- **Genel sağlık:** 16 PDF'in tamamı (`15 pymupdf_structural` + `1 winrt_ocr_tr`) işlenmiş, `page_offsets` bütünlüğü %100 ve Unicode NFC normalizasyonu hatasız; ancak gövde/tablo/dipnot ayrımındaki yapısal hatalar nedeniyle **sessiz veri kaybı ve metin kirlenmesi** mevcut.
- **En kritik risk 1 (P0 – Sessiz hüküm/limit kaybı):** Blok düzeyinde tablo çakışma kontrolü ve 1-satırlı tablo filtresi nedeniyle `kanun_657` (7 sayfa) ve `kanun_4734` (s.74) içinde toplam **46 satır (2.314 karakter)** kanun hükmü ve Kamu İhale parasal limitleri hem `body_text` hem `tables`'dan tamamen silinmiş.
- **En kritik risk 2 (P0 – Dipnot sızıntısı ve tablo yutulması):** Blok düzeyinde dipnot kontrolü ile tam genişlik devam çizgisinin (`wide_hlines`) yok sayılması yüzünden 3 kanunda **18 dipnot + 1 devam bloğu (7.254 karakter)** `body_text`'e sızmış; `kanun_3238` s.6'daki Kararnameler Cetveli satırları dipnot sanılıp s.3'teki `FN_8`'e yapıştırılmış.
- **Kalite ve doğrulama açığı (P1/P2):** 82 adet 4+ haneli üst simge ham sayı olarak metne yapışmış, 7 değişiklik tablosu `is_amendment_table=False` etiketlenmiş, `cbk_7` Madde 12'de `"Başkamna"` OCR hatası kalmış; buna rağmen [src/verify_step0.py](../../src/verify_step0.py) *"Hiçbir yapısal anomali bulunmadı."* diyerek tüm bu hataları kaçırıyor.

## Bulgular

### [P0] Blok düzeyinde `rect_overlaps` kontrolü ve 1-satırlı tablo filtresi 46 satır (2.314 karakter) mevzuat metnini sessizce siliyor
- Konum: [src/step0_extract.py:136-146](../../src/step0_extract.py#L136-L146), [src/step0_extract.py:295-299](../../src/step0_extract.py#L295-L299)
- Kanıt:
  - Kodda `if any(rect_overlaps(bb, tuple(tb), margin=1.0) for tb in table_bboxes): continue` tüm metin bloğunu eliyor. PyMuPDF tablonun hemen altındaki/üstündeki gövde paragrafını aynı `block` içinde grupladığında o paragraf tamamen kayboluyor.
  - [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) üzerinde 7 sayfada 29 satır (2.120 krk) tamamen yok: s.16 (*"1 – Avukatlık stajını açıkta iken..."*, 107 krk), s.30 (*"B) ... Ek Gösterge: Bu Kanuna tabi kurumların..."*, 551 krk), s.111 (Ek Madde 33/2 *"üniversitelerin yataklı tedavi kurumlarında..."*, 345 krk), s.142 (*"Bu tutarlara 1309 Sayılı Kanunun 17 nci..."*, 262 krk), s.177 (*"Geçici Madde 1 – Bu Kanun ile Aylık Gösterge Tablosunda..."*, 262 krk), s.179 (*"Yukarıda belirtilen süre içinde 146 ncı maddenin..."*, 164 krk), s.186 (*"Geçici Madde 4 – 11 inci maddenin (a) bendi..."*, 429 krk).
  - [data/step0_parsed/kanun_4734.json](../../data/step0_parsed/kanun_4734.json) s.74'te `extract_page_tables()` `len(rows) < 2` / `non_empty_cells < 4` nedeniyle `tbl 4, 6, 8, 10` (1×2) tablolarını eleyip blok çakışması da `blk 8` ve `blk 10`'u düşürünce 17 satır (194 krk) silinmiş: `MADDE 8`, `MADDE 3 (g)` (`95.508.971` / `122.748.129`), `MADDE 13 (b)`, `MADDE 21 (f)` (`2.076.108` / `2.668.214`), `MADDE 22 (d)`, `MADDE 53 (j)/1` (`4.152.385` / `5.336.645`), `MADDE 53 (j)/2`, `MADDE 62 (h)` (`2.304.515` / `2.961.762`) dosyanın hiçbir yerinde yok; kalan `T74_2, T74_5, T74_7, T74_9` tabloları madde başlıksız kalmış.
- Etki: 657 sayılı Kanun'un Ek Gösterge hükmü, 2 geçici maddesi ve 4734 sayılı Kamu İhale Kanunu'nun güncel parasal limitleri/madde eşleşmeleri bilgi grafından ve QA veri setinden tamamen eksiliyor.
- Önerilen düzeltme: Tablo çakışmasını blok yerine satır (`line`) bazında ve satır merkez noktasıyla kontrol edin; tek satırlı (1×2+) gerçek tabloları `non_empty_cells >= 2` ile koruyun:
  ```python
  for line in block["lines"]:
      lb = line["bbox"]
      cy = (lb[1] + lb[3]) / 2.0
      cx = (lb[0] + lb[2]) / 2.0
      if any(tb[0] - 1 <= cx <= tb[2] + 1 and tb[1] - 1 <= cy <= tb[3] + 1 for tb in table_bboxes):
          continue
  ```
- Düzeltme eforu: M

### [P0] Blok düzeyinde dipnot ayrımı ve `wide_hlines` ihmali nedeniyle 18 dipnot + 1 devam bloğu (7.254 karakter) `body_text`'e sızıyor
- Konum: [src/step0_extract.py:278](../../src/step0_extract.py#L278), [src/step0_extract.py:313-325](../../src/step0_extract.py#L313-L325)
- Kanıt:
  - 3 kanunda 10 sayfada toplam 18 dipnot tanımı ve 1 devam bloğu `footnotes` yerine `body_text` içine düşmüş:
    - [data/step0_parsed/kanun_2886.json](../../data/step0_parsed/kanun_2886.json): s.5 (`[FN:5]`, 255 krk), s.12 (`[FN:12]`, 156 krk), s.23 (`[FN:21..23]`, 1.081 krk) — toplam 5 eksik dipnot (1.492 krk). PDF'te `short_hlines` doğru bulunmuş (`[728.3]`, `[627.1]`), ancak PyMuPDF son 12pt gövde satırıyla 11pt dipnotu aynı blokta birleştirdiği için `bb[1] < fn_line_y - 2.0` ve `block_max_sz == 12.0` olup blok gövde sayılmış.
    - [data/step0_parsed/kanun_4734.json](../../data/step0_parsed/kanun_4734.json): s.8 (`[FN:16]`), s.13 (`[FN:20]`), s.42 (`[FN:51]`), s.46 (`[FN:60]`), s.49 (`[FN:63]`), s.63 (`[FN:81]`) — aynı blok birleşme hatası, toplam 6 eksik dipnot (1.376 krk).
    - [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) s.19: `blk 2` (`y=254.1..771.1`, `sizes=[6.5, 10.0]`) dipnot #40 devamı + `#41..#47` tamamı (4.386 krk) `body_text`'e yazılmış. Sayfadaki tam genişlik Word devam çizgisi `wide=[233.8]` (`short=[]`) satır 278'de yok sayılmış, satır 324'teki `bb[1] > 380.0` eşiği ise `254.1 <= 380.0` olduğundan tetiklenmemiş.
- Etki: Gövde madde metinleri değişiklik dipnotlarıyla kirleniyor, 18 dipnot `footnotes` dizisinden kayboluyor ve `superscript_count` şişiyor.
- Önerilen düzeltme: Standart 12pt şablonda `is_fn_line` kararını satır (`line`) bazında verin; `short_hlines` boşsa `wide_hlines` çizgisini (altında `<= body_font_size - 1.0` satır varsa) `fn_line_y` olarak kullanın:
  ```python
  fn_line_y = short_hlines[-1] if short_hlines else (wide_hlines[0] if wide_hlines else None)
  # satır içinde:
  is_fn_line = (
      (fn_line_y is not None and ly0 >= fn_line_y - 2.0 and line_max_sz <= body_font_size - 0.5)
      or (ly0 > 380.0 and line_max_sz <= body_font_size - 0.8)
  )
  ```
- Düzeltme eforu: M

### [P0] `kanun_3238` s.6'daki Kararnameler Cetveli ASCII çizgisi dipnot sanılıyor ve 3 sayfa atlayarak `FN_8`'e yapışıyor
- Konum: [src/step0_extract.py:33](../../src/step0_extract.py#L33), [src/step0_extract.py:362-367](../../src/step0_extract.py#L362-L367), [src/step0_extract.py:442-473](../../src/step0_extract.py#L442-L473)
- Kanıt:
  - [data/step0_parsed/kanun_3238.json:323-328](../../data/step0_parsed/kanun_3238.json#L323-L328) (s.6): *"KARARNAMELER İLE YAPILAN DEĞİŞİKLİKLER CETVELİ"* altındaki sütun ayırıcı `____________         __________ _______________      _______________` satırı `DASH_SEP_RE` (`^[–—\-_]{5,}\s*`) ile eşleşip `in_compact_fn = True` yapmış. Tablonun 2 veri satırı (`30/12/1987 87/12468 ...` ve `1/4/1994 94/5367 ...`) gövdeden kopup `footnote_blocks`'a aktarılmış.
  - [data/step0_parsed/kanun_3238.json:91-95](../../data/step0_parsed/kanun_3238.json#L91-L95): `parse_structured_footnotes` ardışık olmayan sayfaları ayırmadığı için s.6'daki bu 3 satır s.3'teki `FN_8` dipnotuna eklenmiş: `"...şeklinde değiştirilmiştir. ____________ ... 30/12/1987 87/12468 ... 1/4/1994 94/5367 ..."`.
- Etki: 3238 sayılı Kanun sonundaki Kararnameler Cetveli gövdede verisiz (yalnızca başlık) kalmış, `FN_8` dipnotu bozulmuş.
- Önerilen düzeltme: `DASH_SEP_RE`'yi sütunlu çizgileri dışlayacak şekilde tek kesintisiz ayırıcıya kısıtlayın (`r"^[–—\-_]{5,}\s*$"` ve `lx0 <= left_margin + 5`); `parse_structured_footnotes`'ta `pnum > current["page"] + 1` olduğunda `current`'ı kapatıp birleştirmeyi engelleyin.
- Düzeltme eforu: S

### [P1] Çoklu/bitişik üst simge dipnot numaraları 82 yerde gövde metnine ham rakam yapıştırıyor ve 2–3 haneli birleşik etiketler gerçek dipnotlarla çakışıyor
- Konum: [src/step0_extract.py:215-227](../../src/step0_extract.py#L215-L227)
- Kanıt:
  - `is_fn_token = bool(re.fullmatch(r"(?:\(\d{1,3}\)|\d{1,3})", stripped))` yalnızca 1–3 haneli tek grubu yakalıyor.
  - PDF'te `flags & 1` (üst simge) taşıyan 4+ haneli bitişik dipnot span'ları **7 kanunda toplam 82 kez** `body_text`'e ham yapışmış: `kanun_657` (46 kez, örn. `".798081828384858687888990919293949555969798"`, `".8910"`, `")5249"`), `kanun_5018` (14, örn. `".4849505152"`), `kanun_4749` (10, örn. `",4567"`, `".111314"`), `kanun_4734` (6, örn. `"n232425"`), `kanun_2920` (3), `kanun_2886` (2), `kanun_3212` (1).
  - [data/step0_parsed/kanun_3238.json:259](../../data/step0_parsed/kanun_3238.json#L259): `' (1)(2) '` ve `'(2)(3) '` span'ları (`size=6.5/6.0, flags=5`) çoklu parantez olduğu için dönüştürülmeden gövdede kalmış.
  - 2–3 haneli bitişik üst simgeler tek `[FN:n]` etiketi olarak yazılarak ya var olmayan numaraya ya da belgedeki başka bir dipnota çakışmış: `kanun_657` s.1 `KANUNU[FN:123]` (aslında 1,2,3 — #123 ile çakışıyor), s.3 `[FN:67]`; `kanun_4734` s.3 `[FN:456]`, s.4 `[FN:89]` (#89 ile çakışıyor); `kanun_2920` s.1 `[FN:12]`; `kanun_3212` s.4 `[FN:56]`; `kanun_4749` s.2 `[FN:12]`; `kanun_5018` s.5 `[FN:89]`; `kanun_6136` s.1 `[FN:12]`, s.3 `[FN:567]`.
- Etki: Madde metinlerinde bozuk rakam dizileri birikiyor, `[FN:n]` işaretçileri yanlış dipnotlara bağlanıyor.
- Önerilen düzeltme: Çoklu parantezleri `re.fullmatch(r"(?:\(\d{1,3}\))+", stripped)` ile tek tek `[FN:x]`'e bölün; saf rakam üst simgelerde (`flags & 1` ve `re.fullmatch(r"\d+", stripped)`) sayfadaki dipnot etiket kümesine göre bölme (segmentasyon) uygulayın.
- Düzeltme eforu: M

### [P1] `kanun_657` s.28'de üst simge olmayan dipnot numaraları (`104`, `105`) bölünemeyip `FN_96` (`label=103`) içine birleşiyor
- Konum: [src/step0_extract.py:34-37](../../src/step0_extract.py#L34-L37), [src/step0_extract.py:228-231](../../src/step0_extract.py#L228-L231), [src/step0_extract.py:440](../../src/step0_extract.py#L440)
- Kanıt:
  - [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) s.28 `footnote_blocks` içinde `104 2/7/2018 tarihli...` ve `105 13/2/2011 tarihli...` satırları PDF'te 10pt düz metin olduğu için satır 228 (`sz <= body_font_size - 2.5`) tarafından `[104]`/`[105]` yapılmamış.
  - Satır 440 `fn_entry_re` yalnızca `[n]` veya `(n)` eşleştirdiğinden `104` ve `105` ayrı kayıt olmak yerine `FN_96` (`label="103"`) metninin devamına yapıştırılmış. Dosya başında tanımlı `FOOTNOTE_START_RE` (satır 34–37) bu kalıbı yakalayacak şekilde yazılmış ancak hiçbir yerde kullanılmıyor.
- Etki: `kanun_657`'de 2 dipnot kaydı kayboluyor, `FN_96` 3 farklı dipnotu tek metinde birleştiriyor.
- Önerilen düzeltme: `parse_structured_footnotes` içinde `fn_entry_re` eşleşmezse `FOOTNOTE_START_RE` (örn. `r"^(\d{1,3})\s+(?:\d{1,2}/\d{1,2}/\d{4}|Bu\s|Anayasa|AYM)"`) ile yeni dipnot başlatın.
- Düzeltme eforu: S

### [P1] `is_amendment_table` 7 değişiklik/yürürlükten kaldırma tablosunu yanlış sınıflandırıyor (devam sayfaları + Türkçe `İ.lower()` hatası)
- Konum: [src/step0_extract.py:38-44](../../src/step0_extract.py#L38-L44), [src/step0_extract.py:118-123](../../src/step0_extract.py#L118-L123)
- Kanıt:
  - Başlıksız devam sayfaları `is_amendment_table=False`: [data/step0_parsed/kanun_4735.json](../../data/step0_parsed/kanun_4735.json) `T23_1` (s.23: `7394 | Geçici Madde 6 | 15/4/2022`), [data/step0_parsed/kanun_6136.json](../../data/step0_parsed/kanun_6136.json) `T21_1` (s.21: `KHK/676 | 6, 7 | 29/10/2016`).
  - [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) `T186_3, T187_1, T188_1, T189_1, T190_1` (5 tablo): Başlık *"657 SAYILI KANUNDA EK VE DEĞİŞİKLİK YAPAN MEVZUATIN YÜRÜRLÜKTEN KALDIRDIĞI KANUN VE HÜKÜMLERİ GÖSTERİR LİSTE"* olmasına rağmen `is_amendment_table=False`. İki neden: `AMENDMENT_TABLE_KEYWORDS` *"yapan"* / *"yürürlükten kaldırdığı"* içermiyor ve Python'da `"İ".lower()` `'i\u0307'` ürettiğinden tamamı büyük Türkçe başlıklarda `i` içeren anahtar kelimeler (örn. `"değişiklik"`) eşleşmiyor.
- Etki: Toplam 7 değişiklik/ilga tablosu içerik tablosu olarak işaretleniyor.
- Önerilen düzeltme: Türkçe uyumlu küçültme (`sample.replace("İ", "i").replace("I", "ı").lower()`), `"ek ve değişiklik yapan mevzuat"` / `"yürürlükten kaldırdığı"` anahtarları ve önceki sayfadaki son tablo `is_amendment_table=True` + aynı sütun sayısı ise devam tablosunu `True` yapma kuralı ekleyin.
- Düzeltme eforu: S

### [P1] `cbk_7` OCR çıktısında `"Başkamna"` hatası kalmış; `ocr_winrt.py` kural seti belgeye aşırı uyumlu ve `(l)`/`(I)` bozulmasına açık
- Konum: [src/ocr_winrt.py:120](../../src/ocr_winrt.py#L120), [src/ocr_winrt.py:124-163](../../src/ocr_winrt.py#L124-L163), [data/step0_parsed/cbk_7.json:14](../../data/step0_parsed/cbk_7.json#L14) ve [51](../../data/step0_parsed/cbk_7.json#L51)
- Kanıt:
  - [data/step0_parsed/cbk_7.json:51](../../data/step0_parsed/cbk_7.json#L51) (MADDE 12): `"...Savunma Sanayii Müsteşarına yapılan atıflar Savunma Sanayii\nBaşkamna, ..."`. [src/ocr_winrt.py:132](../../src/ocr_winrt.py#L132) `("Savunma Sanayii Başkamna", "Savunma Sanayii Başkanına")` kuralı satır bazlı (`clean_ocr_line`) çalıştığı için satır sonu kesmesinde eşleşmemiş.
  - `OCR_WORD_FIXES` içindeki 27 kuralın çoğu son boşluk/noktalama (`"Savurma "`, `"Uzmam "`, `"eünek."`, `"uymadığım,"`) içerdiğinden satır sonu veya farklı noktalama durumunda kırılır.
  - [src/ocr_winrt.py:120](../../src/ocr_winrt.py#L120): `(r"\(\s*[Il]\s*\)", "(1)")` bağlamsız çalışır; yeni bir taranmış mevzuatta `(l)` bendi veya `(I)` Romen rakamı geçerse sessizce `(1)` yapar.
  - [data/step0_parsed/cbk_7.json:14](../../data/step0_parsed/cbk_7.json#L14): Ortalanmış başlık satırı `firstX >= minX + 45.0` nedeniyle `CUMHURBAŞKANLIĞI\n\nKARARNAMESİ` şeklinde iki paragrafa bölünmüş.
- Etki: `cbk_7` Madde 12'de bozuk unvan (`Başkamna`) kalıyor; ileride eklenecek taranmış PDF'lerde `(l)`/`(I)` bentleri bozulma riski taşıyor.
- Önerilen düzeltme: Tekil kelime düzeltmelerini `\b` sınırıyla (örn. `r"\bBaşkamna\b" -> "Başkanına"`) sayfa metni üzerinde uygulayın; `(l)/(I) -> (1)` kuralını `r"(MADDE\s+\d+\s*-\s*)\(\s*[Il]\s*\)"` bağlamına kısıtlayın.
- Düzeltme eforu: S

### [P2] `verify_step0.py` sessiz veri kayıplarını, sızan dipnotları ve eksik etiketleri tespit etmiyor
- Konum: [src/verify_step0.py:48-78](../../src/verify_step0.py#L48-L78)
- Kanıt: `python src/verify_step0.py` mevcut 16 JSON dosyasında *"Hiçbir yapısal anomali bulunmadı."* ve çıkış kodu `0` döndürüyor; ancak aynı dosyalarda 2.314 krk kayıp metin, 7.254 krk `body_text`'e sızmış dipnot, 20 eksik dipnot etiketi (`kanun_2886`: 5, `kanun_4734`: 6, `kanun_657`: 9), `kanun_3238` `FN_8` bozulması ve 82 yapışık üst simge bulunuyor.
- Etki: Adım 0 hataları doğrulama kapısından fark edilmeden geçerek sonraki pipeline adımlarına taşınıyor.
- Önerilen düzeltme: Betiğe (a) ham PDF vs çıkarılan metin sayfa bazlı karakter farkı (`|diff| > 30`), (b) `body_text`'te `(?m)^\[FN:\d+\]\s` sızıntı taraması, (c) `1..max_label` dipnot boşluk kontrolü, (d) 4+ haneli yapışık üst simge taraması ve anomali durumunda `sys.exit(1)` ekleyin.
- Düzeltme eforu: S

### [P2] `ocr_winrt.py` PowerShell betiğinde O(n²) dizi kopyalama, DPI'a sabit eşikler, kaynak sızıntısı ve timeout eksikliği
- Konum: [src/ocr_winrt.py:57-108](../../src/ocr_winrt.py#L57-L108), [src/ocr_winrt.py:170-239](../../src/ocr_winrt.py#L170-L239)
- Kanıt:
  - Satır 63, 81, 86, 96, 103: PowerShell `+=` ile her kelimede/satırda dizi yeniden kopyalanıyor (O(n²)); satır 78–79'da `$lastRow | Measure-Object -Average` her kelime iterasyonunda tekrar hesaplanıyor.
  - Satır 80 (`18.0` px) ve satır 99 (`45.0` px): `dpi=350` varsayımıyla sabitlenmiş; farklı `dpi` değerinde satır birleştirme/girinti kırılır.
  - Satır 57/107: `$bitmap` (`SoftwareBitmap`) `Dispose()` edilmiyor ve `$stream.Dispose()` `try/finally` içinde değil. Satır 170/239: `pymupdf.open` `try/finally` bloğunda değil (`RuntimeError` halinde açık kalır).
  - Satır 180–196: `subprocess.run` çağrısında `timeout` yok; `page_{idx:03d}.png` + `Sort-Object Name` 1000+ sayfada sıralamayı bozar; ayrıca Windows/WinRT bağımlılığı Linux/macOS tekrar üretilebilirliğini engeller.
- Etki: Çok sayfalı taranmış PDF'lerde bellek sızıntısı, ciddi yavaşlama ve kilitlenme riski.
- Önerilen düzeltme: PowerShell'de `[System.Collections.Generic.List[object]]::new()`, `$bitmap.Dispose()` + `try/finally`, `$Dpi / 350.0` ölçekli eşikler; Python'da `with pymupdf.open(str(pdf_path)) as doc:`, `page_{idx:05d}.png` ve `timeout=300` kullanın.
- Düzeltme eforu: S

### [P2] `derive_norm_id` çakışma riski, `is_scanned_pdf` kısmi tarama körlüğü, PUA/`U+2008` temizlenmemesi ve 3-4 kez `get_text` tekrarı
- Konum: [src/step0_extract.py:47-84](../../src/step0_extract.py#L47-L84), [src/step0_extract.py:237](../../src/step0_extract.py#L237), [src/step0_extract.py:244-254](../../src/step0_extract.py#L244-L254), [src/step0_extract.py:280](../../src/step0_extract.py#L280)
- Kanıt:
  - `derive_norm_id` (satır 53–56): Savunma Sanayii dışındaki tüm CBK'lar için sabit `"cbk_diger"` üretiyor; `main()` (satır 601–604) aynı `norm_id` çıktısının üzerine sessizce yazar. (Mevcut 16 PDF'te çakışma yok.)
  - `is_scanned_pdf` (satır 61–66): Belge geneli ortalama karaktere bakıyor (`avg_chars < 150 and total_imgs >= len(doc)`); yalnızca belirli sayfaları taranmış karma PDF'lerde OCR tetiklenmez.
  - Normalizasyon: [data/step0_parsed/kanun_657.json](../../data/step0_parsed/kanun_657.json) s.180'de Private Use Area karakteri `\uf0b2` (1 kez), [data/step0_parsed/kanun_4734.json](../../data/step0_parsed/kanun_4734.json) s.6'da (2 kez) ve [data/step0_parsed/kanun_4735.json](../../data/step0_parsed/kanun_4735.json) s.19'da (3 kez) `U+2008` (`"E:\u20082020/11"`) kalmış; satır 237 yalnızca `[ \t]+` normalize ediyor.
  - Performans: Aynı dijital PDF sayfaları `is_scanned_pdf` (`get_text()`), `detect_dominant_font_size` (`get_text("dict")`), `detect_left_margin` (`get_text("dict")`, ilk 20 sayfa) ve `extract_digital_pdf` (`get_text("dict")`) boyunca 3–4 kez yeniden ayrıştırılıyor.
- Etki: Yeni CBK eklendiğinde dosya üzerine yazma riski; `U+2008` nedeniyle esas no regex eşleşmelerinde kırılganlık; 541 sayfa için gereksiz ayrıştırma maliyeti.
- Önerilen düzeltme: `main()` içinde `norm_id` benzersizlik kontrolü ekleyin; satır 237'de `[\t\u00a0\u2000-\u200a ]+` → `" "` ve `[\ue000-\uf8ff]` → `""` uygulayın; `page.get_text("dict")` çıktılarını belge başına bir kez önbellekleyin.
- Düzeltme eforu: S

### [P3] Kullanılmayan sabit (`FOOTNOTE_START_RE`) ve docstring/yorum–kod uyumsuzluğu
- Konum: [src/step0_extract.py:34-37](../../src/step0_extract.py#L34-L37), [src/step0_extract.py:175](../../src/step0_extract.py#L175) vs [188](../../src/step0_extract.py#L188), [src/step0_extract.py:406](../../src/step0_extract.py#L406) vs [411](../../src/step0_extract.py#L411)
- Kanıt:
  - `FOOTNOTE_START_RE` tanımlı ama dosyada hiç kullanılmıyor (toplam 1 geçiş).
  - `find_footnote_hlines` docstring'i `x0<150, width 40..300` diyor, kod `90 <= r.width <= 220 and r.x0 <= 85` uyguluyor.
  - Satır 406 yorumu `>= body*2.1` diyor, satır 411 kodu `body_font_size * 2.3` kullanıyor.
- Etki: Kod bakımında yanıltıcı belgeleme.
- Önerilen düzeltme: `FOOTNOTE_START_RE`'yi dipnot bölme düzeltmesinde kullanın veya silin; yorum/docstring eşiklerini koda eşitleyin.
- Düzeltme eforu: S

## Doğrulanan Sağlam Noktalar
- **16/16 PDF kapsamı ve özet tutarlılığı:** Kök dizindeki 16 PDF'in tamamı benzersiz `norm_id` ile işlenmiş ve [data/step0_parsed/_summary.json](../../data/step0_parsed/_summary.json) ile birebir uyumlu çıktı vermiş.
- **`page_offsets` birebir doğruluğu:** 16 belgedeki tüm sayfalarda `body_text[start_char:end_char] == pages[i]["body_text"]` doğrulandı (**0 uyuşmazlık**). Boş çıkan 2 sayfa (`kanun_2920` s.40, `kanun_5018` s.69) ham PDF'te de gerçekten boş (`raw_len=0, imgs=0`).
- **Tablo dışı yüksek karakter kapsamı:** 15 dijital PDF'in 13'ünde ham PDF vs çıkarılan (gövde+dipnot+tablo) karakter farkı `%0,35`'in altında (örn. `kanun_2531` %100.00, `kanun_5202` %99.98, `kanun_3833` %99.95, `kanun_4735` %99.94, `kanun_5201` %99.94).
- **Unicode NFC ve Türkçe karakter doğruluğu:** 16 belgenin tamamında `body_text` + `footnotes` %100 NFC formda (`is_nfc=True`); birleşik diakritik (`U+0307` vb.) veya `U+FFFD` bozulması yok.
- **Taranmış PDF yönlendirmesi ve 3238 kompakt şablon madde koruması:** `cbk_7.pdf` (3 sayfa; s.1–2 görsel tabanlı) doğru şekilde `winrt_ocr_tr` ile işlenmiş ve `MADDE 1`..`MADDE 14` tam çıkarılmış; `kanun_3238` (9pt) tüm 36 madde başlığını gövdede korumuş.

## Çapraz-Notlar
- **IP1 Adım 1+ ve IP2 QA etkisi (veri kaybı):** `kanun_657` (Madde 43/B Ek Gösterge, Madde 36/1, Ek Madde 33/2, Geçici Madde 1 ve 4) ile `kanun_4734` s.74 parasal limitlerinin Adım 0'da kaybolması, sonraki madde/fıkra bölme, Neo4j grafı ve `ip2_dataset` QA üretiminde bu hükümlere dair eksik/yanlış yanıt (veya yanlış abstention) riskine yol açar.
- **IP1 madde/dipnot kirlenmesi:** `kanun_2886`, `kanun_4734` ve `kanun_657` s.19'da `body_text`'e sızan 18 dipnot (7.254 krk) ile 82 yapışık üst simge, Adım 1 madde metinlerini ve sonraki embedding/chunk kalitesini doğrudan etkiler; çakışan `[FN:123]`/`[FN:89]` etiketleri dipnot-madde ilişkilendirme adımlarında yanlış eşleşme üretebilir.
- **IP1 tablo/değişiklik işleme:** `is_amendment_table=False` işaretlenen 7 değişiklik/ilga tablosu (`kanun_4735` T23_1, `kanun_6136` T21_1, `kanun_657` T186_3..T190_1) ve `kanun_3238` s.6 Kararnameler Cetveli'nin `FN_8`'e karışması, değişiklik tarihçesi/yürürlük çıkarımı yapan sonraki adımları etkiler.
- **IP1 varlık/atıf çıkarımı:** `cbk_7` Madde 12'deki `"Savunma Sanayii Başkamna"` OCR hatası, sonraki adımlarda *"Savunma Sanayii Başkanı"* varlık/atıf eşleştirmesini kaçırabilir.
