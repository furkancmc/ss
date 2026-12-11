# IP1 / Adım 3–4a: Değişiklikler ve Atıflar (Kural Tabanlı) Denetim Raporu

## Özet
- **Genel sağlık:** Adım 3 (2.880 olay; 1.498 satır içi, 746 dipnot, 636 tablo) ve Adım 4a (1.389 atıf, 207 dış stub norm) tamamen deterministik çalışıyor, şema bütünlüğü ve `verify_step3.py` / `verify_step4a.py` kontrollerinden geçiyor (0 geçersiz düğüm/öz-döngü).
- **En kritik atıf riskleri (P0):** Adım 4a'da göreli fıkra yakalayıcısı (`REL_ORD_FIKRA_RE`) başka maddelere ait çoklu/mülga fıkra atıflarını kaynak maddenin kendisine bağlıyor (20 hatalı kenar); `active_norm_at` bağlam sınırı koymadığı için dış normlar cümle sonundaki iç maddelere sızıyor (`657 Md.48` → `KANUN:5393/5258/6172/4924:MADDE:48`) ve tanınmayan dış kanunlar sessizce kaynak norma bağlanıyor (`Toprak ve Tarım Reformu Kanunu` → `657 Md.189..200`, 8 hatalı `RESOLVED` kenar).
- **En kritik değişiklik/stub riskleri (P0):** `EXT_NORM_RE` non-greedy erken kesme nedeniyle `703 sayılı KHK`'yı `KANUN:703`, `3056 sayılı Kanun`'u `KHK:3056` olarak yanlış tipliyor; Adım 3'te `INLINE_ANNOTATION_RE` asıl hukuk metnini (`(Ekonometrici)`, `(ek gösterge dahil)`) `clean_texts`'ten silip sahte değişiklik olayı üretirken, sıra-öncelikli mülga/iptal etiketlerini (`(Son fıkra Mülga: ...)`) tamamen kaçırıyor.
- **Sınıflandırma ve kapsam boşlukları (P0–P1):** Adım 3'te `"ibaresi"` kontrolü `"eklenmiştir"` önüne konduğu için 170 saf ekleme dipnotu `DEGISIKLIK` (`AMENDED_BY`) olmuş; `amendment_table` dikey birleştirilmiş 61 satırda `degistiren_norm_id=null` kalmış; Adım 4a `/A` ekli maddeleri (16 kaçan), `(B)` fıkralarını (82), `(1) numaralı` bentleri (40) ve 3+ kanun listelerini (8 kayıp kanun) yakalayamıyor.
- **Manuel denetim açığı (P1):** `ip1_manual_audit_citations.csv` (50 satır) ve `ip1_manual_audit_maddes.csv` (30 satır) dosyalarında insan değerlendirme sütunları tamamen boştur (`0/50` ve `0/30`); çekirdek örneklemde bile 4a kaynaklı hedef hataları son grafa taşınmıştır.

## Bulgular

