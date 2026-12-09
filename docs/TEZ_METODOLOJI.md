# Tez Metodoloji ve Uygulama Günlüğü: Türk Mevzuatından Bilgi Grafı ve GraphRAG Kurulumu

Bu belge, savunma sanayii ve kamu hukuku eksenindeki **16 resmî mevzuat PDF'inden** (15 Kanun + 1 Cumhurbaşkanlığı Kararnamesi) **Neo4j Bilgi Grafı** ve **GraphRAG** sistemi kurarken izlediğimiz her adımı; **ne yaptık, neden böyle yaptık, nasıl uyguladık, hangi sorunlarla karşılaştık ve nasıl doğruladık** sorularına sade, anlaşılır ve kanıtlı biçimde cevap verecek şekilde kayıt altına alır.

> **Not:** Bu belge canlı bir tez günlüğüdür. Projedeki her yeni adım tamamlandığında bu dosyaya ilgili bölüm eklenir ve GitHub deposuna işlenir.

---

## 1. Projenin Amacı ve Genel Mimari Yaklaşım

### Neyi çözmeye çalışıyoruz?
Klasik arama veya düz vektör tabanlı RAG (Retrieval-Augmented Generation) sistemleri, kanun metinlerini sabit boyutlu parçalara (örneğin 500 kelimelik bloklara) böler. Oysa hukuk metinleri düz bir yazı değildir; **sıkı bir hiyerarşiye** (*Kanun → Kısım → Bölüm → Madde → Fıkra → Bent*) ve **yoğun çapraz atıf ağına** (*"657 sayılı Kanunun 48 inci maddesi"*, *"yukarıdaki fıkra hariç"*, *"bu maddenin uygulanmasında geçici 10 uncu madde..."*) sahiptir.

Bir soruyu doğru cevaplamak için çoğu zaman tek bir paragraf yetmez; o maddenin **istisnasını**, **tanımını**, **atıf yaptığı başka bir kanunu** ve **geçici maddesini** birlikte görmek gerekir. Bu yüzden mevzuatı düz metin yığını yerine **ilişkisel bir Bilgi Grafına (Knowledge Graph)** dönüştürüp GraphRAG ile sorgulanabilir hale getiriyoruz.

### Neden "Önce Kural/Regex, Sonra LLM" (Hibrit) Mimari Seçtik?
Tüm PDF'leri doğrudan bir yapay zekâ modeline (LLM) verip graf çıkarttırmak yerine **hibrit ve aşamalı** bir hat tasarladık:

1. **Tekrarlanabilirlik (Deterministiklik):** Kanun numarası, madde/fıkra hiyerarşisi, dipnot ayrımı ve açık kanun atıfları kurallı yapılardır. Bunları kodla (PyMuPDF + Regex) çıkardığımızda aynı PDF'i 100 kez çalıştırsak bile birebir aynı sonucu alırız. Bilimsel bir tez için tekrarlanabilirlik şarttır.
2. **Maliyet ve Halüsinasyon Kontrolü:** LLM yalnızca kuralların tek başına çözemediği dar ve belirsiz alanlarda (*göreli atıf çözümleme, atıf türü sınıflandırma, kurum/kavram ayrıştırma*) devreye girecektir.
3. **Aşamalı Ara Çıktılar (JSON):** Her adım kendi çıktısını `data/stepX_...` altına yazar. Böylece bir hata olduğunda sorunun hangi aşamadan kaynaklandığını hemen görebiliyor ve tezde her aşamanın doğruluğunu ayrı ayrı raporlayabiliyoruz.
4. **Küçükten Büyüğe Test Stratejisi:** Kurallar önce küçük ve temiz kanunlarda (`5202` – 6 sayfa) denenir, ardından Türk mevzuatının en karmaşık örneklerinden biri olan `657 sayılı Devlet Memurları Kanunu` (202 sayfa, 356 dipnot, 52 tablo) ve farklı şablona sahip `3238 sayılı Kanun` üzerinde stres testinden geçirilir.

---

## 2. Veri Seti Özeti

Çalışmada toplam **16 mevzuat PDF'i** (556 sayfa, 7,54 MB) kullanılmaktadır:
- **15 adet Kanun** (`244, 2531, 2886, 2920, 3212, 3238, 3833, 4734, 4735, 4749, 5018, 5201, 5202, 6136, 657`) — dijital metin tabanlı PDF.
- **1 adet Cumhurbaşkanlığı Kararnamesi** (`7 sayılı Savunma Sanayii Başkanlığı Hakkında CBK`) — 3 sayfalık taranmış görsel tabanlı PDF.

---

## 3. Adım 0 – PDF Yapısal Ayrıştırma ve Yerel Türkçe OCR

- **Kodlar:** `src/step0_extract.py`, `src/ocr_winrt.py`, `src/verify_step0.py`
- **Çıktılar:** `data/step0_parsed/*.json` (16 belge + `_summary.json`)

### Ne yaptık?
Ham PDF dosyalarını doğrudan düz `.txt` metnine dökmek yerine, her belgenin **sayfa düzenini (koordinat, font boyutu, üst simge, çizgiler ve tablolar)** analiz ederek temiz ve yapısal JSON dosyalarına çevirdik.

### Neden düz metin çıkarımı (basit `get_text()`) yerine yapısal ayrıştırma yaptık?
16 PDF'i incelediğimizde, düz metin çıkarımının tüm projeyi bozacak **5 kritik problem** ürettiğini gerçek veriler üzerinde gördük:

1. **Sayfa altındaki dipnotlar cümleleri ortadan bölüyordu:**
   - *Gerçek örnek (`657 sayılı Kanun`, Sayfa 1 → 2):* Madde 1'in bir cümlesi 1. sayfanın sonunda yarım kalıyor, altına 10 punto boyutunda uzun bir değişiklik dipnotu (`217 sayılı KHK...`) giriyor, cümle 2. sayfanın başında devam ediyordu. Sayfalar düz birleştirildiğinde o dipnot, Madde 1'in tam ortasına girip cümleyi parçalıyordu.
   - *Çözüm:* Dipnot blokları gövde metninden tamamen ayrılıp ayrı `footnotes` listesine alındı; böylece Sayfa 1 sonu ile Sayfa 2 başındaki cümle kesintisiz birleşti.

2. **Üst simge (superscript) dipnot numaraları kelimelere yapışıyordu:**
   - *Gerçek örnek (`657 sayılı Kanun`, Sayfa 1 ve 2):* Düz metinde başlık `DEVLET MEMURLARI KANUNU123`, Madde 2'nin sonu ise `Cumhurbaşkanınca yürürlüğe konulur.5` şeklinde çıkıyordu. Bu numaralar silinseydi hangi cümlenin hangi değişiklik dipnotuna bağlı olduğu kaybolacaktı; bırakılsaydı metin kirlenecekti.
   - *Çözüm:* PyMuPDF'in `get_text("dict")` çıktısındaki üst simge bayrağı (`flags & 1`) ve küçük punto bilgisi kullanılarak bu numaralar `[FN:123]`, `[FN:5]` şeklinde temiz işaretçilere çevrildi.

3. **Tüm PDF'ler aynı şablon ve font boyutunda değildi:**
   - *Gerçek örnek (`3238 sayılı Kanun`):* Diğer 14 kanunda gövde 12 punto, dipnotlar 10–11 punto iken; `3238` belgesinde gövde **9 punto** idi. Üstelik aynı sayfada hem 8 punto dipnot bloğu hem de gövdeyle aynı boyutta (9 punto) olup sadece `––––––––––––––` tire çizgisiyle ayrılan dipnotlar bulunuyordu.
   - *Çözüm:* Sabit punto eşiği yerine her PDF için **dinamik baskın gövde puntosu** hesaplandı. Dipnot ayrımı için 3 sinyal birlikte kullanıldı: (i) sol-hizalı vektörel ayırıcı çizgi (`get_drawings()`), (ii) metinsel tire çizgisi (`–––––`), (iii) gövdeden küçük puntolu dipnot blokları.

4. **Tablolar düz metinde satır satır dağılıp anlamsızlaşıyordu:**
   - *Gerçek örnek (`657 sayılı Kanun`, Sayfa 16 ve diğer 47 sayfa):* Öğrenim durumuna göre memuriyet giriş derece/kademe tablosu düz metinde `İlkokulu bitirenler / 15 / 1 / 7 / Son` şeklinde kopuk satırlara dönüşüyordu.
   - *Çözüm:* PyMuPDF `find_tables()` ile tüm 16 PDF'te **91 vektörel tablo** tespit edildi (42'si kanun sonundaki değişiklik/yürürlük listesi, 49'u içerik tablosu/cetvel). Tablo alanları düz metinden çıkarılıp gövdeye `[TABLE:T16_1]` yer tutucusu bırakıldı; tabloların kendisi hem satır-sütun matrisi hem de temiz Markdown tablosu olarak `tables` alanına kaydedildi.

