# IP1 / Adım 1-2: Norm Künyesi ve Hiyerarşi Denetim Raporu

## Özet
- **Genel sağlık (Adım 1 iyi, Adım 2 kritik kusurlu):** Adım 1 (`src/step1_norms.py`) 15/15 Kanun künyesini deterministik ve diskle birebir tutarlı üretmektedir (`CBK:7` hariç). Adım 2 (`src/step2_hierarchy.py`) ise kod–veri kopukluğu, kaçırılan madde/bölüm başlıkları, yürürlük durumu hatası ve madde içine sızan cetvel/değişiklik tabloları nedeniyle ciddi yapısal bozulmalar içermektedir.
- **Tekrar üretilebilirlik kırılmış (P0):** Mevcut `src/step2_hierarchy.py` çalıştırıldığında diskteki `data/step2_hierarchy/*.json` çıktısını üretememekte; 5 kanunda farklı çıktı verip 18 `ISLENEMEYEN` maddesini silmekte ve `verify_step2.py`'yi ID çakışmasıyla düşürmektedir.
- **Sessiz madde/bölüm kaybı ve yanlış ebeveyn (P0):** `KANUN:4749:MADDE:14/A` ve `KANUN:657:GECICI_MADDE:32` tamamen kaybolmuştur; `KANUN:657:KISIM:4:BOLUM:6` atlandığı için 15 madde (`MADDE:109..123`) yanlışlıkla `BOLUM:5`'e bağlanmıştır.
- **Yanlış yürürlük durumu ve dev cetvel sızıntısı (P0):** `KANUN:3238` kompakt düzeninde 4 mülga madde (`MADDE:2, 3, 6, 18`) `YURURLUKTE` işaretlenmiştir; 6 mevzuatta toplam 40+ sayfalık cetvel, değişiklik tablosu ve imza bloğu son/yürütme maddelerinin fıkrası olarak yutulmuştur.
- **Doğrulama kör noktaları (P1):** `src/verify_step2.py` sıfır hata raporlamasına rağmen 39 sessiz fıkra/bent ID çakışmasını (`_2`/`_3`), eksik numaralamaları, sızan `is_amendment_table` tablolarını ve fıkra/bent bozulmalarını yakalamamaktadır.

## Bulgular

### [P0] `step2_hierarchy.py` diskteki veriyle uyumsuz; yeniden çalıştırılınca 18 madde siliniyor ve ID çakışması oluşuyor
- Konum: `src/step2_hierarchy.py:172-175`, `src/step2_hierarchy.py:576-586`
- Kanıt:
  - `ISLENEMEYEN_SUBHEADER_RE` içindeki önek opsiyonel (`(?:\d+[.)\-]\s*)?`) ve ardından `.*?(\d{1,4})...` (`re.DOTALL`) kullanılmış; kontrol `match_madde(text)` (satır 667) **öncesinde** çalışıyor.
  - `parse_norm_hierarchy` bellek içi çalıştırılıp `data/step2_hierarchy/*.json` ile karşılaştırıldığında 5 mevzuatta (`KANUN:3238, 4734, 4735, 6136, 657`) fark çıkıyor:
    - Silinen maddeler (18 adet): `KANUN:3238` (-1: `ISLENEMEYEN:3824:GECICI_MADDE:1`), `KANUN:4734` (-2: `4761:MADDE:20`, `4964:GECICI_MADDE:1`), `KANUN:4735` (-1: `4964:GECICI_MADDE:1`), `KANUN:657` (-14 madde, `M=424` vs disk `M=438`).
    - `KANUN:6136`: `ISLENEMEYEN:3684:GECICI_MADDE:1:FIKRA:2` ("6136 sayılı Kanuna..." geçtiği için) alt başlık sanılıp siliniyor (`F=132` vs disk `F=133`).
    - `KANUN:657`: `id_collisions=1` (`KANUN:657:ISLENEMEYEN:KHK_5:GECICI_MADDE:3#2`) ve gövde içi atıf numaralarından uydurma kaynak etiketleri (`ISLENEMEYEN:1327`, `160`, `2443`, `657`).
  - Ayrıca satır 590'daki yedek dal (`re.search(r"\b(\d{1,4})\b", text[2:])`), `"1) 20/3/1991 tarih ve 3704..."` biçiminde kanun no yerine tarihin gününü (`20`) yakalama riski taşır.