### [P0] `REL_ORD_FIKRA_RE` başka maddelerin fıkralarını kaynak maddeye (`cur_madde_id`) kaçırıyor
- Konum: [src/step4a_citations.py:161-165](../../src/step4a_citations.py#L161-L165), [src/step4a_citations.py:700-717](../../src/step4a_citations.py#L700-L717)
- Kanıt: `SINGLE_MADDE_RE` tek fıkrayı tükettiği için çoklu fıkra (`beşinci ve altıncı fıkralarının`) veya arada `mülga` bulunan ifadelerde (`30 uncu maddesinin mülga birinci fıkrası`) kalan fıkra ifadesi `occupied_article_spans` dışında kalıyor ve `REL_ORD_FIKRA_RE` tarafından `explicit_madde_id=cur_madde_id` ile kaynak maddeye bağlanıyor. 133 `relative_ord_fikra` atfından **20'si** bu hataya düşmüş:
  - `ATIF:KANUN:657:163`, `164` (`EK_MADDE:44:FIKRA:3`): `"ek 41 inci maddenin ikinci, üçüncü ve dördüncü fıkraları ile ... beşinci fıkrasında"` → `KANUN:657:EK_MADDE:44:FIKRA:4` ve `FIKRA:5` (`RESOLVED`, güven 0.95).
  - `ATIF:KANUN:657:468`, `473` (`GECICI_MADDE:48:FIKRA:1:BENT:7,11`): `"3289 sayılı Kanunun 30 uncu maddesinin mülga birinci fıkrası"` → `KANUN:657:GECICI_MADDE:48:FIKRA:1`.
  - `ATIF:KANUN:4749:64, 78, 83, 87, 91, 95, 109, 140` (8 ayrı madde): `"14 üncü maddenin beşinci ve altıncı fıkralarının"` → kaynak maddenin kendisine (`PARTIAL_MADDE_FALLBACK`).
  - `ATIF:KANUN:4734:25`, `186`; `ATIF:KANUN:4735:67`; `ATIF:KANUN:657:144`, `229`.
- Etki: Graf üzerinde yüksek güvenli (`0.95`) yanlış `REFERS_TO`/`TRANSITIONAL_FOR` kenarları oluşuyor; multi-hop GraphRAG ve QA üretimi yanlış fıkraları delil olarak alıyor.
- Onerilen duzeltme: `SINGLE_MADDE_RE`'ye opsiyonel `mülga\s+` ve çoklu fıkra listesi (`(?:birinci|...)(?:\s*,\s*...)*\s*(?:ve|ile)\s+(?:...)`) desteği ekleyin; `REL_ORD_FIKRA_RE` için ise eşleşme öncesindeki 120 karakterde `bu/aynı madde` sıfırlaması olmadan başka bir madde referansı varsa `explicit_madde_id=cur_madde_id` kullanmak yerine o maddeye bağlayın veya atlayın.
- Duzeltme eforu: M

### [P0] `active_norm_at` bağlam sızıntısı ve tanınmayan dış normların iç norma sessiz bağlanması
- Konum: [src/step4a_citations.py:531-542](../../src/step4a_citations.py#L531-L542), [src/step4a_citations.py:606-652](../../src/step4a_citations.py#L606-L652)
- Kanıt: İki yönlü sessiz yanlış hedef üretimi doğrulandı:
  1. **Dış norm sızıntısı:** Cümle başında geçen bir dış norm, `"bu Kanunun"` reseti gelmedikçe cümle sonundaki iç maddeleri kendine bağlıyor:
     - `ATIF:KANUN:657:174`, `457`, `486`, `488`, `490`: `657` içindeki `"48 inci maddede belirtilen genel şartlar"` atıfları sırasıyla **`KANUN:4924:MADDE:48`**, **`KANUN:5393:MADDE:48`** (2 kez), **`KANUN:5258:MADDE:48`** ve **`KANUN:6172:MADDE:48`** (var olmayan dış stub maddeleri) olarak üretilmiş.
     - `ATIF:KANUN:4734:184`, `185`: `"2985 sayılı Toplu Konut Kanunu kapsamındaki projelerde, 5 inci maddenin ..., 62 nci maddenin ..."` → `4734` yerine **`KANUN:2985:MADDE:5`** ve **`KANUN:2985:MADDE:62`**.
     - `ATIF:KANUN:657:281`, `282`: `"1309 ve 1310 sayılı kanunlarda yazılı ... ek geçici 12 ve 13 üncü maddelerde"` → **`KANUN:1309:EK_GECICI_MADDE:12,13`** (ek olarak `MULTI_NORM_RE` ikilisinde katı `e > best_end` koşulu yüzünden `1310` yalnız norm düzeyinde kalmış).
  2. **Tanınmayan dış norm → `source_norm_id` düşüşü:** Numarasız veya `EXT_NORM_RE` dışı kalan bir dış mevzuat adından hemen sonra madde geldiğinde `active_norm_at` `source_norm_id` döndürüyor ve madde numarası kaynak kanunda mevcutsa `RESOLVED (0.95)` veriyor:
     - `ATIF:KANUN:657:520..527` (8 kenar, `523` `ip1_manual_audit_citations.csv` #15'te de yer alıyor): `"Toprak ve Tarım Reformu Kanununun 189, 191, 192, 193, 195, 197, 199 ve 200 üncü maddeleri"` → **`KANUN:657:MADDE:189..200`**.
     - `ATIF:KANUN:4749:110`: 16 kelimelik `4603 sayılı ... Kanunun geçici 3 üncü maddesi` → **`KANUN:4749:GECICI_MADDE:3`**.
     - `ATIF:KANUN:2920:36`: `"Şikago Sözleşmesi 3 üncü maddesi"` → **`KANUN:2920:MADDE:3`**.
     - `ATIF:KANUN:657:56`: `"Aynı kanunun 4 üncü maddesi"` → **`KANUN:657:MADDE:4`**; `ATIF:KANUN:657:380` (`ISLENEMEYEN:KHK_306`): `"bu Kanun Hükmünde Kararnamenin 6 ncı maddesi"` → **`KANUN:657:MADDE:6`**.
- Etki: Gerçekte dış kanuna ait maddeler kaynak kanunun ilgisiz maddelerine `RESOLVED (0.95)` olarak bağlanıyor; var olmayan dış stub maddeleri (`5258:MADDE:48`, `6172:MADDE:48`) üretiliyor.
- Onerilen duzeltme: (1) Dış norm bağlamını yalnız tamlayan ekli (`Kanunun(un)`, `KHK'nin`, `Kararnamenin`) ve maddeye belirli mesafede/arada yan cümle fiili (`kapsamındaki`, `çalışmakta olan`, `uyarınca`, `çerçevesinde`) bulunmayan referanslarla sınırlayın. (2) Eşleşmeden hemen önce (`<40` karakter) `bu` olmadan `Kanun\w*|Sözleşme\w*|Yönetmeliğ\w*|Tüzüğ\w*` veya `Aynı kanun` varsa `source_norm_id`'ye düşmek yerine `UNRESOLVED` + `needs_llm_review=True` işaretleyin.
- Duzeltme eforu: M

### [P0] `EXT_NORM_RE` erken kesme nedeniyle KHK/Kanun türü karışımı ve uzun/noktalamalı kanun adlarının kaçırılması
- Konum: [src/step4a_citations.py:114-120](../../src/step4a_citations.py#L114-L120), [data/step4a_stub_norms.json](../../data/step4a_stub_norms.json)
- Kanıt:
  1. `{0,14}?` tembel (non-greedy) eşleşmesi, başlık içinde `"Bazı Kanun ve Kanun Hükmünde Kararnamelerde ..."` veya `"... Kanun Hükmünde Kararnamenin Değiştirilerek Kabulü Hakkında Kanun"` geçtiğinde ilk anahtar kelimede duruyor:
     - **703 sayılı KHK** → `ATIF:KANUN:657:227,228`'de `"703 sayılı ... Bazı Kanun"`da kesilip **`KANUN:703`** olarak kaydedilmiş; `step4a_stub_norms.json`'da hem `KANUN:703` hem `KHK:703` oluşmuş.
     - **3056 sayılı Kanun** → `ATIF:KANUN:657:435`'te `"... Kanun Hükmünde Kararnamenin"`de kesilip **`KHK:3056`** olmuş; `step4a_stub_norms.json`'da hem `KANUN:3056` hem `KHK:3056` var.
     - `KANUN:4924` (`ad_observed`) `"Bazı Kanun"`da kesilmiş; `KANUN:440` (`"440 sayılı ve 12 Mayıs 1964 gün ve 468 sayılı Kanunlar"`) `468`'i yutmuş.
  2. Karakter sınıfı `[A-ZÇĞİÖŞÜa-zçğıöşüâîû0-9,/\-]` kesme işareti (`'`, `’`) ve `;` içermediği, kelime sınırı da 14 olduğu için **7 gerçek dış/iç kanun referansı** kaçırılmış: `984`, `3533`, `4603`, `244` (eski uzun ad), `3763` (`Türkiye'de` kesme işareti!), `5201` (15 kelime), `642` (18 kelime).
- Etki: Aynı mevzuat için iki ayrı stub düğümü (`KANUN:703` + `KHK:703`, `KANUN:3056` + `KHK:3056`) oluşarak grafı bölüyor; kaçırılan `4603` gibi uzun kanunların maddeleri yanlışlıkla kaynak kanuna bağlanıyor.
- Onerilen duzeltme: `EXT_NORM_RE`'de ara kelime karakter sınıfına `['’;\.]` ekleyip kelime üst sınırını `{0,28}?` yapın; eşleşme sonunda `ve\s+Kanun\s+Hükmünde\s+Kararname...` veya `Değiştirilerek\s+Kabulü\s+Hakkında\s+Kanun\w*` devam ediyorsa son norm türünü esas alacak açgözlü kuyruk ekleyin:
  ```python
  r"(?:(?:[A-ZÇĞİÖŞÜa-zçğıöşüâîû0-9,/;.'’\-]+\s+){0,28}?)"
  r"(Cumhurbaşkanlığı\s+Kararname\w*|Kanun\s+Hükmünde\s+Kararname\w*|KHK(?:['’]\w+)?|Kanun\w*)"
  r"(?:\s+(?:ve\s+Kanun\s+Hükmünde\s+Kararname\w*|Hakkında|Değiştirilerek|Kabulü|İle|Dair|Yapılması\w*|Değişiklik\w*|\w+){0,12}\s+"
  r"(Cumhurbaşkanlığı\s+Kararname\w*|Kanun\s+Hükmünde\s+Kararname\w*|Kanun\w*))?"
  ```
- Duzeltme eforu: M

### [P0] `INLINE_ANNOTATION_RE` asıl hukuk metnini silip sahte değişiklik üretiyor ve sıra-öncelikli mülga/iptal etiketlerini kaçırıyor
- Konum: [src/step3_amendments.py:51-61](../../src/step3_amendments.py#L51-L61), [src/step3_amendments.py:326-332](../../src/step3_amendments.py#L326-L332)
- Kanıt:
  1. **Yanlış pozitif + metin bozulması:** `Ek` sonrası kelime sınırı (`\b`) ve ayırıcı (`[:\-–]`) zorunlu olmadığı için normal hukuk metnindeki parantezler değişiklik etiketi sanılıp **8 sahte `inline` olayı** üretilmiş ve ilgili metin `clean_texts`'ten silinmiştir:
     - `DEG:KANUN:657:INLINE:424` (`MADDE:36:FIKRA:32`): `"(Ekonometrici)"` → `DEGISIKLIK` olayı ve `clean_texts`'te `"(Ekonometrici)"` silinmiş.
     - `DEG:KANUN:657:INLINE:447, 478, 488, 527, 528, 546, 562` (7 olay): `"(Ek gösterge dahil)"` / `"(ek gösterge dâhil)"` → sahte `EKLEME` olayları ve `clean_texts`'te `"... kadronun aylık (Ek gösterge dahil) ve diğer..."` cümlesi `"aylık ve diğer"` şeklinde bozulmuş.
     - `DEG:KANUN:657:INLINE:410` (`MADDE:28:FIKRA:1`): iç içe parantez yüzünden `raw_text='(…'`, `DEGISIKLIK`.
  2. **Yanlış negatif (kaçan mülga/iptal izleme):** Yalnız `Mülga ...` ve `Birinci fıkra ... iptal` desteklendiği için sıra sözcüğüyle başlayan **7 benzersiz mülga/iptal fıkra etiketi (madde+fıkra `clean_texts`'te 14 eşleşme)** tamamen kaçırılmış ve `clean_texts`'te kalmış: `KANUN:2886:MADDE:15:FIKRA:3` (`(Son fıkra Mülga: 2/3/1984 - 2990/5 md.)`), `KANUN:6136:MADDE:2:FIKRA:7,9`, `KANUN:6136:MADDE:10:FIKRA:6`, `KANUN:657:MADDE:59:FIKRA:3`, `EK_MADDE:26:FIKRA:3`, `ISLENEMEYEN:KHK_2:GECICI_MADDE:2:FIKRA:3` (`(Üçüncü fıkra İptal: ...)`).
  3. Noktalı virgül bölücü (`COMPOUND_SPLIT_RE`) `Aynen kabul; 15/5/1975 - 1897/1 md.` (`INLINE:71/72`, `136/137`) ve `Mülga; 15/5/1975 - 1897/2 md.` (`INLINE:331/332`) ifadelerini ikiye bölüp ilk olayı `degistiren_norm_id=null`, ikinci olayı yanlış `DEGISIKLIK` yapmış.
- Etki: `clean_texts` (ve dolayısıyla Adım 4a/4b/LLM girişleri) hukuken anlam değiştiren `"Ek gösterge dahil"` ibaresini kaybediyor; mülga/iptal fıkralar için `REPEALED_BY`/`ANNULLED_BY` kenarları üretilemiyor.
- Onerilen duzeltme: `INLINE_ANNOTATION_RE`'de `Ek\b` sonrası zorunlu ayırıcı (`\s*[:\-–]`) veya `(?:fıkra|cümle|bent|ibare|madde|paragraf)\s*[:\-–]` arayın; ayrıca başa `(?:(?:Birinci|İkinci|...|Son)(?:\s+ve\s+\w+)?\s+(?:fıkra\w*|cümle\w*|bent\w*)\s+)?` önekini ekleyip parantez içinde en az bir tarih/kanun/KHK/AYM/md. göstergesi doğrulayın.
- Duzeltme eforu: S

### [P0] `classify_action` dipnotlarda 170 saf ekleme (`"ibaresi ... eklenmiştir"`) olayını `DEGISIKLIK` olarak yanlış sınıflandırıyor
- Konum: [src/step3_amendments.py:115-124](../../src/step3_amendments.py#L115-L124)
- Kanıt: 120. satırdaki `if "değiştirilmiştir" in low or "şeklinde değiştiril" in low or "ibaresi" in low:` dalı, 122. satırdaki `if "eklenmiştir" in low or "ilave edil" in low:` dalından önce çalışıyor. Türkçe mevzuat dipnotlarında ekleme ifadeleri neredeyse her zaman `"… ibaresi eklenmiştir"` biçimindedir. Gerçek veride içinde `"değiştiril"` geçmeyen **170 saf `"ibaresi ... eklenmiştir"` dipnotu** (ör. `DEG:KANUN:2886:FN:41,42,50,51`, `DEG:KANUN:2920:FN:53`: `"... 'sivil' ibaresi eklenmiştir"`) `EKLEME`/`ADDED_BY` yerine `DEGISIKLIK`/`AMENDED_BY` olarak etiketlenmiş (ek olarak 39 karma dipnot mevcut).
- Etki: Graf kenar dağılımında `ADDED_BY` vs `AMENDED_BY` istatistikleri ve zamansal değişiklik sorguları ciddi biçimde çarpılıyor (toplam 746 dipnotun %22,8'i yanlış işlem türünde).
- Onerilen duzeltme: 120. satırdan çıplak `"ibaresi" in low` şartını çıkarıp 122. satırın (`eklenmiştir`/`ilave edil`) arkasına, yalnızca `değiştiril` kontrolünden sonra son çare olarak yerleştirin:
  ```python
  if "değiştirilmiştir" in low or "şeklinde değiştiril" in low:
      return "DEGISIKLIK", "AMENDED_BY"
  if "eklenmiştir" in low or "ilave edil" in low:
      return "EKLEME", "ADDED_BY"
  if "ibaresi" in low:
      return "DEGISIKLIK", "AMENDED_BY"
  ```
- Duzeltme eforu: S

### [P0] `parse_amending_instrument` tırnak içindeki `"Anayasa Mahkemesi"` ibaresini AYM iptal kararı sanıyor
- Konum: [src/step3_amendments.py:141-155](../../src/step3_amendments.py#L141-L155)
- Kanıt: `if aym_m or "anayasa mahkeme" in tr_lower(text):` kontrolü diğer tüm mevzuat kalıplarından önce döndüğü için, değiştirilen metnin kendisi `"Anayasa Mahkemesi"` içerdiğinde asıl değiştiren kanun/KHK tamamen atılıyor:
  - `DEG:KANUN:657:FN:739`: `"30/3/2011 tarihli ve 6216 sayılı Kanunun 75 inci maddesiyle, ... 'Anayasa Mahkemesi Basın Müşavirliğine,' ibaresi eklenmiştir."` → `degistiren_tur="AYM"`, `degistiren_norm_id=null` (`KANUN:6216` kaybolmuş).
  - `DEG:KANUN:657:FN:740`: `"2/7/2018 tarihli ve 702 sayılı KHK'nin 9 uncu maddesiyle, ... 'Anayasa Mahkemesi Basın Müşavirliğine,' ibaresinden sonra..."` → `degistiren_tur="AYM"`, `degistiren_norm_id=null` (`KHK:702` kaybolmuş).
  - Ayrıca `FN:688, 817, 957` de E./K. olmadan `AYM` olarak düşmüş ve içlerindeki `613/616/4636` referansları çözümlenmemiş.
- Etki: Değişiklik kaynağı yanlış türe (`AYM`) atanıyor ve `degistiren_norm_id` boş kalarak `AMENDED_BY`/`ADDED_BY` graf kenarları kopuyor.
- Onerilen duzeltme: `"anayasa mahkeme"` kontrolünü yalnızca `aym_m` eşleştiğinde veya metinde `anayasa mahkeme\w*(?:nce|sinin|si\s+karar)` + `iptal` birlikte geçip (tırnak içi temizlendikten sonra) daha önce başka bir `sayılı Kanun/KHK/CBK` ile değişiklik eylemi kurulmadığında tetikleyin.
- Duzeltme eforu: S

### [P1] `amendment_table` dikey birleştirilmiş boş `col0` satırları üst satırdan doldurulmuyor (61 `UNKNOWN` olay)
- Konum: [src/step3_amendments.py:522-542](../../src/step3_amendments.py#L522-L542)
- Kanıt: PDF'lerde tek bir değiştiren kanunun farklı yürürlük tarihleri için birden fazla tablo satırı bulunduğunda `col0` alt satırlarda boş gelir. Kod `last_inst` taşımadığı için **63 çözümsüz tablo olayının 61'i** boş `col0` kaynaklıdır (ör. `DEG:KANUN:4734:TBL:328, 330, 347, 348, 366, 367, 368, 370, 383, 385, 389, 411`, `DEG:KANUN:4749:TBL:210, 213, 222`). Ek olarak 537–538. satırlarda `inst["tarih"] is None` iken `yururluk_tarihi` `tarih` alanına kopyalanıyor; oysa diğer kanallarda `tarih` kanunun kabul/karar tarihini tutar (yürürlük tarihi değil).
- Etki: Tablo kanalındaki 636 olayın yaklaşık %10'unda değiştiren mevzuat kimliği kayboluyor; kabul tarihi ile yürürlük tarihi aynı alanda karışıyor.
- Onerilen duzeltme: Tablo (ve aynı normdaki ardışık devam tabloları) boyunca `last_col0_inst` saklayıp `not col0` olduğunda üst satırdaki değiştiren kimliğini miras alın; `tarih` alanına `yururluk_tarihi` yazmak yerine ikisini ayrı tutun.
- Duzeltme eforu: S

### [P1] `SINGLE_MADDE_RE` ve `MULTI_NORM_RE` önemli Türkçe mevzuat atıf kalıplarını kaçırıyor
- Konum: [src/step4a_citations.py:108-111](../../src/step4a_citations.py#L108-L111), [src/step4a_citations.py:145-152](../../src/step4a_citations.py#L145-L152)
- Kanıt:
  1. **Sıra eksiz `/A` maddeleri:** `SINGLE_MADDE_RE` 147. satırda sayıdan sonra zorunlu `inci/ıncı/nci/...` veya `.` aradığı için `45/A maddesi`, `7/A maddesi`, `8/A maddesi`, `10/A maddesi`, `11/A maddesi`, `36/A maddesi` gibi **16 düğüm geçişi** (8 benzersiz fıkra/bent geçişi; `ip1_manual_audit_citations.csv` #1 `ATIF:KANUN:657:483` dahil) kaçırılıp norm düzeyine düşüyor.
  2. **Harfli fıkra / numaralı bent / çoklu bent:** Yürürlükteki temiz metinlerde **82** `"maddesinin (B) fıkrası"` benzeri harfli fıkra (ör. `ip1_manual_audit_citations.csv` #20 `ATIF:KANUN:657:431`) ve **40** `"(1) numaralı bendi"` referansı fıkra/bent düzeyine inemeyip madde düzeyinde kalıyor; `"21 inci maddenin (b) ve (c) bentleri"` (#18 `ATIF:KANUN:4734:34`) bentleri hiç yakalamıyor.
  3. **3+ kanun listesi:** `MULTI_NORM_RE` yalnız 2 kanunu (`\d{3,4} ve \d{3,4}`) yakaladığı için `KANUN:6136:MADDE:11:FIKRA:4:BENT:C`'de `6768`, `KANUN:657:EK_GECICI_MADDE:2:FIKRA:1:BENT:C_3`'te **`7163, 1323, 1134, 4273, 4454, 4489, 5442`** (toplam 8 dış kanun) sessizce düşüyor.
- Etki: Özellikle `657` ve `4749`'da madde/fıkra/bent çözünürlüğü düşüyor ve çoklu kanun atıflarında dış kenarlar kayboluyor.
- Onerilen duzeltme: `SINGLE_MADDE_RE`'de `/[A-Z]` sonrasında sıra ekini opsiyonel yapın (`(?:/[A-ZÇĞİÖŞÜ]\s*(?:['’]?(?:inci|...))?|\s*(?:['’]?(?:inci|...)|\.))`), `(?:numaralı\s+)?` bent ve `\([A-Z]\)\s*fıkra` desenlerini ekleyin; `MULTI_NORM_RE`'yi `(?:(?:\d{1,4}\s*,\s*)+\d{1,4}|\d{1,4})\s+ve\s+\d{1,4}` şeklinde genelleştirin.
- Duzeltme eforu: M

### [P1] `resolve_footnote_target` Türkçe ünsüz yumuşamasını (`bu bende`) kaçırıyor — `KANUN:657`'de 81 `norm_fallback`
- Konum: [src/step3_amendments.py:389-399](../../src/step3_amendments.py#L389-L399)
- Kanıt: `KANUN:657`'de 356 dipnottan **81'i** (`%22,8`) `norm_fallback` olmuş (diğer 15 mevzuatın toplamı yalnız 8). İncelemede bu 81 dipnotun tamamında `label` Adım 2 `fn_refs`'te bulunmuyor (`s2_cnt=0`), ancak birçoğunun bulunduğu sayfada tek bir madde (`maddes_on_pg=1`, ör. sayfa 24–25'te `MADDE:36`) var ve metin `"bu bende …"` (`fn_lbl=83, 96`) veya `"Bu hükme …"` (`fn_lbl=36`) diyor. 395. satırdaki `r"\bbu\s+(?:madde|fıkra|bent|alt\s+bent|tanım)"` kalıbı `bent → bende/bendin` yumuşamasını eşlemediği için 5. adım tetiklenmiyor.
- Etki: `KANUN:657` madde/fıkra düzeyindeki değişiklik geçmişi düğüm yerine üst `KANUN:657` normuna yığılıyor.
- Onerilen duzeltme: 395. satırı `r"\bbu\s+(?:madde|fıkra|ben[td]|alt\s+ben[td]|tanım|hük[ü]?m|hükme|sınıf|cetvel)"` olarak genişletin; ayrıca `"bu bölüm başlığı"` dipnotları (`kanun_4734` fn 57, `kanun_4749` fn 18, 24) için sayfadaki `bolums` katmanını da eşleştirin.
- Duzeltme eforu: S

### [P1] `register_stub` sayım tutarsızlığı ve cümle bazlı `emitted_keys` nedeniyle mükerrer kenarlar
- Konum: [src/step4a_citations.py:425-439](../../src/step4a_citations.py#L425-L439), [src/step4a_citations.py:546](../../src/step4a_citations.py#L546), [src/step4a_citations.py:607-663](../../src/step4a_citations.py#L607-L663)
- Kanıt:
  1. `register_stub`, `emitted_keys` tekilleştirmesinden önce ve `RANGE_MADDE_RE` / `MULTI_MADDE_RE` döngülerinin **dışında** (tek kez) çağrılıyor. Sonuçta `data/step4a_stub_norms.json`'daki **19 stub normun** `citation_count` değeri `step4a_citations/*.json` içindeki gerçek atıf sayısıyla uyuşmuyor (ör. `ANAYASA:1982`: kayıt=15 vs gerçek=13; `KHK:190`: 11 vs 8; `KANUN:4721`: 9 vs 13; `KANUN:5188`: 3 vs 4).
  2. `emitted_keys: set[tuple[str, str]]` cümle döngüsü içinde (`546. satır`) sıfırlandığı için aynı düğümün farklı cümlelerinde aynı hedefe yapılan atıflar **17 çiftte mükerrer kenar** (17 fazladan kayıt) üretmiş (ör. `KANUN:3238:MADDE:13:FIKRA:2 → KANUN:3065` x2, `KANUN:4749:GECICI_MADDE:12:FIKRA:1 → KANUN:5018` x2).
- Etki: Dış hidrasyon önceliklendirmesinde kullanılan `citation_count` metrikleri hatalı; aynı düğüm çifti için çoklu atıf kaydı oluşuyor.
- Onerilen duzeltme: `emitted_keys`'i düğüm döngüsünün (482. satır) hemen içine taşıyın; `register_stub` çağrısını ise yalnızca `add_citation` fiilen kayıt eklediğinde yapın.
- Duzeltme eforu: S

### [P1] `ip1_manual_audit_*.csv` manuel doğrulama sütunları tamamen boş ve 4a hataları çekirdek örnekleme taşınmış
- Konum: [data/ip1_manual_audit_citations.csv:1-51](../../data/ip1_manual_audit_citations.csv#L1-L51), [data/ip1_manual_audit_maddes.csv:1-31](../../data/ip1_manual_audit_maddes.csv#L1-L31)
- Kanıt:
  - `ip1_manual_audit_citations.csv` (50 satır: 22 `core`, 16 `regulation`, 12 `external_hydrated`) dosyasında `hedef_dogru_mu`, `tur_dogru_mu`, `not` sütunları **0/50** dolu; `ip1_manual_audit_maddes.csv` (30 satır) dosyasında `insan_karari`, `not` sütunları **0/30** dolu.
  - 22 `core` satırından 3'ü Adım 4b/hidrasyon sonrası değişmiş (`ATIF:KANUN:3238:17` `YOLLAMA→YAPTIRIM`, `ATIF:KANUN:5018:19` `UNRESOLVED→GENERAL_NON_SPECIFIC`, `ATIF:KANUN:6136:12` `RESOLVED_STUB→RESOLVED_HYDRATED`), ancak Adım 4a'nın kendi ürettiği şu hatalar **doğrudan denetim CSV'sine ve nihai grafa sızmış**:
    - Satır #15 (`ATIF:KANUN:657:523`): `Toprak ve Tarım Reformu Kanunu` → `657 Md.193` (yanlış kanun!).
    - Satır #1 (`ATIF:KANUN:657:483`): `KHK:663 ... 45/A maddesi` → yalnız `KHK:663` (madde kayıp).
    - Satır #17 (`ATIF:KANUN:657:195`): `cumle` alanında `raw_match` (`190 sayılı ...`) kesildiği için görünmüyor.
    - Satır #18 (`ATIF:KANUN:4734:34`) ve #20 (`ATIF:KANUN:657:431`): `(b) ve (c) bentlerine` ve `(B) fıkrası` eksik.
- Etki: Manuel denetim şablonları oluşturulmuş ancak doldurulmamış; Adım 4a'da `RESOLVED` işaretlenen yanlış kenarlar Adım 4b inceleme kuyruğuna hiç girmediği için son grafa sessizce geçmiş.
- Onerilen duzeltme: Yukarıdaki P0/P1 düzeltmeleri uygulandıktan sonra örneklemi yeniden üretip insan denetim sütunlarını doldurun; denetim scriptinin `raw_match` merkezli cümle bağlamı yazmasını sağlayın.
- Duzeltme eforu: M

### [P2] `context_sentence` kör `sentence[:350]` kesmesi 104/1389 atıfta eşleşen ifadeyi düşürüyor
- Konum: [src/step4a_citations.py:478](../../src/step4a_citations.py#L478)
- Kanıt: `add_citation` cümleyi baştan 350 karakterle kesiyor (`sentence[:350]`). Gerçek veride **104/1389 atıfta (%7,5)** — bunların **5'i `needs_llm_review=True` kuyruğunda** — `raw_match` dizgesi `context_sentence` içinde hiç geçmiyor (ör. `ATIF:KANUN:657:195`).
- Etki: Adım 4b LLM çözümleyicisi ve insan denetçi, uzun cümlelerde atfın geçtiği kısmı göremeden karar vermek zorunda kalıyor.
- Onerilen duzeltme: `add_citation`'a `span_start, span_end` geçip eşleşme etrafında 350 karakterlik merkezli pencere (`start = max(0, span_start - 150); end = min(len(sentence), span_end + 150)`) üretin.
- Duzeltme eforu: S

### [P2] `classify_citation_type`, `build_alias_patterns` ve `SENT_SPLIT_RE` kural eksikleri
- Konum: [src/step4a_citations.py:191-193](../../src/step4a_citations.py#L191-L193), [src/step4a_citations.py:203-230](../../src/step4a_citations.py#L203-L230), [src/step4a_citations.py:286-306](../../src/step4a_citations.py#L286-L306)
- Kanıt:
  - `classify_citation_type` 297. satırda `ceza(?:lar[ıi]|sı)?` yalın çoğul **`cezalar`** kelimesini eşlemediği için `ATIF:KANUN:3238:17` (`"Bu suçlara Türk Ceza Kanunundaki cezalar uygulanır"`) `YAPTIRIM` yerine `YOLLAMA` olmuş (Adım 4b'de düzeltilmek zorunda kalmış). 287. satır `"hükümleri saklıdır"` ifadesini (`ATIF:KANUN:657:523`) `ISTISNA` olarak yakalamıyor.
  - `build_alias_patterns` `step1_norms.json` içindeki hazır `aliases` listesini hiç okumuyor ve `re.escape(ad)` kullandığı için şapkalı/şapkasız farklarda (`Kamu Mali Yönetimi` vs `Kamu Malî Yönetimi` — `KANUN:4749:GECICI_MADDE:15`) eşleşme kırılganlaşıyor.
  - `SENT_SPLIT_RE` kısaltma listesinde `A.Ş.` ve `M.İ.T.` olmadığı için `KANUN:4749:GECICI_MADDE:23:FIKRA:1`, `GECICI_MADDE:28:FIKRA:4` ve `KANUN:657:MADDE:152:FIKRA:25:BENT:M` cümle ortasından bölünüyor.
- Etki: Kural tabanlı sınıflandırma isabeti düşüyor, Adım 4b LLM yükü gereksiz artıyor ve `A.Ş.` içeren cümlelerde norm bağlamı yarım kalıyor.
- Onerilen duzeltme: 297. satırı `ceza(?:lar[ıi]?|sı)?` yapın, 287. satıra `hükümleri\s+saklıdır` ekleyin; `build_alias_patterns` içinde `n.get("aliases", [])` ve `[iî]`/`[aâ]` normalizasyonu kullanın; `SENT_SPLIT_RE`'ye `(?<!A\.Ş)(?<!M\.İ\.T)(?<!Ltd)` negatif geri-bakış ekleyin.
- Duzeltme eforu: S

### [P2] Doğrulama betiklerinin kör noktaları, `last_fikra_by_madde` mülga riski ve `resolve_footnote_target` `O(F×N)` taraması
- Konum: [src/verify_step3.py:15-78](../../src/verify_step3.py#L15-L78), [src/verify_step4a.py:16-98](../../src/verify_step4a.py#L16-L98), [src/step4a_citations.py:818-819](../../src/step4a_citations.py#L818-L819), [src/step3_amendments.py:354-393](../../src/step3_amendments.py#L354-L393)
- Kanıt:
  - `verify_step3.py` yalnız `valid_ids` ve `broken_aym` kontrolü yapıyor; `clean_texts` bozulmasını, çözümsüz `UNKNOWN` olay sayısını (94) veya Adım 2 `MULGA/IPTAL` ↔ Adım 3 `ILGA/IPTAL` tutarsızlığını (37 düğüm) denetlemiyor.
  - `verify_step4a.py` stub `citation_count` tutarlılığını (19 sapma), mükerrer `(source_node_id, target_id)` çiftlerini (17) ve aynı numaralı `KANUN:X`/`KHK:X` stub çakışmalarını (`703`, `3056`) denetlemiyor.
  - `last_fikra_by_madde` (`step4a_citations.py:818-819`) `durum == "YURURLUKTE"` filtresi uygulamıyor; 19 maddenin son fıkrası `MULGA`/`IPTAL` (mevcut 8 `"son fıkra"` atfı bu 19 maddeye denk gelmediği için şimdilik etki 0, ancak potansiyel hata).
  - `resolve_footnote_target` her dipnot için (`F=746`) tüm düğümleri (`N=5.470`) sayfa indeksi olmadan en fazla 21 geçişte tarıyor (`O(F×N)`), 373. satırda da her düğümde metin birleştirip regex çalıştırıyor.
- Etki: Yukarıdaki P0/P1 veri hataları otomatik doğrulama kapısından `[OK]` ile sessizce geçiyor; büyük korpuslarda Adım 3 dipnot eşleştirme süresi karesel büyür.
- Onerilen duzeltme: `verify_step3.py` ve `verify_step4a.py`'ye stub sayım eşitliği, mükerrer kenar, aynı numaralı `KANUN`/`KHK` çakışması ve `clean_texts` artık etiket assertion'ları ekleyin; `last_fikra_by_madde`'yi yürürlükteki fıkralarla sınırlayın; Adım 3'te sayfa→düğüm indeksi kurun.
- Duzeltme eforu: S

### [P3] Kullanılmayan `import sys` bildirimleri ve OCR/boşluk kaynaklı birkaç çözülmemiş mevzuat
- Konum: [src/step3_amendments.py:21](../../src/step3_amendments.py#L21), [src/step3_amendments.py:81](../../src/step3_amendments.py#L81), [src/step3_amendments.py:86](../../src/step3_amendments.py#L86), [src/step4a_citations.py:29](../../src/step4a_citations.py#L29)
- Kanıt: `import sys` hem `step3_amendments.py:21` hem `step4a_citations.py:29`'da hiç kullanılmıyor. Ayrıca `KANUN_LONG_RE` (`\s+`) nedeniyle `kanun_4749`'da `"5787sayılı kanunun"` içeren 5 dipnot `UNKNOWN` kalmış; `kanun_6136`'da `"12/5/l988 - 3448/2 md."` (`l988`) ve `kanun_657`'de `"KHK-l2"` OCR `l→1` hatası nedeniyle çözülememiş.
- Etki: Kozmetik kod kalıntısı ve 7 izole değişiklik olayında eksik `degistiren_norm_id`.
- Onerilen duzeltme: Kullanılmayan `import sys` satırlarını silin; `KANUN_LONG_RE`'de `\s*sayılı` kullanın.
- Duzeltme eforu: S

## Doğrulanan Sağlam Noktalar
- **Doğrulama betikleri geçerli düğüm ve öz-döngü bütünlüğünü koruyor:** `verify_step3.py` (2.880 olayda 0 geçersiz hedef, 0 bölünmüş AYM `E./K.`) ve `verify_step4a.py` (1.389 atıfta 0 geçersiz kaynak/hedef, 0 öz-döngü, 0 gerçek-stub çakışması; `CBK:7` ve `KANUN:5202` altın örnekleri geçiyor) çalıştırılarak teyit edildi.
- **Bitişik dipnot üst simgesi ayrıştırması (`glued`/`merged`):** `split_sequential_fn_digits` ve `glued` katmanı (85 `glued` + 16 `merged` eşleşme) `1819`, `202122`, `242526`, `6263` gibi bitişik PDF üst simgelerini doğru maddelere bağlayarak `KANUN:657` dışındaki 15 mevzuatta %97,9 (382/390) özgül dipnot eşleşme oranı sağlıyor; `1920` örneğinde dahi (`KANUN:4749:MADDE:7` başlığı `"Dış borçlanma1920"`) yıl değil gerçek 19 ve 20 numaralı dipnotlar eşleşmiş.
- **Taşınabilir yollar ve deterministik çıktı:** Tüm dosya yolları `Path(__file__).resolve().parent.parent` ile göreli kurulmuş, gizli anahtar/ağ çağrısı yok, tüm listeler (`unique_amenders`, `cited_by_norms`, `stubs_list`) deterministik sıralanıyor.
- **Tablo başlık tekrarları güvenli filtrelenmiş:** 42 değişiklik tablosunun tamamında 0. satır gerçek başlık olup yanlışlıkla veri satırı düşürülmediği (`table_row0_nonheader=0`) doğrulandı.
- **Fıkra–bent metin çakışması yok:** Adım 2'de bent metinleri üst fıkra metninde tekrarlanmadığı (`b_in_f_overlap=0`) için Kanal A ve Adım 4a'da fıkra+bent katmanları arasında metin kaynaklı çift sayım oluşmuyor.

## Çapraz-Notlar
- **Adım 0 / Adım 2 (`step0_parsed`, `step2_hierarchy`):** Bazı `YURURLUKTE` fıkra/bent metinlerine dipnot açıklaması sızmış (`KANUN:2886:MADDE:41:FIKRA:1:BENT:B`, `KANUN:4734:MADDE:10:FIKRA:4`, `KANUN:4734:MADDE:55:FIKRA:5`: `"... şekilde değiştirilmiştir."`). Ayrıca `KANUN:657:MADDE:239`'da tek bir satır içi değişiklik parantezi `FIKRA:3`–`FIKRA:4` ve `FIKRA:18`–`FIKRA:19` arasına bölünerek Adım 3'te yakalanamaz hale gelmiş.
- **Adım 2 (`durum` sınıflandırması):** `KANUN:3238:MADDE:2,3,6,18:FIKRA:1` ve `KANUN:3212:MADDE:4:FIKRA:7` gibi metni `(Mülga: ...)` ile başlayan/yalnız mülga notu içeren bazı fıkralar Adım 2'de `YURURLUKTE` kalmış (toplam 41 `YURURLUKTE` düğümde satır içi `ILGA`/`IPTAL` olayı var; bunların bir kısmı kısmi cümle ilgası olsa da bir kısmı tam mülga fıkradır).
- **Adım 4b / Dış Hidrasyon / Yönetmelikler:** `ip1_manual_audit_citations.csv` içindeki `external_hydrated` (12 satır) ve `regulation` (16 satır) örneklerinde de Adım 4a ile aynı desen sorunları görülüyor (ör. satır #45 `ATIF:EXT:KHK:663:24`: `"1219 sayılı Tababet ve Şuabatı San'atlarının ... Kanunun 9 uncu maddesi"` kesme işareti yüzünden `KHK:663:MADDE:9`'a bağlanmış; satır #47 `ATIF:EXT:KANUN:6245:4`: dipnot metni fıkra olarak taranmış). İlgili modül denetiminde incelenmelidir.