5. **Cumhurbaşkanlığı Kararnamesi (CBK-7) taranmış görselden oluşuyordu:**
   - *Gerçek örnek (`CBK-7`):* 3 sayfalık belgenin ilk 2 sayfasında **0 karakter** metin vardı, 3. sayfada ise yalnızca en alttaki imza yazısı metin olarak yer alıyordu.
   - *Çözüm:* Belgenin taranmış olduğu otomatik algılandı (sayfa başı ortalama karakter < 150 ve görsel mevcut). Sayfalar 350 DPI PNG'ye dönüştürülüp Windows'un yerleşik Türkçe OCR motoru (`Windows.Media.Ocr`, `tr`) ile tamamen yerel ve ücretsiz olarak okundu. Kelime koordinatlarına `(Y, X)` göre satır sırası yeniden kuruldu ve OCR'ın ürettiği küçük Türkçe ligatür hataları (ör. `MADDE ı` → `MADDE 1`, `(l)` → `(1)`, `kullamm` → `kullanım`) deterministik kurallarla temizlendi.

### Geliştirme Sırasında Yakalanan Hata ve Düzeltmesi
İlk çalıştırmadan sonra yazdığımız otomatik tutarlılık betiği (`verify_step0.py`), `657 sayılı Kanun`'un 176. sayfasında alt başlıkların altındaki çizgilerin (`x0 = 106pt`, genişlik `283pt`) yanlışlıkla dipnot çizgisi sanıldığını ve alttaki 2 geçici maddenin dipnot kutusuna düştüğünü yakaladı.
- **Düzeltme:** Gerçek dipnot ayırıcı çizgisi sol marja yaslı (`x0 <= 85pt`, genişlik `90–220pt`) olarak sınırlandı ve gövde puntosundaki (`12pt`) metinlerin dipnot sayılamayacağı kuralı eklendi.
- **Sonuç:** `657` gövdesinde 3.901 karakterlik gerçek geçici madde metni kurtarıldı ve global doğrulamada **0 anomali** elde edildi.

### Adım 0 Sayısal Çıktıları ve Doğrulama
| Metrik | Değer |
|---|---:|
| İşlenen toplam PDF | 16 (15 dijital + 1 yerel OCR) |
| Toplam sayfa sayısı | 556 |
| Çıkarılan temiz gövde karakteri | 1.093.771 |
| Yapısal olarak ayrılan dipnot sayısı | 746 |
| Korunan satır içi üst simge (`[FN:n]`) | 738 |
| Çıkarılan yapısal tablo sayısı | 91 (42 değişiklik listesi + 49 içerik tablosu) |
| Etiketsiz/hatalı dipnot (`label == "?"`) | **0** |
| Dipnota yanlış düşen madde sayısı | **0** |
| Sayfa karakter offset tutarlılığı (`page_offsets`) | **16 / 16 geçerli** |

---

## 4. Adım 1 – Künye ve Norm Tipi Çıkarımı (`Norm` Düğümleri)

- **Kod:** `src/step1_norms.py`
- **Çıktı:** `data/step1_norms.json`

### Ne yaptık?
Adım 0'da temizlenen 16 belgenin başlangıç künye bloklarından her mevzuatın kimlik bilgilerini çıkararak grafın en üst katmanı olacak **16 adet `Norm` düğümünü** oluşturduk.