- Etki: Hattın tekrar üretilebilirliği tamamen bozuktur; `step2_hierarchy.py` yeniden çalıştırıldığı anda 18 yürürlükteki işlenemeyen hüküm sessizce yok olur ve `verify_step2.py` `exit 1` ile kırılır.
- Onerilen duzeltme: `ISLENEMEYEN_SUBHEADER_RE` yalnızca `not match_madde(text)` ve kısa başlık satırlarında (`len(text) < 260`, sonda `:` veya madde başı sıra numarası `^(?:\d+|[IVX]+)[.)\-]\s+`) çalışacak şekilde sıkılaştırılmalı; tarih içindeki gün yerine `(\d{1,4})\s+sayılı` hedeflenmeli ve tüm `data/step2_hierarchy/*.json` dosyaları yeniden üretilmelidir:
  ```python
  ISLENEMEYEN_SUBHEADER_RE = re.compile(
      r"^(?:\d+|[IVX]+)[.)\-]\s+[^\n]{0,220}?(\d{1,4}(?:/\d{3,6})?)\s+(?:sayılı\s+)?(?:Kanun|KHK|Kanun\s+Hükmünde|Yönetmeliğ)",
      re.IGNORECASE,
  )
  # Döngüde: if in_islenemeyen and not match_madde(text) and len(text) < 260:
  ```
- Duzeltme eforu: S

### [P0] İki madde regex kırılganlığı nedeniyle tamamen kayboldu (`4749` Madde 14/A ve `657` Geçici Madde 32)
- Konum: `src/step2_hierarchy.py:104-145`, `src/step2_hierarchy.py:148-157`, `src/step2_hierarchy.py:735-744`
- Kanıt:
  - `KANUN:4749`: `step0_parsed/kanun_4749.json` satır 951'deki `Madde 14 /A(Ek: 16/7/2008-5787/11 md.)` başlığında numara sonrası tire/iki nokta (`[–—\-:]`) olmadığı için `MADDE_PATTERNS` eşleşmemiş. Tüm "İdari para cezaları" maddesi (ve bentleri) `data/step2_hierarchy/kanun_4749.json` içinde `KANUN:4749:MADDE:14` metnine (`len=11788`) yapışmıştır.
  - `KANUN:657`: `step0_parsed/kanun_657.json` satır 4993'teki `Geçici Madde 32[FN:315] – (Ek:12/5/1989 – KHK-368/3 md.; Mülga: 13/2/2011-6111/117 md.)` satırında numara ile tire arasında `[FN:315]` olduğu için `MADDE_PATTERNS` eşleşmemiş (`GECICI` numaralamasında `32` eksik: 51 madde, max 52). Daha kötüsü `looks_like_heading` bu satıra `True` döndüğünden, tüm madde metni `KANUN:657:GECICI_MADDE:33`'ün `baslik` alanına yazılmıştır: `"baslik": "Geçici Madde 32[FN:315] – (Ek:12/5/1989 – KHK-368/3 md.; Mülga: 13/2/2011-6111/117 md.)"`.
- Etki: `KANUN:4749:MADDE:14/A` (aktif yaptırım/idari para cezası maddesi) ve `KANUN:657:GECICI_MADDE:32` bilgi grafında düğüm olarak yoktur; `MADDE:14` içeriği başka bir maddenin hükümleriyle kirlenmiştir.
- Onerilen duzeltme: `MADDE_PATTERNS` ve `LINE_STARTS_STRUCTURE_RE` içinde numara sonrası opsiyonel dipnot `(?:\s*\[FN:\d+\])*` ve ayırıcı için `[–—\-:]|(?=\s*\()` desteği eklenmeli; `looks_like_heading` madde başlangıcı benzeyen satırları reddetmelidir:
  ```python
  r"^Madde\s+(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)(?:\s*\[FN:\d+\])*\s*(?:[–—\-:]\s*|(?=\())(.*)$"
  ```
- Duzeltme eforu: S

### [P0] `KANUN:657` Bölüm 6 dipnot yüzünden atlandı; 15 madde yanlış bölüme bağlandı
- Konum: `src/step2_hierarchy.py:92-101`, `src/step2_hierarchy.py:633-664`
- Kanıt:
  - `data/step0_parsed/kanun_657.json` içinde 15 adet `BÖLÜM` varken `data/step2_hierarchy/kanun_657.json` içinde 14 `BOLUM` vardır (`KISIM:4` bölümleri: `[1, 2, 3, 4, 5, 7, 8]`, `6` eksik).
  - Kaynak satır `BÖLÜM: 6[FN:176]` olduğu için `\s*$` ile biten `BOLUM_RE` eşleşmemiştir.
  - Sonuç: `BÖLÜM: 6[FN:176]` ve alt başlığı `Özlük Dosyası`, `KANUN:657:MADDE:108` metninin sonuna eklenmiş; `Özlük Dosyası` bölümüne ait 15 madde (`KANUN:657:MADDE:109`..`123`) yanlışlıkla `KANUN:657:KISIM:4:BOLUM:5` ("Çalışma Saatleri, İzinler") düğümüne bağlanmıştır.
- Etki: `KANUN:657` hiyerarşisinde 15 maddenin ebeveyn (`parent_id`) ataması yanlıştır ve `MADDE:108` metni kirlenmiştir. Aynı `[FN:\d+]` kör noktası `KISIM_RE` ve `LINE_STARTS_STRUCTURE_RE` için de geçerlidir.
- Onerilen duzeltme: `KISIM_RE`, `BOLUM_RE` ve `LINE_STARTS_STRUCTURE_RE` sonuna opsiyonel dipnot eşleştirmesi `(?:\s*\[FN:\d+\])*` eklenmeli ve `BOLUM_RE` ile `LINE_STARTS_STRUCTURE_RE` sıra sayısı listeleri (1–15) eşitlenmelidir.
- Duzeltme eforu: S

### [P0] `KANUN:3238` kompakt düzeninde 4 mülga madde `YURURLUKTE` işaretlendi ve 9 madde başlığı kaydı
- Konum: `src/step2_hierarchy.py:248-293`, `src/step2_hierarchy.py:735-744`
- Kanıt:
  - `kanun_3238.json` (Savunma Sanayii Kanunu) paragrafları tek `\n` ile ayrılmış kompakt formattadır. `split_body_into_blocks` yalnızca `Madde X –` satırından blok böldüğü için, yeni maddenin hemen üstündeki başlık satırı bir önceki maddenin bloğuna yapışık kalmaktadır.
  - `data/step2_hierarchy/kanun_3238.json` doğrulaması:
    - **4 mülga madde yanlışlıkla `YURURLUKTE`** ve sahte `FIKRA:1` üretilmiş:
      - `KANUN:3238:MADDE:2` (`durum: "YURURLUKTE"`, `metin`: `"(Mülga: 2/7/2018 - KHK/703/121 md.) Savunma Sanayii Yüksek Koordinasyon Kurulu:"`)
      - `KANUN:3238:MADDE:3` (`durum: "YURURLUKTE"`, `metin`: `"(Mülga: 2/7/2018 - KHK/703/121 md.) Kurulun görevleri:"`)
      - `KANUN:3238:MADDE:6` (`durum: "YURURLUKTE"`, `metin`: `"(Mülga: 2/7/2018 - KHK/703/121 md.) Savunma Sanayii Müsteşarlığı:"`)
      - `KANUN:3238:MADDE:18` (`durum: "YURURLUKTE"`, `metin`: `"(Mülga: 2/7/2018 - KHK/703/121 md.) Devlet malı sayılması:"`)
    - **9 madde başlığını kaybetmiş (`baslik: null`)** ve başlıkları bir önceki maddenin sonuna yapışmıştır: `MADDE:2` (`Tanımlar:` → `MADDE:1` sonu), `MADDE:3`, `MADDE:4`, `MADDE:7`, `MADDE:13`, `MADDE:14`, `MADDE:15`, `MADDE:19`, `MADDE:22` (`Yürütme:` → `MADDE:21` sonu).
    - Ayrıca `KANUN:3238:MADDE:14:FIKRA:1` içinde tek `\n` ile ayrılmış `a)`, `b)`, `c)` bentleri tek fıkra metnine yapışmıştır (`"1. Savunma Sanayii Müsteşarlığı ... a) Kurumlar Vergisinden, b) Yapılacak bağış..."`).