### Hangi alanları çıkardık ve neden?
| Alan | Örnek (`5202`) | Neden gerekli? |
|---|---|---|
| `norm_id` | `KANUN:5202`, `CBK:7` | Neo4j'de benzersiz birincil anahtar; alt düğümler (`KANUN:5202:MADDE:1`) buna bağlanır. |
| `tur` & `no` | `KANUN`, `5202` | Kanun, KHK ve CBK ayrımı (normlar hiyerarşisi ve sorgu filtreleri için). |
| `ad` & `ad_raw` | `Savunma Sanayii Güvenliği Kanunu` | Temiz okunaklı ad + PDF'teki orijinal ham başlık izi. |
| `kabul_tarihi`, `rg_tarih` | `2004-06-29`, `2004-07-03` | ISO `YYYY-MM-DD` formatı; Neo4j'de tarih karşılaştırmaları ve kronolojik analiz için. |
| `rg_sayi`, `dustur` | `25511`, `{tertip:5, cilt:43}` | Resmî kaynak izlenebilirliği (provenance). |
| `title_footnotes` | `["1", "2", "3"]` | Başlığa bağlı değişiklik dipnotlarını (ör. kanun adının değişmesi) kaybetmemek için. |
| `aliases` | `["5202 sayılı Kanun", ...]` | Adım 4'te (Atıf Çözümleme) numarasız veya eski adla yapılan atıfları doğru norma eşlemek için. |
| `header_end_char` | `181` | Künyenin bitip ilk Kısım/Bölüm/Madde metninin başladığı tam karakter indeksi (Adım 2'ye temiz giriş). |
| `is_stub` | `false` | Bizdeki 16 gerçek belge `false`; ileride atıf yapılan ama PDF'i elimizde olmayan dış kanunlar `true` olacak. |

### Karşılaşılan Gerçek Şablon Farklılıkları ve Çözümleri
16 belgenin tamamını taradığımızda tek tip regex'in kaçıracağı şu gerçek farklılıkları gördük ve koda ekledik:
- **`4734 sayılı Kanun`:** `Kanun Numarası` yerine **`Kanunun Numarası`** yazıyordu.
- **`3238 sayılı Kanun`:** `Yayımlandığı Resmî Gazete` yerine kısaltılmış **`Yayımlandığı R.Gazete`** yazıyordu ve başlık sonunda `(1)(2)` vardı.
- **`4749 sayılı Kanun`:** Kısa başlığın hemen altında 4 satırlık parantez içi uzun kanun adı yer alıyordu; bu metin `ad_uzun` alanına ayrıldı.
- **`657`, `2920`, `6136` sayılı Kanunlar:** Üst simgeler tek blokta bitişik geliyordu (`[FN:123]`, `[FN:12]`). Bunlar sayfa 1 dipnot etiketleriyle doğrulanarak ayrı ayrı `["1", "2", "3"]` ve `["1", "2"]` listelerine açıldı.
- **`244 sayılı Kanun`:** Kanunun güncel metindeki adı 703 sayılı KHK ile değişmiş (`Bazı Andlaşmaların Yapılması için Cumhurbaşkanına Yetki Verilmesi Hakkında Kanun`), ancak eski adı dosya adında duruyordu. Eski ad otomatik olarak `aliases` listesine eklendi; böylece eski kanunlarda bu eski ada yapılan atıflar da yakalanabilecek.
- **`CBK:7`:** PDF'te `Kararname Numarası: 7` dışında Resmî Gazete/Düstur bloğu bulunmuyor. Veri sadakatini korumak (kaynakta olmayan bilgiyi uydurmamak) için bu alanlar bilinçli olarak `null` bırakıldı.

### Adım 1 Doğrulama Sonucu
- **16 / 16 norm** eksiksiz çıkarıldı (15 `KANUN`, 1 `CBK`).
- 15 kanunun tamamında `kabul_tarihi`, `rg_tarih`, `rg_sayi` ve `dustur` alanları %100 dolu ve geçerli ISO tarih formatında doğrulandı.
- Tüm 16 belgede `header_end_char` değerinin tam olarak ilk `KISIM` / `BÖLÜM` / `Madde 1` başlangıcına oturduğu kontrol edildi.

---

## 5. Adım 2 – Hiyerarşi Ağacı ve Kanonik ID Çıkarımı

- **Kodlar:** `src/step0_extract.py` *(x0 paragraf girintisi iyileştirmesi)*, `src/step2_hierarchy.py`, `src/verify_step2.py`
- **Çıktılar:** `data/step2_hierarchy/*.json` (16 belge + `_summary.json`)

### Ne yaptık?
Her mevzuatın gövde metnini (`header_end_char` sonrası) yasal yapısına uygun olarak şu 5 katmanlı ağaç yapısına böldük:

`Norm` → `[Kısım]` → `[Bölüm]` → `Madde` → `Fıkra` → `[Bent]`

Her düğüme benzersiz ve okunabilir bir **kanonik ID**, yürürlük durumu (`YURURLUKTE`, `MULGA`, `IPTAL`), `kaynak_sayfa` / `bitis_sayfa` aralığı ve içinde geçen dipnot (`fn_refs`) / tablo (`table_refs`) referansları atandı.

### Neden böyle yaptık? (Gerçek 16 Belgeden Çıkan Tasarım Kararları)

1. **Numarasız fıkraları tahminle değil, PDF girinti geometrisiyle (`x0`) ayırdık:**
   - Veri setimizdeki 15 kanunun neredeyse tamamında `(1), (2)` şeklinde numaralı fıkra bulunmaz; fıkralar yalnızca paragraf olarak akar.
   - PDF satır koordinatlarını incelediğimizde, tüm standart kanunlarda normal satır devamının **`x0 ≈ 71pt`** hizasında, her yeni fıkra/madde/bent başının ise **`x0 ≈ 106pt`** (3238'de `85pt` / `99pt`) girintisinde başladığını gördük.
   - Bu nedenle Adım 0'a dinamik sol marj + girinti tespiti ekleyerek yeni paragrafları `\n\n` ile işaretledik (CBK-7 OCR tarafında da aynı mantık kelime X koordinatıyla uygulandı). Böylece numarasız fıkra ayrımı kırılgan metin kuralları yerine **geometrik kesinliğe** dayandırıldı.

2. **5 farklı madde tipini ve `Ek Geçici Madde` yapısını destekledik:**
   - Türk mevzuatında yalnızca `Madde` yoktur. Veri setimizde `Ana Madde`, `Ek Madde`, `Geçici Madde`, `Mükerrer Madde` yanında **`657`'de 61 ve `6136`'da 3 adet `Ek Geçici Madde`** bulunduğu tespit edildi ve hepsi kendi kanonik ID şemasına alındı:
     - `KANUN:5202:MADDE:4`
     - `KANUN:657:EK_MADDE:41`
     - `KANUN:3238:GECICI_MADDE:10`
     - `KANUN:657:EK_GECICI_MADDE:12`
     - `KANUN:5202:MADDE:4:FIKRA:1:BENT:B`

3. **`ANA KANUNA İŞLENEMEYEN HÜKÜMLER` bölümünü ayrı kapsama (scope) aldık:**
   - `3238, 4734, 4735, 5018, 6136` ve `657` sayılı kanunların sonunda, sonradan çıkan başka kanunların/KHK'lerin kendi geçici maddeleri listelenir. Bunlar ayrılmazsa aynı kanun içinde birden fazla `Geçici Madde 1` oluşur ve ID çakışması yaşanır.
   - Bu bölümü otomatik tespit edip her alt başlığın kaynak kanun/KHK numarasına göre izole ID ürettik (ör. `KANUN:3238:ISLENEMEYEN:3704:GECICI_MADDE:1`, `KANUN:3238:ISLENEMEYEN:3824:GECICI_MADDE:1`).

4. **Arka değişiklik tablolarını son maddeden kestik:**
   - Kanun sonlarındaki *"EK VE DEĞİŞİKLİK GETİREN MEVZUATIN YÜRÜRLÜĞE GİRİŞ TARİHİNİ GÖSTERİR LİSTE"* başlıklarından sonrası gövde ayrıştırmasından kesilerek son maddenin (`Yürütme`) içine karışması önlendi. Bu tablolar zaten Adım 0'da yapısal olarak ayrılmış durumda ve Adım 3'te kullanılacak.

### Doğrulama Sırasında Yakalanan Gerçek Hatalar ve Çözümleri
İlk çalıştırmada `verify_step2.py` iki önemli uç durumu yakaladı:
1. **51 adet kanonik ID çakışması:**
   - `4734`, `4735`, `5018` ve `657`'de işlenemeyen hükümler başlığında `ANA` kelimesinin olmaması veya başlığın 2 satıra bölünmesi (`...ANA KANUNA İŞLENEMEYEN\n\nKANUN HÜKÜMLERİ`) ile `5018`'deki `1-` tireli alt başlık ve `657`'deki tek basamaklı `2 sayılı KHK` alt başlığı yakalandı.
   - Ayrıca `657`'nin 151. sayfasında KHK-418 ve KHK-458 tarafından eklenen **numarasız** `Ek Geçici Madde` kayıtlarının `1` numaralı maddeyle çakıştığı görüldü; numarasız maddelere `NUMARASIZ_1`, `NUMARASIZ_2` kimliği verildi.
   - *Sonuç:* 51 çakışmanın tamamı **0'a indirildi**.
2. **Türkçe `İ` harfi nedeniyle `IPTAL` durumunun kaçması:**
   - Python'da standart `"İptal".lower()` çağrısı birleşik noktalı `i\u0307ptal` ürettiği için `"iptal" in text.lower()` kontrolü `False` dönüyordu. Türkçe karakter eşlemeli `tr_lower()` fonksiyonu eklenerek AYM tarafından iptal edilen maddeler (`4734`: 1, `5018`: 2, `657`: 3 → toplam 6 iptal madde) doğru etiketlendi.

### Adım 2 Sayısal Çıktıları ve Doğrulama (`verify_step2.py`)
| Metrik | Değer |
|---|---:|
| İşlenen mevzuat sayısı | 16 / 16 |
| Çıkarılan `Kisim` düğümü | 41 |
| Çıkarılan `Bolum` düğümü | 66 |
| Çıkarılan `Madde` düğümü | **1.198** *(173 Mülga, 6 İptal, 1.019 Yürürlükte)* |
| Çıkarılan `Fikra` düğümü | **2.923** |
| Çıkarılan `Bent` düğümü | **1.349** |
| Toplam hiyerarşi düğümü (`Norm` hariç) | **5.577** |
| Kanonik ID çakışması | **0** |
| Yetim düğüm (`parent_id` geçersiz) | **0** |
| Yürürlükte olup metni boş düğüm | **0** |
| Altın örnek kontrolü (`5202`: 15 Ana + 1 Geçici, `CBK:7`: 14 Ana) | **%100 geçerli** |

---

## 6. Adım 3 – Dipnot ve Değişiklik Tarihçesi (`Degisiklik` Düğümleri)

- **Kodlar:** `src/step3_amendments.py`, `src/verify_step3.py`
- **Çıktılar:** `data/step3_amendments/*.json` (16 belge + `_summary.json`)

### Ne yaptık?
16 mevzuatın tamamında bir hükmün zaman içinde **hangi Kanun, KHK, CBK, Bakanlar Kurulu Kararı veya Anayasa Mahkemesi (AYM) kararıyla** değiştirildiğini, eklendiğini, ilga edildiğini veya iptal edildiğini 3 farklı kanaldan yapısal olarak çıkardık ve her olayı tam ilgili olduğu `Norm / Madde / Fıkra / Bent` düğümüne bağladık.

### Neden atıflardan (Adım 4) hemen önce bu adımı yaptık?
1. **Değişiklik tarihçesiyle hukuki atıfı ayırmak için:** Kanun metinlerinin içinde yüzlerce `(Değişik: 2/7/2018 - KHK/703/121 md.)` gibi parantez notu bulunur. Bunlar maddenin yürürlükteki kuralının parçası değil, *"bu maddeyi kim değiştirdi?"* tarihçesidir. Bu adımda hem bunları yapısal `AMENDED_BY / REPEALED_BY / ANNULLED_BY / ADDED_BY` ilişkisine çevirdik, hem de Adım 4 için parantezlerden arındırılmış temiz metin (`clean_texts`) ürettik.
2. **Eski tam metin kazımadan zamansal izlenebilirlik sağlamak için:** PDF'lerde eski sürümlerin tam metni olmasa da satır içi etiketler, 746 dipnot ve 42 yürürlük tablosu üzerinden tüm değişiklik tarihçesi eksiksiz olarak grafa kazandırıldı.

### Nasıl yaptık? (3 Kanal Mimarisi)
- **Kanal A – Satır içi parantez etiketleri (`inline`, 1.481 olay):** Çift sayımı önlemek için her etiket en özgül düğüm katmanında (`Bent > Fıkra > Madde`) işlendi; noktalı virgülle birleşik `(Değişik: ...; Aynen kabul: ...)` kayıtları ayrı olaylara bölündü.
- **Kanal B – Dipnotlar (`footnote`, 746 olay):** Adım 0'da ayırdığımız dipnotlar, `[FN:n]` üst simge işaretçileri, sayfa 1 başlık dipnotları, bitişik çok basamaklı üst simgeler (`1011` → `10, 11`; `202122` → `20, 21, 22`) ve tek maddeli sayfa bağlamı kullanılarak en özgül hedef düğüme eşlendi.
- **Kanal C – Arka Yürürlüğe Giriş Tabloları (`amendment_table`, 653 olay):** Adım 0'da `is_amendment_table: true` olarak ayrılan 42 tablonun veri satırları (çok sayfalı tablolardaki tekrar başlıkları elenerek) ayrıştırıldı; değiştiren norm kimliği ve yürürlüğe giriş tarihi ISO formatına çevrildi.

### Doğrulama Sırasında Yakalanan Hatalar ve Çözümleri
1. **AYM kararlarında `E.; K.` bölünme hatası:** İlk çalıştırmada `4734` içindeki `(İptal: Anayasa Mahkemesinin 25/12/2024 tarihli ve E.: 2024/85; K.: 2024/229 sayılı Kararı ile)` ifadelerinde noktalı virgül yüzünden Esas ve Karar numaraları iki ayrı olay gibi bölünmüştü. Bölme kuralı `K.` öncesindeki noktalı virgülü ayırmayacak şekilde düzeltildi → **0 bölünmüş AYM kararı**.
2. **4+ basamaklı bitişik üst simge dipnotları:** `3212` (Sayfa 5) ve `2920` (Sayfa 35) gibi belgelerde ardışık dipnot numaralarının (`1011`, `202122`, `242526`) tek üst simge bloğu halinde yapıştığı görüldü. Ardışık sayı ayrıştırma fonksiyonu (`split_sequential_fn_digits`) eklendi ve dipnotun özgül düğüme eşlenme oranı **%71,7'den %88,1'e** yükseldi (15 kanunun 12'sinde **%96–%100**; kalanların çoğu `657`'deki cetvel/tablo hücrelerinin içindeki dipnotlardır).

### Adım 3 Sayısal Çıktıları ve Doğrulama (`verify_step3.py`)
| Metrik | Değer |
|---|---:|
| Toplam çıkarılan değişiklik/dipnot olayı | **2.880** |
| Kanal dağılımı | Satır içi: **1.481**, Dipnot: **746**, Tablo: **653** |
| İşlem türü dağılımı | Değişiklik: **1.789**, Ekleme: **596**, İlga: **277**, İptal: **94**, Aynen Kabul: **57**, Açıklama: **67** |
| Değiştiren mevzuat kimliği çözümlenme (`ACIKLAMA` hariç) | **2.719 / 2.813 (%96,7)** |
| Dipnotun özgül `Madde/Fıkra/Bent` düğümüne eşlenmesi | **657 / 746 (%88,1)** |
| Geçersiz hedef düğüm / Bölünmüş AYM hatası | **0 / 0** |

---

## 7. Adım 4A – Deterministik Atıf Çıkarımı, Çözümleme ve Dış Norm Stub'ları

- **Kodlar:** `src/step4a_citations.py`, `src/verify_step4a.py`
- **Çıktılar:** `data/step4a_citations/*.json` (16 belge + `_summary.json`), `data/step4a_stub_norms.json`

### Ne yaptık?
Adım 3'te satır içi değişiklik parantezlerinden arındırdığımız temiz metinler (`clean_texts`) üzerinde, hiç LLM çağrısı yapmadan **tamamen deterministik kurallarla** hem kanun içi hem de kanunlar arası tüm hukuki atıfları çıkardık, hedef düğümlere bağladık ve veri setimizde PDF'i bulunmayan dış mevzuatlar için otomatik **dış norm stub'ları (`is_stub: true`)** oluşturduk.

### Neden önce deterministik (4A), sonra LLM (4B) şeklinde ikiye böldük?
1. **Tezde katkı analizi (ablation study):** Kural tabanlı sistemin tek başına ne kadarını çözdüğünü (%95,2) ve LLM eklendiğinde belirsiz kalan %4,8'lik dilimde ne kadar iyileşme sağlandığını tezde net sayılarla karşılaştırabilmek için.
2. **Sıfır maliyet ve tekrarlanabilirlik:** 1.389 atıfın 1.323'ü kural motoruyla milisaniyeler içinde ve %100 tekrarlanabilir biçimde çözüldü; LLM yalnızca gerçekten belirsiz kalan **66 kayıt** (ve atıf türü ince doğrulaması) için gerekecek.

### Nasıl yaptık?
Her yürürlükteki düğüm (çift sayımı önlemek için `Bent`, `Fıkra` ve fıkrasız `Madde` düzeyinde) cümlelere bölündü ve cümle içi bağlam takibiyle şu 5 katman çalıştırıldı:
1. **Numaralı dış norm tespiti:** `657 sayılı Devlet Memurları Kanunu`, `375 sayılı KHK`, `4734 ve 4735 sayılı kanunlar`, `4833 sayılı 2003 Mali Yılı Bütçe Kanunu` gibi açık atıflar.
2. **Numarasız kanun adı eşleştirme sözlüğü (alias):** Bizdeki 16 normun Adım 1'de çıkarılan adları + Türkiye'nin en sık atıf yapılan ~30 temel kanunu (`Anayasa`, `Türk Ceza Kanunu`, `Medenî Kanun`, `Borçlar Kanunu`, `İcra ve İflas Kanunu`, `Vergi Usul Kanunu` vb.).
3. **Madde / Çoklu Madde / Aralık / Fıkra / Bent çözümleme:** Tekil (`10 uncu maddesinin ikinci fıkrası`), çoklu (`6 ncı ve 9 uncu maddeleri`) ve aralık (`48 ila 52 nci maddeleri`) ifadeleri aynı cümlede geçen en son norm bağlamına göre kanonik ID'ye çevrildi; *"bu Kanunun"* ifadesi bağlamı kaynak norma sıfırladı.
4. **Konum tabanlı göreli atıflar:** Adım 2'den gelen fıkra sırası sayesinde `yukarıdaki fıkra`, `aşağıdaki fıkra`, `birinci fıkra`, `son fıkra` ve `bu maddenin (a) bendi` gibi göreli ifadeler LLM'siz doğrudan hedef ID'ye çözüldü.
5. **Kural tabanlı ön atıf türü ve kısayol kenarları:** Cümle içi anahtar kalıplarla `ISTISNA` (`EXCEPTS`), `YETKI` (`DELEGATES_TO`), `YAPTIRIM` (`SANCTIONS_BY`), `TANIM` (`DEFINES_BY`), geçici maddeden ana maddeye gidenler için `GECICI_UYGULAMA` (`TRANSITIONAL_FOR`) ve standart göndermeler için `YOLLAMA` (`REFERS_TO`) kenarları türetildi.
6. **Dış norm stub havuzu:** 16 PDF'imiz dışında kalan her mevzuat (ör. `KANUN:6183`, `ANAYASA:1982`, `KANUN:5237`, `KANUN:5434`, `KHK:190`, `KHK:375`, `KANUN:5510`) otomatik olarak `is_stub: true` etiketiyle `data/step4a_stub_norms.json` dosyasında toplandı.

### Doğrulama Sırasında Yakalanan Uç Durumlar ve Düzeltmeleri
İlk çalıştırmada 14 adet `PARTIAL_NORM_FALLBACK` (hedef madde bulunamayıp norma düşen kayıt) incelendi ve 3 sistematik eksiklik giderildi:
- **`Medeni Kanun` / `Ticaret Kanunu` kısaltması:** `2920 sayılı Kanun`'da *"Türk Medeni Kanunu"* yerine doğrudan *"Medeni Kanunun 917 nci maddesi"* şeklinde atıf yapıldığı görüldü; `Türk` ön eki opsiyonel yapılarak 5 madde atfı `KANUN:4721`'e doğru çözüldü.
- **Bütçe kanunlarındaki yıl rakamları:** `4833 sayılı 2003 Mali Yılı Bütçe Kanunu` ifadesindeki `2003` rakamı dış norm kalıbına eklendi.
- **İşlenemeyen hükümlerdeki göreli fıkra atıfları:** `ISLENEMEYEN` kapsamındaki maddelerin `yukarıdaki fıkra` / `birinci fıkra` atıflarında doğrudan tam `cur_madde_id` kullanılarak 7 göreli atıf kesinleştirildi.
- **Kalan tek `PARTIAL_NORM_FALLBACK` (1 adet):** `657 Geçici Madde 48`'in `3238 Ek Madde 2`'ye yaptığı atıf (klasördeki 3238 PDF sürümünde `Ek Madde 2` bulunmadığı için gerçek bir sürüm farkıdır ve doğru biçimde `KANUN:3238` + `needs_llm_review: true` olarak işaretlenmiştir).

### Adım 4A Sayısal Çıktıları ve Doğrulama (`verify_step4a.py`)
| Metrik | Değer |
|---|---:|
| Toplam çıkarılan atıf sayısı | **1.389** |
| Dağılım (kaynak → hedef) | Kanun içi: **772**, 16 PDF arası çapraz: **93**, Dış stub mevzuat: **459**, Belirsiz (`UNRESOLVED`): **65** |
| Benzersiz dış stub norm sayısı | **207** *(en sık: `6183`, `Anayasa`, `5237`, `5434`, `KHK:190`, `KHK:375`)* |
| Atıf türü dağılımı | `YOLLAMA`: **1.032**, `GECICI_UYGULAMA`: **212**, `ISTISNA`: **108**, `YETKI`: **25**, `YAPTIRIM`: **7**, `TANIM`: **5** |
| Deterministik çözümleme oranı | **1.323 / 1.389 (%95,2)** |
| Adım 4B (LLM) inceleme kuyruğu | **66 / 1.389 (%4,8)** |
| Geçersiz kaynak / hedef / öz-döngü hatası | **0 / 0 / 0** |
| Altın kontrol (`CBK:7`: 8/8 atıf, `KANUN:5202`: 10 atıf) | **%100 geçti** |

### 7.1. Adım 4B – LLM (`deepseek-v4.1-flash`) ile Belirsiz Atıf Çözümleme ve Tür Doğrulaması (Ablation Study)

- **Kodlar:** `src/llm_client.py`, `src/step4b_llm_citations.py`, `src/verify_step4b.py`
- **Çıktılar:** `data/step4b_citations/*.json`, `_llm_metrics.json`, `_llm_cache.json`, `data/step4b_stub_norms.json`

#### Ne yaptık ve nasıl yaptık?
Evren OpenAI-uyumlu API üzerinde muhakeme (reasoning) destekli **`deepseek-v4.1-flash`** modelini `stream=True` + disk checkpoint (`_llm_cache.json`) + `workers=2` eşzamanlılık ile yalnızca iki dar, yüksek değerli görevde çalıştırdık:
1. **Görev A (66 belirsiz atıf çözümleme):** Adım 4A'da `needs_llm_review: true` olarak ayrılan tüm 66 belirsiz göreli ifadeyi, içinde geçtikleri **tam madde metni** ve **geçerli kanonik düğüm ID listesi** ile modele verdik. Modelin önerdiği her hedef ID, 16 gerçek normun düğüm havuzuna karşı halüsinasyon kontrolünden geçirildi; *"ilgili mevzuat"* gibi tek bir kanuna işaret etmeyen genel ifadeler için modele açık **`GENERAL_NON_SPECIFIC`** seçeneği verildi.
2. **Görev B (238 nüanslı atıf türü doğrulaması):** Kural motorunun ürettiği tüm `ISTISNA / YETKI / YAPTIRIM / TANIM` adayları ile cümlesinde şart/istisna/yaptırım ipucu taşıyan `YOLLAMA` kayıtlarının hukuki atıf türü few-shot LLM sınıflandırmasıyla doğrulandı.

#### Gerçek Çözümleme Örnekleri (LLM Katkısı)
- `KANUN:4735:MADDE:2:FIKRA:1` (`"söz konusu Kanun"`) → **`KANUN:4734`** `[YOLLAMA]`
- `KANUN:4749:MADDE:14:FIKRA:1` (`"söz konusu maddede"`) → **`KANUN:4749:MADDE:7/A`** `[YOLLAMA]`
- `KANUN:5018:GECICI_MADDE:16:FIKRA:1` (`"anılan madde"`) → **`KANUN:5018:GECICI_MADDE:5`** `[YOLLAMA]`
- `KANUN:5202:MADDE:11:FIKRA:3` (`"yukarıda belirtilen esasların"`) → **`KANUN:5202:MADDE:11:FIKRA:1`** `[ISTISNA]`
- `KANUN:6136:EK_MADDE:5:FIKRA:1` (`"anılan maddelere"`) → **`KANUN:6136:MADDE:12`** `[YAPTIRIM]`
- `KANUN:657:GECICI_MADDE:34:FIKRA:2` (`"anılan madde"`) → **`KANUN:657:MADDE:78`** `[YOLLAMA]`

#### Adım 4A (Sadece Kural) vs. Adım 4B (Kural + LLM Hibrit) Karşılaştırma Tablosu
| Metrik | Adım 4A (Sadece Kural) | Adım 4B (Hibrit + DeepSeek) | Fark / Katkı |
|---|---:|---:|---|
| Toplam atıf | 1.389 | 1.389 | Aynı havuz |
| Belirsiz / çözülemeyen (`UNRESOLVED`) | 66 (%4,8) | **0 (%0,0)** | **16** gerçek hedefe çözüldü + **50** genel ifade ayrıştırıldı |
| Halüsinasyon / geçersiz hedef ID | 0 | **0** | Sıkı şema + ID doğrulama sayesinde %0 halüsinasyon |
| `YOLLAMA` | 1.032 | **1.044** | +12 *(yanlış `ISTISNA`/`YETKI` düzeltildi)* |
| `ISTISNA` | 108 | **93** | 27 yanlış `ISTISNA→YOLLAMA` temizlendi, 12 gerçek `YOLLAMA→ISTISNA` yakalandı |
| `GECICI_UYGULAMA` | 212 | **217** | +5 |
| `YAPTIRIM` | 7 | **16** | +9 *(kuralın kaçırdığı ceza/yaptırım atıfları 2,3× arttı)* |
| `YETKI` | 25 | **11** | -14 *(dar/gerçek yetki devirleri ayrıştı)* |
| `TANIM` | 5 | **8** | +3 |
| Toplam LLM tüketimi (33 çağrı) | 0 | **193.840 token** *(82.669 reasoning)* | Toplam maliyet: **0,2633 kredi** |

---

## 8. Adım 5A – Kanonik Kurumlar, Kanuni Kavramlar ve Deontik Görev/Yetki (`ASSIGNS`)

- **Kod:** `src/step5_entities.py`
- **Çıktılar:** `data/step5_entities/kurumlar.json`, `kavramlar.json`, `relations.json`, `_summary.json`

### Ne yaptık?
Temiz metinler (`clean_texts`) üzerinde kurumları, kanunların kendi `Tanımlar` maddelerinde tanımladığı hukuki kavramları ve kurumlara verilen **yetki / yükümlülük / yasak** ilişkilerini (`ASSIGNS`) deterministik olarak çıkardık.

### Neden Varlık Tekilleştirme (Entity Resolution) yaptık?
Mevzuat metinlerinde aynı kurum onlarca farklı çekim ve tarihsel adla geçer (*"Maliye Bakanlığı"*, *"Maliye Bakanlığınca"*, *"Hazine Müsteşarlığı"*, *"Hazine ve Maliye Bakanlığı"*; ya da `5202`'de *"Makam"* = Millî Savunma Bakanlığı, `CBK:7`'de *"Başkanlık"* = Savunma Sanayii Başkanlığı). Tekilleştirme yapılmasaydı aynı kurum grafta 10 ayrı düğüm olur ve GraphRAG / Leiden kümelemesi dağılırdı.
- **34 kanonik `Kurum` düğümü** oluşturuldu; 703 sayılı KHK ile yetkileri Cumhurbaşkanına devredilen **Bakanlar Kurulu** tarihsel doğruluk için ayrı düğüm olarak tutulup `[:SUCCEEDED_BY {via: "KHK:703"}]` kenarıyla `KURUM:CUMHURBASKANI`'na bağlandı.
- Tüm 9 `Tanımlar` maddesinden **120 resmî hukuki `Kavram`** (sıfır gürültü, doğrudan kanuni tanım metniyle) ve `DEFINES` kenarları çıkarıldı; kanunlar arası ortak kavramlar (`Sözleşme`, `Teklif`, `Proje`, `İhale Dokümanı`, `Yüklenici` vb.) `MENTIONS` kenarlarıyla bağlandı.
- Deontik kalıplarla **234 `ASSIGNS`** kenarı üretildi (`YETKI`: **189**, `YUKUMLULUK`: **29**, `YASAK`: **16**).

### Adım 5A Sayısal Özeti
| Metrik | Değer |
|---|---:|
| Kanonik `Kurum` düğümü | **34** |
| Kanuni `Kavram` düğümü | **120** |
| `ASSIGNS` (Yetki / Yükümlülük / Yasak) | **234** *(189 / 29 / 16)* |
| `DEFINES` / `MENTIONS` (Kurum + Kavram) / `SUCCEEDED_BY` | **126** / **3.214** *(1.207 + 2.007)* / **1** |

---

## 9. Adım 6A – Neo4j Şeması, İdempotent Yükleyici ve Çevrimdışı Graf Bütünlüğü

- **Kodlar:** `cypher/schema.cypher`, `src/step6_neo4j_load.py`
- **Çıktı:** `data/step6_graph_inventory.json`

### Ne yaptık?
- Neo4j 5.x için tüm 12 düğüm tipinin benzersizlik kısıtlarını (`CREATE CONSTRAINT ... IS UNIQUE`), sorgu indekslerini, hibrit arama için **Full-Text (BM25) indeksini** (`mevzuat_fulltext_idx`) ve Adım 7 vektör indeksi şablonunu içeren `cypher/schema.cypher` dosyasını yazdık.
- Tüm çıkarım katmanlarını tek seferde idempotent `UNWIND + MERGE` toplu sorgularıyla yükleyen ve Neo4j sunucusu olmadan da tüm düğüm/kenar uçlarını doğrulayabilen (`--dry-run`) `src/step6_neo4j_load.py` modülünü geliştirdik.
- Çevrimdışı bütünlük doğrulaması (`--dry-run`, Adım 4B çıktılarıyla güncellenmiş nihai sürüm) sonucu: **10.940 düğüm** (16 gerçek + 640 dış stub `Norm`, 1.391 `Madde`, 2.923 `Fikra`, 1.349 `Bent`, 2.880 `Degisiklik`, 1.389 `Atif`, 91 `Tablo`, 34 `Kurum`, 120 `Kavram`...) ve **19.148 kenar** üzerinde **0 kırık/eksik uçlu kenar** doğrulandı.

### 9.1. Adım 6B – Docker Neo4j 5.26 + GDS Canlı Yükleme ve Cypher Doğrulaması

- **Dosyalar:** `docker-compose.yml`, `requirements.txt`, `src/verify_step6_neo4j.py`
- **Altyapı:** `neo4j:5.26-community` + `APOC` + `Graph Data Science (GDS 2.13.15)` eklentileri, kalıcı yerel disk volume (`neo4j_data/`, git dışında) ve proje içi `.venv`.

#### Yakalanan ve Düzeltilen 2 Gerçek Mühendislik Sorunu
1. **Çapraz-norm yükleme sırası (4 hayalet stub):** İlk canlı doğrulamada `cbk_7` alfabetik olarak `kanun_657`'den önce işlendiği için 4 gerçek madde (`657 Ek Madde 41`, `657 Madde 48`, `657 Madde 152`, `5018 Madde 27`) önce geçici stub olarak açılmıştı. Yükleyici **2 geçişli** (Pass 1: tüm 16 gerçek normun hiyerarşisi → Pass 2: değişiklikler ve atıflar) yapılarak canlı/beklenen düğüm sayısı birebir **10.940 / 10.940** eşitlendi.
2. **Kenar yükleme performansı (`:Entity` indeksi):** Etiketsiz `MATCH (a {id: ...})` yerine tüm düğümlere ortak `:Entity` etiketi + `UNIQUE` kısıtı eklenerek 19.128 kenarın yüklenme süresi ~2,5 dakikadan **~12 saniyeye** (~12× hızlanma) indirildi.

#### Canlı Neo4j Doğrulama Sonuçları (`verify_step6_neo4j.py`)
- **Canlı Düğüm / Kenar (Adım 6C kalite denetimi sonrası nihai durum):** **10.973 düğüm** (16 gerçek + 640 dış stub `Norm` [466 Kanun, 118 KHK, 43 `AYMKarari`, 7 CBK, 5 BKK, 1 Anayasa], 1.385 `Madde`, 2.956 `Fikra`, 1.355 `Bent`, 2.880 `Degisiklik`, 1.389 `Atif`, 91 `Tablo`, 34 `Kurum`, 120 `Kavram`), **19.161 kenar**, **0 yetim düğüm**.
- **En çok atıf alan (merkezi) maddeler:** `657 Madde 36` (29 atıf), `657 Madde 4` (23 atıf), `657 Madde 68` (13 atıf), `4749 Madde 14` (10 atıf), `4734 Madde 13` (10 atıf).
- **Hibrit Full-Text (BM25) arama testi:** `"gizlilik dereceli proje"` sorgusu doğrudan `KANUN:5202:MADDE:6` ve `KANUN:5202:MADDE:3:FIKRA:1:BENT:C` (kanuni tanım) düğümlerini ilk sırada getirdi.

### 9.2. Adım 6C – Adım 7 Öncesi Neo4j Derin Kalite Denetimi ve Dış Stub Standardizasyonu

Adım 7'ye (GraphRAG) geçmeden önce canlı Neo4j üzerinde kapsamlı bir yapısal denetim yapıldı ve 4 önemli detay kalıcı olarak giderildi:
1. **Dış KHK/Kanun atıflarında tam hiyerarşi standardizasyonu:** Önceki yüklemede dış kanunların 34 adet fıkra/bent stub'ı doğrudan `:Madde` etiketiyle `Norm`'a bağlıydı (`KANUN:5510:MADDE:4:FIKRA:1:BENT:A`). Bunların tamamı gerçek 16 mevzuatla **birebir aynı hiyerarşi zincirine** (`:Norm -[:CONTAINS]-> :Madde -[:CONTAINS]-> :Fikra -[:CONTAINS]-> :Bent`, her katmanda `is_stub: true`) dönüştürüldü. Ayrıca 43 Anayasa Mahkemesi kararına ikincil **`:AYMKarari`** etiketi eklendi.
2. **Dış stub norm adlarının normalizasyonu:** Dış kanun/KHK adlarındaki tarih önekleri ve çekim ekleri (*"20/11/2008 tarihli ve 5812 sayılı Kanunun"* → *"5812 sayılı Kanunu"*, *"703 sayılı KHK'nin"* → *"703 sayılı KHK"*) temizlendi.
3. **Başlıklara yapışan üst simge rakamlarının temizlenmesi:** 13 maddenin başlık sonundaki ardışık dipnot rakamları (*"Tesis edilen sınıflar:2425"*, *"ön ilan232425"*) ardışık sayı kontrolüyle gerçek yıllara dokunulmadan temizlendi (`13 → 0`).
4. **Boş yürürlükte fıkra düzeltmesi ve `name` etiketleri:** Satır içi değişiklik parantezi silinince metni boşalan 4 fıkra orijinal metniyle kurtarıldı; tüm 10.973 düğüme Neo4j Browser için okunaklı `name` etiketi eklendi.

**Nihai kalite denetim tablosu (`verify_step6_neo4j.py`):**
`Yetim=0 | Eksik name=0 | Yanlış etiketli stub=0 | Kirli başlık=0 | Boş yürürlükte fıkra=0 | Non-ONLINE indeks=0`

---

## 10. Alt Operasyon – Seçici Çok-Sekmeli Dış Madde Zenginleştirme (`external_hydration/`)

- **Klasör:** `external_hydration/` (`src/e0_fetch_and_parse.py`, `e1_norms.py`, `e2_selective_slice.py`, `e3_amendments.py`, `e4_citations_hop.py`, `e4b_llm_citations.py`, `e5_entities.py`, `e6_merge_neo4j.py`)
- **Ana Çıktılar:** `external_hydration/data/frontier_log.json`, `step_e1_norms.json`, `step_e2_hierarchy.json`, `step_e3_amendments.json`, `step_e4b_citations.json`, `_e4b_metrics.json`, `step_e5_entities.json`, `step_e6_neo4j_report.json` *(ham dış PDF'ler ve tam JSON'lar disk tasarrufu için `.gitignore` kapsamındadır)*

### Neden bu alt operasyonu yaptık?
Çekirdek 16 mevzuat (15 Kanun + `CBK:7`) grafı kurulduğunda, kritik bazı maddelerin elimizde PDF'i bulunmayan dış mevzuatların belirli maddelerine atıf yaptığı görüldü. Örneğin `CBK:7 Madde 8` doğrudan **`KHK:375 Ek Madde 25-26`** ve **`5510 sayılı Kanun Madde 4/1-(a),(c)`** hükümlerine gönderme yapıyordu; bu düğümler `is_stub: true` boş yer tutucu olduğu için GraphRAG bir soruda bu atfı izlediğinde dış maddenin içeriğini okuyamayacaktı.

Buna karşılık atıf yapılan tüm 200+ dış kanunu (on binlerce alakasız maddeyi) topluca grafa gömmek savunma sanayii alan odağını bozacak ve anlamsal arama gürültüsü üretecekti. Bu yüzden **Seçici Çok-Sekmeli Zenginleştirme (Selective Multi-Hop Hydration)** stratejisi uygulandı:
1. Sadece çekirdek 16 mevzuattan doğrudan belirli madde adresiyle sekilen dış maddeler (**Hop 1**) resmi `mevzuat.gov.tr` PDF'lerinden çekilip kesildi; koca kanunun geri kalan yüzlerce maddesi alınmadı.
2. Kesilen Hop-1 maddelerinin kendi içindeki atıfları taranarak başka bir dış kanunun belirli bir maddesine sekiyorsa **Hop 2** ve **Hop 3** (`MAX_HOPS = 3`, `visited` döngü korumalı BFS) boyunca aynı şekilde sadece ilgili maddeler eklendi.
3. Kesilen her dış maddeye, çekirdek 16 mevzuata uygulanan **aynı çıkarım hattının tamamı (`E0 → E1 → E2 → E3 → E4 → E4B → E5 → E6`)** uygulandı ve canlı Neo4j'deki eski dış stub düğümler `UNWIND + MERGE` ile silinmeden tam metinli gerçek düğümlere (`is_stub: false`, `source_layer: 'external_hydrated'`, `hydration_hop: 1|2|3`) yükseltildi.

### Çok-Sekmeli Genişleme ve Yakınsama Tablosu (`frontier_log.json`)
| Sekme (Hop) | İstenen Yeni Madde | İlgili Dış Mevzuat | Kesilip Zenginleştirilen Yeni Madde | Kümülatif Zenginleştirilmiş Madde |
|---|---:|---:|---:|---:|
| **Hop 1** *(Çekirdek 16 → Dış)* | 187 | 119 | **117** *(77 mevzuattan)* | **117** |
| **Hop 2** *(Hop 1 → Dış)* | 96 | 56 | **81** | **198** |
| **Hop 3** *(Hop 2 → Dış)* | 115 | 49 | **90** | **288** *(108 dış mevzuattan)* |

*(PDF'i `mevzuat.gov.tr`'de bulunmayan eski/mülga kanunlar — ör. `5434`, `765`, `646 KHK` — kayıp olarak loglandı ve hata vermeden atlandı.)*

### Yakalanan ve Düzeltilen 3 Önemli Teknik Detay
1. **`mevzuat.gov.tr` Tertip Sırası (`1.5 → 1.4 → 1.3`):** İlk denemede 3. Tertip (`1.3.*`) 4. Tertip'ten (`1.4.*`) önce denendiği için `193` (Gelir Vergisi), `211` (TSK İç Hizmet) ve `213` (Vergi Usul) yerine 1922 tarihli eski kanun PDF'leri inmişti. Sıra **`1.5` (5. Tertip) → `1.4` (4. Tertip) → `1.3` (3. Tertip)** olarak düzeltilip doğrulandı.
2. **Kısmi Zenginleştirilmiş Normlarda Kesin Hedefin Korunması:** Hop 3 sınırında kesilmeyen bir maddenin (ör. `4046 Md.21 → 4046 Md.26`) `PARTIAL_NORM_FALLBACK` ile norm düzeyine düşmemesi için yalnızca 16 tam çekirdek norm kapalı havuz (`real_norms`) olarak tutuldu; zenginleştirilmiş dış düğümler `RESOLVED_HYDRATED` ile içe yükseltilirken Hop-4+ hedefleri tam madde ID'siyle korundu (`needs_llm_review`: `153 → 40`).
3. **LLM Doğrulaması (`E4B`) ve Sıfır Halüsinasyon:** `deepseek-v4.1-flash` (`workers=2`, `24 çağrı`, `154.611 token`, `0,2142 kredi`) ile 40 belirsiz atıftan **9'u kesin hedefe bağlandı, 31'i `GENERAL_NON_SPECIFIC`** olarak ayrıldı (**0 çözümsüz, 0 halüsinasyon**); 197 nüanslı atıftan **71'inin türü** bağlama göre düzeltildi.

### Canlı Neo4j Önce vs. Sonra Karşılaştırması (`step_e6_neo4j_report.json`)
| Metrik | Önce *(Sadece Çekirdek 16)* | Sonra *(Çekirdek 16 + Hop 1-3)* | Değişim |
|---|---:|---:|---:|
| Toplam Düğüm | 10.973 | **16.445** | **+5.472** |
| Toplam Kenar | 19.161 | **29.518** | **+10.357** |
| Tam Metinli `Norm` (`is_stub: false`) | 16 | **124** *(16 çekirdek + 108 dış)* | **+108** |
| Tam Metinli `Madde` (`is_stub: false`) | 1.198 | **1.486** | **+288** |
| Tam Metinli `Fikra` (`is_stub: false`) | 2.923 | **4.569** | **+1.646** |
| Tam Metinli `Bent` (`is_stub: false`) | 1.349 | **2.094** | **+745** |
| Toplam `Atif` / `Degisiklik` / `AYMKarari` | 1.389 / 2.880 / 43 | **2.666 / 4.029 / 67** | +1.277 / +1.149 / +24 |
| Yeni Kanuni `Kavram` / `ASSIGNS` / `MENTIONS` | 120 / 234 / 3.214 | **193 / 312 / 4.713** | +73 / +78 / +1.499 |
| Çekirdek atıflardan gerçek hedefe gidenler | 880 | **1.105** | **+225 içe yükseldi** |
| Çekirdek atıflardan dış madde/fıkra/bent stub'ına gidenler | 221 | **82** | **%62,9 azaldı** |
| `CBK:7` dış atıf çözünürlüğü | 4/8 iç, 4/8 boş stub | **8/8 (%100) tam metinli iç hedef** | `KHK:375 Ek Md.25-26`, `5510 Md.4/1-(a),(c)` doldu |

**Birleştirme Sonrası Canlı Bütünlük Doğrulaması:**
`Yetim=0 | Eksik name=0 | Yanlış etiketli stub=0 | Kirli başlık=0 | Boş yürürlükte fıkra=0 | 26/26 İndeks ONLINE`
(Full-Text BM25 testinde `"hizmet akdi işveren"` sorgusu doğrudan yeni zenginleştirilen `KANUN:5510:MADDE:4:FIKRA:1:BENT:A` düğümünü ilk sırada getirdi.)

---

## 11. Alt Operasyon – 8 Savunma Sanayii Uygulama Yönetmeliği ve Normlar Hiyerarşisi (`regulations/`)

- **Klasör:** `regulations/` (`src/r0_fetch_and_parse.py`, `r1_r2_norms_hierarchy.py`, `r3_amendments.py`, `r4_citations_and_hop.py`, `r4b_llm_citations.py`, `r5_entities.py`, `r6_merge_neo4j.py`)
- **Ana Çıktılar:** `regulations/data/manifest.json`, `step_r1_norms.json`, `step_r2_hierarchy/`, `step_r3_amendments/`, `step_r4b_citations.json`, `step_r4_ext_hydration.json`, `step_r5_entities.json`, `step_r6_neo4j_report.json`

### Neden Yönetmelikleri Ekledik ve Hiyerarşik Düzeyi Nasıl Kodladık?
Türk hukukundaki normlar hiyerarşisi gereği üst norm olan kanunlar uygulama yönetmeliklerine ad/numara ile değil *"yönetmelikte belirlenir"* biçiminde genel yetki verir; somut uygulama kuralları (ör. *Tesis/Kişi Güvenlik Belgesi*, *taşınır/taşınmaz devir*, *ön ödeme/avans*, *SGK hakediş mahsubu*, *silah üretim denetimi*) alt norm olan **Yönetmeliklerde** yer alır ve yönetmelikler dayandıkları üst kanun maddesine açıkça atıf yapar.

Bu ilişkiyi Bilgi Grafında açık ve sorgulanabilir kılmak için:
1. Tüm `Norm` düğümlerine açık **`norm_seviyesi`** alanı eklendi: **Anayasa (`1`) → Kanun/KHK (`2`) → CBK/BKK (`3`) → Yönetmelik (`4`)** *(ve yargı denetimi `AYMKarari = 0`)*.
2. 8 yönetmelik ikincil **`:Yonetmelik`** etiketiyle yüklendi ve dayandıkları üst kanun/maddelere **16 adet `(:Yonetmelik)-[:IMPLEMENTS]->(:Norm|:Madde)`** kenarı kuruldu.
3. Güncellik denetimi sırasında iki yönetmeliğin yakın tarihli Cumhurbaşkanı Kararlarıyla yenilendiği tespit edildi: `2006/11545` **Taşınır Mal Yönetmeliği** → 2024 tarihli **`9014` sayılı CB Kararı** (`RG: 32688`); `2005/9913` **Ön Ödeme Usul ve Esasları Hakkında Yönetmelik** → 15.03.2025 tarihli **`9600` sayılı CB Kararı** (`RG: 32842`). Yürürlükteki güncel resmî metinler alınıp eski karar numaraları `aliases` olarak eklendi.

### 8 Yönetmelik ve Üst Kanun Bağlantıları (`IMPLEMENTS`)
| Yönetmelik ID | Adı | Kaynak | Madde / Fıkra / Bent | Dayanak (`IMPLEMENTS`) |
|---|---|---|---:|---|
| `YONETMELIK:2007_11994` | Harp Araç ve Gereçleri... Sanayi Kuruluşları Denetimi Yön. | PDF (`3.5.200711994`) | 28 / 120 / 71 | `KANUN:5201` (`Md.9`) |
| `YONETMELIK:27601` | Savunma Sanayii Güvenliği Yönetmeliği *(MevzuatNo 14009)* | HTM (`7.5.14009`) | 25 / 81 / 118 | `KANUN:5202` (`Md.13`) |
| `YONETMELIK:9014` | Taşınır Mal Yönetmeliği *(eski `2006/11545`)* | PDF (`21.5.9014`) | 44 / 146 / 103 | `KANUN:5018` (`Md.44`) |
| `YONETMELIK:91_1779` | Ateşli Silahlar ve Bıçaklar ile Diğer Aletler Hakkında Yön. | PDF (`21.5.911779`) | 90 / 271 / 198 | `KANUN:6136`, `3684 Geç.Md.1` |
| `YONETMELIK:9600` | Ön Ödeme Usul ve Esasları Hakkında Yön. *(eski `2005/9913`)* | PDF (`21.5.9600`) | 21 / 74 / 27 | `KANUN:5018` (`Md.35`) |
| `YONETMELIK:21549` | TSK Stratejik Hedef Planı Avans ve Kredi İşlemleri Yön. *(5914)* | HTM (`7.5.5914`) | 15 / 35 / 7 | `KANUN:3833` |
| `YONETMELIK:26315` | Kamu İdarelerine Ait Taşınmazların Tahsis ve Devri Yön. *(10691)* | HTM (`7.5.10691`) | 32 / 74 / 235 | `KANUN:5018`, `178` |
| `YONETMELIK:2008_14174` | SGK Prim ve İdari Para Cezası Borçlarının Hakedişlerden Mahsubu Yön. | PDF (`3.5.200814174`) | 14 / 32 / 12 | `KANUN:5510` (`Md.90`) |
| **TOPLAM (8 Yönetmelik)** | | **5 PDF + 3 HTM** | **269 / 833 / 771** *(0 çakışma)* | **16 `IMPLEMENTS` kenarı** |

### Yönetmeliklerden Seken Maks. 3 Sekme Dış Madde Zenginleştirmesi (`R4` + `R4B` + `R5`)
- **BFS Genişleme (Hop 1 → 2 → 3):** Yönetmeliklerden elimizde henüz bulunmayan dış kanun maddelerine giden atıflar takip edilerek **Hop 1: 18 madde** *(başta `7315` Güvenlik Soruşturması Kanunu, `4458` Gümrük Kanunu, `5510 Md.90`)* → **Hop 2: +11 madde** → **Hop 3: +19 madde** olmak üzere **18 yeni dış mevzuattan 48 madde, 199 fıkra, 137 bent, 170 değişiklik** daha seçici olarak eklendi.
- **R4B LLM Doğrulaması (`deepseek-v4.1-flash`):** `13 çağrı`, `66.029 token` (`23.425` reasoning), `0,0836 kredi`; **22 belirsiz atıftan 5'i kesin hedefe bağlandı, 17'si `GENERAL_NON_SPECIFIC`** olarak ayrıldı (**0 çözümsüz, 0 halüsinasyon**); **82 nüanslı atıftan 27'sinin türü** düzeltildi.
- **R5 Varlık Çıkarımı:** 1.916 aktif düğümden **113 yeni resmî kavram**, **142 `DEFINES`**, **30 `ASSIGNS`** (`26 YETKI`, `4 YUKUMLULUK`), **3.918 `MENTIONS`** kenarı çıkarıldı.

### İP1 Nihai Canlı Neo4j Bilgi Grafı Envanteri (`step_r6_neo4j_report.json`)
| Metrik | Çekirdek 16 | + Dış Hop 1–3 | **Nihai İP1 (+ 8 Yönetmelik & Hop 1–3)** |
|---|---:|---:|---:|
| Toplam Düğüm | 10.973 | 16.445 | **19.922** |
| Toplam Kenar | 19.161 | 29.518 | **38.058** |
| Tam Metinli `Norm` (`is_stub: false`) | 16 | 124 | **144** *(16 Kanun/CBK + 8 Yönetmelik + 120 Dış)* |
| Tam Metinli `Madde` / `Fikra` / `Bent` | 1.198 / 2.923 / 1.349 | 1.486 / 4.569 / 2.094 | **1.803 / 5.601 / 3.002** |
| `Atif` / `Degisiklik` / `IMPLEMENTS` | 1.389 / 2.880 / 0 | 2.666 / 4.029 / 0 | **3.051 / 4.575 / 16** |
| `Kurum` / `Kavram` / `ASSIGNS` | 34 / 120 / 234 | 34 / 193 / 312 | **34 / 306 / 342** |

**Nihai İP1 Bütünlük Doğrulaması:** `Yetim=0 | Eksik name=0 | Yanlış stub=0 | Kirli başlık=0 | Boş yürürlükte fıkra=0`
**Manuel Örneklem Doğrulama Şablonu:** `docs/IP1_ELLE_DOGRULAMA_ORNEKLEMI.md` (`30 Madde + 50 Atıf`, tabakalı rastgele örneklem `seed=2026`, CSV dosyaları `data/ip1_manual_audit_*.csv`).

---

## 12. İş Paketi 2 (İP2) – 5.000 Soruluk Veri Seti, 4 Senaryolu Dayanıklılık Kümesi ve İP4 LoRA Üçlüleri (`ip2_dataset/`)

- **Klasör:** `ip2_dataset/` (`src/evren_async.py`, `dashboard_server.py`, `d0_pools_and_embed.py`, `d1_generate_qa.py`, `d2_validate_dedup.py`, `d3_robustness.py`, `d4_human_export.py`, `run_ip2.py`)
- **Ana Çıktılar:** `dataset_qa_5000.jsonl`, `dataset_robustness_test_500.jsonl`, `dataset_ip4_lora_train_12000.jsonl`, `dataset_ip4_lora_val_1500.jsonl`, `d4_human_audit_gold_test_500.csv`, `d4_human_audit_train_spot_200.csv`, `_ip2_summary.json`
- **Canlı İzleme & İnsan Onay Paneli:** `http://localhost:8765` (`dashboard_server.py`, sıfır dış bağımlılık) ve kesintisiz kaldığı yerden devam eden `run_ip2.py --resume` orkestratörü.

### Metodolojik Tasarım ve Sıfır Veri Sızıntısı İlkeleri
1. **Madde-Grubu Bazlı Sızıntısız Bölünme (`D0`):** Yalnızca çekirdek 16 SS Kanun/CBK + 8 SS Yönetmeliğindeki **1.249 yürürlükteki aktif madde** (`source_layer IN ['core', 'regulation']`) tabakalı rastgele (`seed=2026`) biçimde ayrık `Train (%80) / Val (%10) / Test (%10)` kümelerine ayrıldı. Dış zenginleştirilmiş maddeler (`KHK:375`, `5510`, `7315`, `4458` vb.) yalnızca **atıf hedefi** olarak yer aldı; böylece tüm veri seti %100 savunma sanayii ve kamu tedarik odağında tutuldu.
2. **Hedef Madde Spoiler Yasağı ve Birebir Kanıt Doğrulaması (`D1`):** `multi_hop` ve `law_regulation` sorularında atıf yapılan hedef madde/yönetmelik numarasının soruda kopya verilmesi yasaklandı; her cevap için metinden birebir `evidence_quote` ve kanonik `gold_node_ids` zorunlu tutuldu. EVREN yoğunluk limitine (`4` global eşzamanlı istek) tam uyumlu 3 model ailesi (`deepseek-v4.1-flash`, `gemma-4-31b`, `qwen3.8-flash-next`, `thinking: False` + prefix caching) ile **5.992 ham soru adayı** kayıpsız JSONL checkpoint üzerinden üretildi.
3. **3-Aile Çapraz Jüri Uzlaşısı ve Embedding Dedup (`D2`):** Aile yanlılığını sıfırlamak için **hiçbir model kendi ürettiği soruyu puanlamadı** — her soru kendisini üretmeyen **diğer iki farklı model ailesi** tarafından bağımsız değerlendirildi (**11.984 puanlama**, `4.857` ham çift-aile uzlaşı). Ardından `qwen3-embedding-8b` (`1024-dim`) ile `>0,92` kosinüs benzerlikli **663 yakın kopya** elendi (`5.329` benzersiz soru) ve en yüksek puanlı **net 5.000 soru** seçildi (**%90,92 çift-aile uzlaşı**).
4. **4 Senaryolu Dayanıklılık Test Kümesi + İP4 LoRA Üçlüleri (`D3`):** Neo4j'deki 9.222 aktif düğümün `qwen3-embedding-8b` vektörleri ve `EXCEPTS`/`MULGA` kenarları kullanılarak, yalnızca `test` split sorularından **500 Dayanıklılık Gold Test (`4 × 125`)** ve `train`/`val` sorularından İP4 LoRA/QLoRA ince ayarı için **12.000 Train + 1.500 Val** dengeli `(soru, parça, DOGRU|BELIRSIZ|YANLIS)` üçlüsü üretildi.

### İP2 Sayısal Özeti (`_ip2_summary.json`)
| Veri Seti / Metrik | Değer | Kırılım / Detay |
|---|---:|---|
| **Ana QA Veri Seti (`dataset_qa_5000.jsonl`)** | **5.000** | `Train: 4.000` · `Val: 500` · `Gold Test: 500` |
| **Kategori Dağılımı (6 Kategori)** | **5.000** | `multi_hop: 1.249` · `single_article: 1.015` · `law_regulation: 999` · `abstention: 750 (%15,0)` · `definition: 500` · `authority_temporal: 487` |
| **Çapraz-Aile Jüri Uzlaşısı (`D2`)** | **%90,92** | `11.984` bağımsız puanlama · `663` kopya temizlendi (`>0,92` kosinüs) |
| **Üretici Model Dağılımı** | **3 Aile** | `gemma-4-31b: 2.509` · `deepseek-v4.1-flash: 1.741` · `qwen3.8-flash-next: 750` |
| **Dayanıklılık `Gold Test` (`dataset_robustness_test_500.jsonl`)** | **500** | `wrong_chunk: 125` · `missing_chunk: 125` · `conflicting_chunk: 125` · `irrelevant_result: 125` (`YANLIS: 250`, `BELIRSIZ: 250` \| `GRAPH_RE_RETRIEVE: 313`, `REFINE_AND_ANSWER: 125`, `ABSTAIN: 62`) |
| **İP4 LoRA Eğitim / Doğrulama Üçlüleri** | **12.000 / 1.500** | Train: `DOGRU 3.400`, `BELIRSIZ 4.000`, `YANLIS 4.600` · Val: `DOGRU 425`, `BELIRSIZ 500`, `YANLIS 575` |
| **İnsan Kontrol Paketleri (`D4`)** | **700** | `d4_human_audit_gold_test_500.csv` (%100 Gold Test) + `d4_human_audit_train_spot_200.csv` (%5 Train spot) + canlı panel onayı |
| **Toplam EVREN Tüketimi (`D0 + D1 + D2 + D3`)** | **7,83 CR** | `2.982 çağrı` · `10.633.587 token` *(1.407.168 önbellek)* · `0` veri kaybı |

---

## 13. Tez İş Paketleri (İP1–İP6) Durum Özeti

*Son güncelleme: 2026-12-09 | Canlı Neo4j: `bolt://localhost:7687` (`neo4j / 123`, `19.922 düğüm, 38.058 kenar`)*

| İş Paketi | Durum | Özet / Sıradaki Adım |
|---|---|---|
| **İP1 – Mevzuat Bilgi Grafı** | **TAMAMLANDI** | 16 çekirdek Kanun/CBK + 8 Yönetmelik (`:Yonetmelik`, `norm_seviyesi=4`, `IMPLEMENTS`) + seçici 3-hop 120 dış mevzuat (336 madde) = **19.922 düğüm, 38.058 kenar, 0 anomali**. |
| **İP2 – Veri Seti & Dayanıklılık Test Kümesi** | **TAMAMLANDI** | **5.000 doğrulanmış QA** (`%15` bilgi yetersiz, `%90,92` 3-aile çapraz uzlaşı) + **500 Dayanıklılık Gold Test (`4×125`)** + **12.000/1.500 İP4 LoRA üçlüsü** + insan doğrulama CSV & canlı panel (`7,83 CR`). |
| **İP3 – Temel Sistemler & İlk Karşılaştırma** | **Sıradaki Adım** | Çoklu embedding adaylarıyla Klasik Vektör RAG vs. Neo4j GraphRAG (`GDS Leiden` + atıf/hiyerarşi yürüyüşü) karşılaştırması (`500 Gold Test` üzerinde). |
| **İP4 – Türkçe Erişim Değerlendirici Modeli** | Bekliyor | EVREN `laya`/`clef` + sıfır-atış LLM'ler vs. `12.000` üçlüyle LoRA/QLoRA ince ayarlı değerlendirici (`DOGRU / BELIRSIZ / YANLIS`). |
| **İP5 – Kendini Düzelten Graph-CRAG + Self-RAG Prototipi** | Bekliyor | Self-RAG kapıları + CRAG değerlendirici & süzme + graf içi kenar yürüyüşü + `bilgi yetersiz` öğreten LoRA cevap üretici. |
| **İP6 – Doğruluk–Maliyet Analizi** | Bekliyor | Aksiyon Precision/Recall/F1, aşırı düzeltme/kaçırma, token–gecikme maliyeti ve ayrı deney koşulu olarak harici kaynak araması (`mevzuat.gov.tr`). |