- Etki: Savunma sanayiinin çekirdek kanununda yürürlükten kalkmış 4 madde yürürlükte görünmekte, bu durum üst katmandaki GraphRAG ve QA üretiminde yanlış yürürlük yanıtlarına yol açmaktadır.
- Onerilen duzeltme: `split_body_into_blocks` içinde yeni `Madde` satırı tespit edildiğinde, `sub_buf`'un son satırı `looks_like_heading(last_line)` koşulunu sağlıyorsa bu satır ayrı bir blok olarak bölünmelidir; ayrıca satır başı `BENT_RE` / `NUMBERED_FIKRA_RE` kalıpları da alt blok ayırıcısı olarak eklenmelidir.
- Duzeltme eforu: M

### [P0] 6 mevzuatta cetveller, değişiklik listesi tabloları ve imza bloğu madde/fıkra içine sızmış
- Konum: `src/step2_hierarchy.py:160-167`, `src/step2_hierarchy.py:451-458`, `src/step2_hierarchy.py:476-479`
- Kanıt:
  - `step2_hierarchy.py`, `step0_doc["tables"]` içindeki `is_amendment_table: true` işaretini hiç okumamakta; tablo başlığı Adım 0'da `[TABLE:...]` yer tutucusuyla değiştirildiği için `AMENDMENT_LIST_RE` eşleşmemekte (`KANUN:244` ve `KANUN:657` için `cut=NO`) ve ek cetvel/imza kesicisi bulunmamaktadır.
  - Gerçek veri sızıntıları:
    - `KANUN:657:MADDE:239` (Yürütme): p.152–174 (23 sayfa), **24 tablo** ve `FIKRA:2..21` olarak `I, II, III, IV SAYILI CETVEL` (Ek Gösterge ve Makam Tazminatı cetvelleri) yutulmuş.
    - `KANUN:657:ISLENEMEYEN:KHK_375:MADDE:3`: p.185–202 (18 sayfa), **20 tablo** (`T186_1..T202_1`, bunların **13'ü `is_amendment_table=True`**: `T190_2..T202_1`, ayrıca yürürlükten kaldırılan hükümler listesi `T186_3..T189_*`) tek maddeye eklenmiş.
    - `KANUN:5018:ISLENEMEYEN:5793:GECICI_MADDE:2`: p.55–62 (8 sayfa, 12.192 karakter), **46 sahte fıkra** (`FIKRA:2..47`) olarak `(I)–(IV) SAYILI CETVEL` kamu idareleri listesi yutulmuş.
    - `KANUN:4734:ISLENEMEYEN:5398:GECICI_MADDE:2`: `FIKRA:3..5` ve 5 tablo (`T74_1..T74_9`) olarak "EŞİK DEĞERLER VE PARASAL LİMİTLER" tablosu eklenmiş.
    - `KANUN:2920:MADDE:150` (Yürütme): `FIKRA:2..4` ve `T39_1, T39_2` olarak 2025 para cezası tablosu eklenmiş.
    - `KANUN:244:MADDE:10` (Yürütme): `is_amendment_table=True` olan `[TABLE:T3_1]` eklenmiş.
    - `CBK:7:MADDE:14` (Yürütme): `FIKRA:2` = `"Recep Tayyip ERDOĞAN"`, `FIKRA:3` = `"CUMHURBAŞKANI"`.
- Etki: Yürütme/geçici maddelerin metin ve fıkra sayıları yapay olarak şişmekte; Neo4j'de cetvel ve değişiklik listesi içeriği ilgisiz maddelere bağlanarak arama/RAG sonuçlarını bozmaktadır.
- Onerilen duzeltme: (1) `step0_doc["tables"]` içinde `is_amendment_table=True` veya başlığında "YÜRÜRLÜKTEN KALDIRDIĞI KANUN"/"DEĞİŞİKLİK GETİREN" geçen ilk `[TABLE:...]` yer tutucusunun konumundan kesim yapılmalı; (2) `(I) SAYILI CETVEL` / `I SAYILI CETVEL` / `PARASAL LİMİTLER` / `PARA CEZASI MİKTARLARI` için ayrı `CETVEL` düğüm tipi veya kesme kuralı tanımlanmalı; (3) Yürütme maddesi sonrası imza bloğu (`CUMHURBAŞKANI`) ayrılmalıdır.
- Duzeltme eforu: M

### [P1] 39 sessiz fıkra/bent ID çakışması, alt-bent düzleştirmesi ve hatalı fıkra/bent sınıflandırması
- Konum: `src/step2_hierarchy.py:178-187`, `src/step2_hierarchy.py:352-462`
- Kanıt:
  - **Sessiz ID çakışmaları (`_2`/`_3`):** `stats.id_collisions` tüm 16 dosyada `0` raporlasa da `seen_fikra_ids`/`seen_bent_ids` çakışmaları `collision_ids`'e eklenmiyor. Disk verisinde **39 sessiz çakışma** (5 fıkra + 34 bent) mevcut:
    - Bent (34 adet): `KANUN:657` (30 — örn. `EK_GECICI_MADDE:2:FIKRA:1`'de 12 çakışma, `MADDE:147:FIKRA:1`'de `A..G` ve alt bent `b, c, d` → `B_2, C_2, D_2`), `KANUN:3212` (3: `MADDE:3:FIKRA:6`'da `A, B, C` + `a, b, c` → `A_2, B_2, C_2`), `KANUN:6136` (1: `MADDE:7:FIKRA:5:BENT:B_2`). Kök neden: `label_norm = tr_upper(raw_label)` (satır 402) büyük harfli ana grup `A)` ile küçük harfli alt bent `a)`'yı aynı kimlikte çarpıştırıyor ve alt-bent hiyerarşisi yok.
    - Fıkra (5 adet):
      - `KANUN:2886:MADDE:71:FIKRA:2_2`: `"(2) numaralı fıkranın uygulanmasında..."` metnindeki `(2) ` atfı `NUMBERED_FIKRA_RE` ile koparılmış → metin `"numaralı fıkranın uygulanmasında..."` olarak **anlam kaybıyla bozulmuş**.
      - `KANUN:2920:MADDE:57`: `a)` ve `b)` bentlerinin altındaki `(1), (2), (3)` alt bentleri `NUMBERED_FIKRA_RE` tarafından üst düzey fıkra (`FIKRA:1_2, 2, 3, 1_3, 2_2, 3_2`) yapılmış.
  - **Tanınmayan bent biçimleri:**
    - `1. `, `2. ` noktalı bentler (`BENT_RE` desteklemiyor): **79 adet** fıkra olarak ayrışmış (örn. `KANUN:2886:MADDE:6, 17, 71`, `KANUN:3212:MADDE:3`).
    - Boşluklu parantez `b ) ` (`KANUN:4734:MADDE:10:FIKRA:2`) ve tireli bentler `a – `, `b - ` (`KANUN:657:EK_GECICI_MADDE:48:FIKRA:2, 3`) bent olarak tanınmamış.
  - **Bent sonrası kapanış cümleleri:** Satır 434–441 yalnızca 5 fiili (`ifade eder|anlamına gelir|uygulanır|sayılır|kapsar`) ve `<=60` karakteri yakaladığı için **48 adet** küçük harfle başlayan bent kapanış cümlesi (`verilmez.`, `zorunludur.`, `eklenir.`, `dikkate alınır.`, `yer alır.`, `yürürlükten kaldırılmıştır.`, `durumlarında...`) ayrı numarasız `FIKRA` düğümüne dönüşmüştür.
- Etki: Hiyerarşik bent-alt bent ilişkileri kaybolmakta, kanonik ID'ler tahmin edilemez `_2`/`_3` ekleri almakta ve `2886:MADDE:71`'de hukuki metin doğrudan bozulmaktadır.
- Onerilen duzeltme: (1) `NUMBERED_FIKRA_RE` eşleşmesinde metnin küçük harfle (`numaralı fıkra...`) başlaması ve aktif bent listesi içindeyken `(1)` alt bentlerinin üst fıkra açması engellenmeli; (2) `BENT` şemasına `alt_bent` düzeyi veya büyük/küçük harf ayrımı (`G:A` vs `a`) eklenmeli; (3) `seen_fikra_ids`/`seen_bent_ids` çakışmaları `collision_ids`'e raporlanmalı; (4) bent sonrası küçük harfle başlayan kapanış paragrafları (fiil beyaz listesi yerine genel küçük-harf başlangıç kuralıyla) üst fıkraya bağlanmalıdır.
- Duzeltme eforu: L

### [P1] `verify_step2.py` kritik hataları gizliyor ve ölü kod barındırıyor
- Konum: `src/verify_step2.py:15-106`
- Kanıt:
  - Satır 15–17'de `norms` yükleniyor ancak betik boyunca **hiç kullanılmıyor** (ölü kod); `step1_norms.json` ile `step2_hierarchy/*.json` norm kimliği tutarlılığı kontrol edilmiyor.
  - Yalnızca `st["id_collisions"]` kontrol ediliyor; fıkra/bent `_2`/`_3` çakışmaları (39 adet) denetlenmiyor.
  - Kısım/Bölüm/Madde numara atlamaları (`BOLUM:6`, `GECICI_MADDE:32`), `is_amendment_table` sızıntıları, `bitis_sayfa < kaynak_sayfa` tutarlılığı ve ebeveyn-çocuk tip uyumu (`parent.tip`) kontrol edilmiyor.
  - Altın örnek `KANUN:5202` için `issubset` (satır 84) kullanıldığı için fazladan çöp düğüm eklense de geçiyor; `CBK:7` için fıkra sayısı kontrol edilmediğinden `MADDE:14`'teki `Recep Tayyip ERDOĞAN` / `CUMHURBAŞKANI` fıkraları `OK` alıyor.
- Etki: Kalite kapısı (`python src/verify_step2.py` → exit 0) yukarıdaki tüm P0/P1 bozulmalarına rağmen yeşil yanmaktadır.
- Onerilen duzeltme: `norms.keys()` eşitliği, `_2`/`_3` fıkra/bent çakışma taraması, ardışık Kısım/Bölüm/Ana-Ek-Geçici madde numara atlama uyarısı, `step0` `is_amendment_table` sızıntı kontrolü ve `bitis_sayfa >= kaynak_sayfa` doğrulaması eklenmelidir.
- Duzeltme eforu: S

### [P1] `CBK:7` künye tarih/RG alanları tamamen boş (`null`) ve doğrulama tarafından atlanıyor
- Konum: `src/step1_norms.py:269-273`, `data/step1_norms.json:3-24`
- Kanıt:
  - `data/step1_norms.json:11-14`: `CBK:7` için `kabul_tarihi: null`, `rg_tarih: null`, `rg_sayi: null`, `dustur: null`.
  - `validate_norms` (`src/step1_norms.py:269`): `if n["tur"] == "KANUN":` filtresi nedeniyle `CBK` türü tüm tarih/RG kontrollerinden muaf tutulmuş.
  - Kaynak `data/step0_parsed/cbk_7.json` (`winrt_ocr_tr`) gövdesinde RG künye satırı bulunmadığı doğrulandı; dolayısıyla `step1_norms.py` bunu çıkaramıyor ve sessizce `null` bırakıyor.
- Etki: Zamansal/yetki sorgularında (`authority_temporal`) ve Neo4j `Norm` düğümünde 7 sayılı CBK'nin yayım tarihi (`15/7/2018`, RG `30479`) eksiktir.
- Onerilen duzeltme: `CBK` için `rg_tarih`/`rg_sayi` doğrulaması (veya açık `WARNING` + opsiyonel harici künye override/manifest tablosu) eklenmeli; `cbk_7` için eksik künye Adım 0 kaynağı veya sabit doğrulamalı künye tablosuyla tamamlanmalıdır.
- Duzeltme eforu: S

### [P2] `step2_hierarchy.py` içinde `char_to_page` sayfa aralığı boşluğu ve `O(B^2)` performans zafiyeti
- Konum: `src/step2_hierarchy.py:207-214`, `src/step2_hierarchy.py:416`
- Kanıt:
  - `char_to_page`: `po["start_char"] <= char_idx <= po["end_char"]` döngüsü `O(P)` doğrusal tarama yapıyor; daha önemlisi `char_idx` iki sayfa arasındaki `\n\n` boşluğuna (`prev.end_char < char_idx < next.start_char`) düşerse satır 214'e düşüp sessizce **`page_offsets[0]["page"]` (Sayfa 1)** döndürüyor. Mevcut 16 dosyada blok kırpımı sayesinde tetiklenmediği (`Page-1 jumps: 0`, `bitis < kaynak: 0`) doğrulandı ancak kırılgan.
  - Satır 416: `"sira": len([b for b in bents if b["parent_id"] == current_fikra["id"]]) + 1` her bent eklendiğinde tüm `bents` listesini tarıyor (`O(B^2)`).
  - Ayrıca `src/step1_norms.py:23-24` (`TR_LOWER_MAP` içinde `ÂÎÛ` var) ile `src/step2_hierarchy.py:68-69` (`ÂÎÛ` yok) tutarsız.
- Etki: Sayfa boşluğuna denk gelen herhangi bir ofset sessizce 1. sayfaya atanabilir; büyük mevzuatlarda gereksiz işlem yükü oluşur.
- Onerilen duzeltme: `char_to_page` için `bisect_right` kullanılıp boşlukta en yakın önceki/sonraki sayfa döndürülmeli; bent sırası için `bent_seq_by_fikra: dict[str, int]` sayacı tutulmalı; Türkçe harf dönüşüm yardımcıları ortak modüle alınmalıdır.
- Duzeltme eforu: S

### [P2] `step1_norms.py` takvim doğrulaması yapmıyor ve sabit 16 belge sayısına bağlı
- Konum: `src/step1_norms.py:62-72`, `src/step1_norms.py:254`, `src/step1_norms.py:261`
- Kanıt:
  - `parse_tr_date` (satır 70): `1 <= month <= 12 and 1 <= day <= 31` kontrolü `31/02/2020` gibi geçersiz tarihleri kabul eder (mevcut 15 Kanun tarihi geçerli).
  - `validate_norms` (satır 261): `assert len(norms) == 16` ve `verify_step2.py:19` (`assert len(files) == 16`) sabit kodlanmış.
  - `body_preview_after_header` (satır 254): hata ayıklama amaçlı önizleme alanı üretim JSON'una yazılıyor.
- Etki: Yeni mevzuat eklendiğinde doğrulama kırılır; bozuk OCR tarihleri geçerli ISO tarih olarak sızabilir.
- Onerilen duzeltme: `parse_tr_date` içinde `datetime.date(year, month, day).isoformat()` kullanılmalı; beklenen norm sayısı `step0_parsed` dosya sayısından dinamik türetilmelidir.
- Duzeltme eforu: S

## Doğrulanan Sağlam Noktalar
- **Adım 1 determinizm ve 15/15 Kanun künye doğruluğu:** `step1_norms.extract_norm` tüm 16 `step0_parsed` dosyasında yeniden çalıştırıldığında `data/step1_norms.json` ile birebir eşit (`True`) sonuç üretmektedir. 15 Kanunun tamamında `kabul_tarihi`, `rg_tarih`, `rg_sayi`, `dustur` (sayfa numarası PDF'te olmayan 6 kanun `sayfa: null` dahil) ve `title_footnotes` (`2920:[1,2]`, `6136:[1,2]`, `657:[1,2,3]`) kaynak metinle doğrulandı. `244` ve `3833` için dosya adı–güncel başlık farkları `aliases` listesine doğru aktarılmış.
- **Yetim düğüm ve üst-düzey tekrarlanan ID yok:** 16 dosyanın tamamındaki toplam 4.577 düğümde (41 Kısım, 66 Bölüm, 1.198 Madde, 2.923 Fıkra, 1.349 Bent) yetim düğüm (`orphan`) sayısı `0`, dosya içi benzersiz olmayan ID (`dup_ids`) sayısı `0` ve ters sayfa aralığı (`bitis_sayfa < kaynak_sayfa`) sayısı `0`'dır.
- **Kitap/Mükerrer Madde kapsamı doğrulandı:** 16 mevzuatın ham `step0_parsed` gövdeleri taranmış; hiçbirinde `KİTAP`, `AYIRIM` veya `MÜKERRER MADDE` başlığı bulunmadığı doğrulandı (eksiklik yok).
- **Ek/Geçici madde üst ebeveyn yerleşimi:** Kısım/Bölüm içeren 7 kanunun tamamında (`2886, 2920, 4734, 4735, 4749, 5018, 657`) `EK`, `GECICI` ve `EK_GECICI` maddelerinin bağlı olduğu Kısım/Bölüm düğümlerinin gerçek kanun yapısına uygun olarak "Son Hükümler", "Çeşitli Hükümler", "Geçici ve Son Hükümler" veya "Geçici Hükümler" olduğu doğrulandı.
- **Ana madde numara bütünlüğü (2 istisna hariç):** 16 mevzuatın tamamında ana maddelerde tek bir sayısal atlama (`missing_ana=[]`) yoktur (yalnızca harfli `4749:MADDE:14/A` ve `657:GECICI_MADDE:32` kaçırılmıştır).

## Çapraz-Notlar
- **Adım 0 (`step0_parsed`) kaynaklı etkiler:**
  - `data/step0_parsed/cbk_7.json` (`winrt_ocr_tr`) içinde OCR kaynaklı yazım hatası (`MADDE 12`: `"Savunma Sanayii Başkamna"`) ve eksik RG künye bloğu mevcuttur; ayrıca `cbk_7` sonundaki `"Recep Tayyip ERDOĞAN / CUMHURBAŞKANI"` imza satırları temizlenmeden gövdede bırakılmıştır.
  - `data/step0_parsed/kanun_3238.json` kompakt tek satır sonu (`\n`) biçimi üretmekte ve sayfa 1 dipnot etiketlerinde tekrar (`p1fn=['1', '2', '1', '2']`) içermektedir.
  - `data/step0_parsed/kanun_657.json` içinde `T186_3..T189_*` ("657 SAYILI KANUNDA EK VE DEĞİŞİKLİK YAPAN MEVZUATIN YÜRÜRLÜKTEN KALDIRDIĞI...") tabloları `is_amendment_table: false` işaretlenmiş; Adım 0'ın değişiklik/yürürlükten kaldırma tablosu sınıflandırıcısı bu başlığı kaçırmaktadır.
- **Adım 3–6 ve IP2 (`ip2_dataset`) etkisi:** `KANUN:3238` mülga maddelerinin `YURURLUKTE` görünmesi, `KANUN:4749:MADDE:14/A`'nın kaybolması, `KANUN:657` 15 maddenin yanlış bölümde olması ve `KANUN:657:MADDE:239` / `KANUN:5018:ISLENEMEYEN:5793:GECICI_MADDE:2` içine sızan cetvellerin Adım 3–6 graf yapısına ve IP2 QA sorularına yansıyıp yansımadığı ilgili adımlarda ayrıca kontrol edilmelidir.
- **Dokümantasyon (`README.md:6`):** 244 sayılı Kanunun adı güncel metindeki `"Bazı Andlaşmaların Yapılması için Cumhurbaşkanına Yetki Verilmesi Hakkında Kanun"` yerine eski adıyla listelenmiştir (`step1_norms.json` `aliases` her ikisini de içermektedir).
