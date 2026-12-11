# IP1 / Adım 4b-5: LLM Atıfları ve Varlık Çıkarımı Denetim Raporu

## Özet
- **Genel sağlık:** Kural+LLM hibrit mimari ve deterministik varlık çıkarımı temel olarak çalışıyor (1.389 atıf, 34 kurum, 120 kavram üretilmiş; API anahtarı sızıntısı yok), ancak hem Adım 4B hem Adım 5'te **sessiz veri kaybına ve ciddi anlamsal bozulmaya yol açan P0 mantık hataları** mevcut.
- **En kritik risk 1 (Adım 4B – sessiz veri kaybı):** Prompt ile doğrulayıcı arasındaki sözleşme uyumsuzluğu nedeniyle LLM'in doğru çözdüğü **10/10 `EXTERNAL_STUB` atfının tamamı** (9'u geçerli dış kanun/KHK ID'li) sessizce `GENERAL_NON_SPECIFIC` olarak ezilmiş; `data/step4b_stub_norms.json` Adım 4A ile bayt-bayt aynı kalmıştır.
- **En kritik risk 2 (Adım 4B – maskelenen halüsinasyon):** `validate_llm_target` içindeki `UNRESOLVED` dönüş yolu 16 gerçek norm için erişilemez ölü koddur; hatalı/uydurma madde ID'leri sessizce üst düğüme/norma indirilerek `llm_hallucination_rejected: 0` raporlanmaktadır.
- **En kritik risk 3 (Adım 5 – `ASSIGNS` ve `Kurum` bozulması):** Deontik kenar çıkarımında özne/rol analizi olmadığından **`ASSIGNS {tur: "YASAK"}` kenarlarının 16/16'sı (%100) yanlış pozitiftir**; `KURUM:CUMHURBASKANI` eşleşmelerinin **47/287'si (%16,4)** yalnızca `"Cumhurbaşkanlığı Kararnamesi"` ibaresinden kaynaklanmaktadır.
- **Maliyet/performans ve kapsama:** Adım 4B yalnızca 33 çağrı için **57 dakika (3.426 sn)** sürmüş ve üretim tokenlarının **%86,5'i** (`82.669 / 95.603`) `reasoning_tokens` olarak harcanmıştır. Adım 5, `KANUN:2920:MADDE:3` (0/6) ve `KANUN:657:MADDE:147` (0/11) tanım maddelerini tamamen kaçırmaktadır.

## Bulgular

### [P0] `EXTERNAL_STUB` çözümlerinin tamamı sessizce `GENERAL_NON_SPECIFIC` olarak eziliyor
- Konum: `src/step4b_llm_citations.py:78-80`, `src/step4b_llm_citations.py:118-119`, `data/step4b_citations/_llm_cache.json`, `data/step4b_stub_norms.json`
- Kanit: `SYSTEM_PROMPT_RESOLVE` (satır 80) dış norm için yalnızca `resolution="EXTERNAL_STUB", target_norm_id="KANUN:2004"` ister, `target_id` doldurulmasını belirtmez. Önbellekteki (`_llm_cache.json`) 10 `EXTERNAL_STUB` kaydının tamamında `target_id: null` dönmüş; 9'unda geçerli `target_norm_id` (`KANUN:6183` x3, `KHK:375` x2, `KANUN:2004`, `KANUN:2377`, `KANUN:3659`, `KHK:241`) üretilmiştir (ör. `ATIF:KANUN:2920:77` -> `target_norm_id: "KANUN:2004"`). Ancak `validate_llm_target` satır 118 `if resolution == "GENERAL_NON_SPECIFIC" or not target_id:` koşuluyla `target_id=None` olan bu 10 kaydın hepsini `GENERAL_NON_SPECIFIC` döndürür. Sonuç: `RESOLVED_STUB_LLM=0`, `ablation.ambiguous_general_non_specific=50` (gerçekte 40), `step4a_stub_norms.json == step4b_stub_norms.json` (ikisi de 55.677 bayt).
- Etki: LLM'in başarıyla çözdüğü 9 gerçek dış mevzuat atfı sessizce atılmakta, Adım 6 Neo4j grafında (`GENERAL_NON_SPECIFIC` atlandığı için) dış atıf kenarları kaybolmakta ve ablation metrikleri yanlış raporlanmaktadır.
- Onerilen duzeltme: `validate_llm_target` içinde `target_id` boşsa `target_norm_id` yedek olarak kullanılmalı ve prompt güncellenmelidir:
```python
if resolution == "GENERAL_NON_SPECIFIC":
    return "GENERAL_NON_SPECIFIC", "GENERAL_NON_SPECIFIC", "GENERAL_NON_SPECIFIC", False, True
tid = (target_id or target_norm_id or "").strip().upper()
if not tid:
    return "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", False, False
```
- Duzeltme eforu: S

### [P0] `validate_llm_target` 16 gerçek normda halüsinasyon reddini imkânsızlaştırıyor (erişilemez kod)
- Konum: `src/step4b_llm_citations.py:132-150`, `src/step4b_llm_citations.py:198`, `data/step4b_citations/kanun_657.json`
- Kanit: Satır 198 `vset = {n["norm_id"]} | ...` ile her gerçek normun kendi ID'sini `valid_nodes_by_norm[tnid]` içine ekler. Satır 143-145'te `if tnid in vset: return tnid, tnid, "RESOLVED_LLM_NORM", False, True` her zaman doğru olduğundan satır 145 (`return "UNRESOLVED", ..., False`) **16 gerçek norm için ölü koddur**. Dış normlarda da satır 148-150 daima `ok=True` döner. Veri kanıtı:
  - `ATIF:KANUN:657:426`: LLM `KANUN:657:MADDE:EK:34:FIKRA:2` döndü (gerçek düğüm `KANUN:657:EK_MADDE:34:FIKRA:2` mevcut!) -> sessizce `KANUN:657` (`RESOLVED_LLM_NORM`) oldu.
  - `ATIF:KANUN:657:466`: LLM `KANUN:3238:MADDE:EK:2:FIKRA:1` döndü (`KANUN:3238`'de `EK_MADDE:2` yok!) -> reddedilmek yerine `KANUN:3238` (`RESOLVED_LLM_NORM`) oldu.
  - `ATIF:KANUN:657:219`: LLM `KANUN:657:MADDE:4:FIKRA:B` döndü -> `KANUN:657:MADDE:4` (`RESOLVED_LLM_PARENT`) oldu.
  - Ayrıca `tid` ile `tnid` çelişirse (ör. `tid="KANUN:657:MADDE:999"`, `tnid="KANUN:9999"`), `tnid not in real_norms` dalına düşüp satır 148'den stub olarak geçer.
- Etki: `"0 halüsinasyon hedef"` iddiası yapaydır; şema hatası veya var olmayan madde önerisi tespit edilmeyip kaba norm-düzeyi kenara indirgenerek hassasiyet kaybedilir.
- Onerilen duzeltme: `SYSTEM_PROMPT_RESOLVE` içine `EK_MADDE`, `GECICI_MADDE`, `EK_GECICI_MADDE`, `BENT` ID şeması eklenmeli; `validate_llm_target` içinde `MADDE:EK:X` -> `EK_MADDE:X` normalizasyonu yapılmalı; hedef madde mevcut değilse norm düzeyine inmek yerine `ok=False` (ret) dönülmeli ve `tid.startswith(tnid)` tutarlılığı zorunlu kılınmalıdır.
- Duzeltme eforu: M

### [P0] Adım 5 `ASSIGNS` çıkarımında özne analizi yok: `YASAK` kenarlarının %100'ü yanlış pozitif
- Konum: `src/step5_entities.py:335-361`, `src/step5_entities.py:553-599`, `data/step5_entities/relations.json`
- Kanit: Cümlede geçen **tüm** kurumlara ilk eşleşen deontik kip (`YASAK > YETKI > YUKUMLULUK`) körü körüne atanmaktadır:
  - **16/16 (%100) `YASAK` kenarı hatalıdır:** `KANUN:6136:MADDE:2:FIKRA:1` yasaktan *muaf tutulan* 5 kuruma (`MSB`, `SSB`, `JANDARMA`, `EMNIYET`, `MIT`) `YASAK` atar; `KANUN:2920:MADDE:132:FIKRA:4` ve `138:FIKRA:2` Ulaştırma Bakanlığının `"uçuştan men edilir"` yetkisini `YASAK` olarak yazar; `KANUN:4734:MADDE:59:FIKRA:4` ve `4735:MADDE:27` ihalelerden yasaklananların bildirildiği `KAMU_IHALE_KURUMU`'na `YASAK` atar; `KANUN:5018:MADDE:72:FIKRA:1` ve `KANUN:657:MADDE:10:FIKRA:3` `"Cumhurbaşkanlığı kararnameleri"` geçtiği için `CUMHURBASKANI`'na `YASAK` atar.
  - **85/234 (%36,3) `ASSIGNS` kenarı** 31 çok-kurumlu cümleden toplu çoğaltılmıştır (ör. `CBK:7:MADDE:5:FIKRA:2` `"Komitenin sekretarya hizmetlerini Başkanlık yürütür"` cümlesi hem `SSB` hem `ICRA_KOMITESI`'ne `YETKI` atar).
  - `YUKUMLULUK` içinde `"tabidir"` (satır 357) hem kanun adına (`KANUN:4749:MADDE:7/A:FIKRA:1` -> `"1211 sayılı TCMB Kanunu ... tabidir"` -> `TCMB`'ye `YUKUMLULUK`) hem yetki iznine (`KANUN:2920:MADDE:6:FIKRA:2` -> `"Ulaştırma Bakanlığının iznine tabidir"` -> `YUKUMLULUK`) yanlış atanır.
  - Satır 569 `break` nedeniyle aynı cümlede hem `YETKI` hem `YASAK` varsa yalnızca `YASAK` kaydedilir.
- Etki: Bilgi grafındaki kurum yetki/yükümlülük/yasak ilişkileri ciddi biçimde kirlenmekte, bu kenarlardan beslenen IP2 `authority_temporal` QA havuzuna hatalı kurumsal rol taşınma riski doğmaktadır.
- Onerilen duzeltme: Kurum-yüklem yakınlık/özne penceresi (ör. `<KURUM>[^.,;]{0,60}(?:yetkilidir|yükümlüdür|yapamaz)` ve edilgen/ajan eki `-(n)ca/tarafından` ayrımı) uygulanmalı; `"iznine tabidir"`/`"men edilir"`/`"yasaklanması ... istenir"` kalıpları `YASAK`/`YUKUMLULUK` yerine `YETKI`ye veya harici istisnaya alınmalı; kanun adları (`\d+\s+sayılı ... Kanun`) eşleşme öncesi maskelenmelidir.
- Duzeltme eforu: L

### [P0] `KURUM:CUMHURBASKANI` eşleşmelerinin %16,4'ü `"Cumhurbaşkanlığı Kararnamesi"` yanlış pozitifidir
- Konum: `src/step5_entities.py:57`, `data/step5_entities/relations.json`, `data/step5_entities/kurumlar.json`
- Kanit: `r"\bCumhurbaşkan(?:ı|lığı|ınca|ının|ına|ından|lık)\w*\b"` deseni bir norm türü olan `"Cumhurbaşkanlığı Kararnamesi"` / `"Cumhurbaşkanlığı kararnameleri"` ibaresini kurum olarak yakalar. `data/step5_entities/relations.json` taramasında `KURUM:CUMHURBASKANI` için **287 `MENTIONS_KURUM` kenarının 47'si (%16,4)** ve **2 `ASSIGNS (YASAK)` kenarı** yalnızca `"Cumhurbaşkanlığı Kararnamesi"` geçen düğümlerden üretilmiştir (ör. `CBK:7:MADDE:1:FIKRA:1`, `CBK:7:MADDE:2:FIKRA:1`, `CBK:7:MADDE:13:FIKRA:1`, `KANUN:2886:MADDE:52:FIKRA:2`, `KANUN:5018:MADDE:72:FIKRA:1`).
- Etki: `KURUM:CUMHURBASKANI` derece/merkezilik metrikleri şişmekte ve norm türüne yapılan yollamalar yürütme organına atfedilmektedir.
- Onerilen duzeltme: Negatif ileri-bakış (negative lookahead) ile `"Kararname"` ve `"Strateji ve Bütçe"` tamlamaları hariç tutulmalıdır:
```python
r"\bCumhurbaşkan(?:ı|lığı(?!\s+(?:Kararname|Strateji\s+ve\s+Bütçe)\w*)|ınca|ının|ına|ından|lık(?!\s+Kararname\w*))\w*\b"
```
- Duzeltme eforu: S

### [P1] Adım 5 iki tam tanım maddesini (`2920 m.3` ve `657 m.147`) tamamen kaçırıyor
- Konum: `src/step5_entities.py:384`, `src/step5_entities.py:393`, `data/step5_entities/kavramlar.json`
- Kanit:
  - `KANUN:2920:MADDE:3` (`baslik="Tanımlar"`, 6 aktif bent): Bentler `'"Türk Hava Sahası" terimi: ...'` ve `'“Devlet Hava Aracı” terimi: ...'` şeklinde tırnak ile başlar. Satır 384 `def_pattern` karakter sınıfı `"`, `“`, `”` içermediğinden **0/6** kavram çıkarılmıştır.
  - `KANUN:657:MADDE:147` (`baslik="Deyimler"`, 11 aktif bent: `Aylık`, `Sözleşmeli ücreti`, `Gündelik`, `Ödül`, `Temsil giderleri`, `İş güçlüğü zammı` vb.): Satır 393 yalnızca `"tanım" in tr_lower(baslik)` baktığından **0/11** kavram çıkarılmıştır.
  - Ek olarak `KANUN:2920:MADDE:133` (`İşletmenin tanımı`) iki nokta/noktalı virgül içermeyen anlatımsal tanım olduğu için `0` kavram üretmiştir.
- Etki: Sivil Havacılık (2920) ve Devlet Memurları (657) kanunlarının resmî terimleri bilgi grafında `Kavram` düğümü ve `DEFINES` kenarı olarak hiç yer almamaktadır.
- Onerilen duzeltme: Satır 393 `"tanım"` yanında `"deyim"`/`"kısaltma"` başlıklarını da kapsamalı; satır 384 `def_pattern` tırnakları ve opsiyonel `"terimi"` sonekini kabul edip temizlemelidir:
```python
if any(k in tr_lower(m.get("baslik") or "") for k in ("tanım", "deyim", "kısaltma"))
# def_pattern içinde baş/son tırnak ve "terimi" temizliği:
raw_term = re.sub(r'\s+terimi$', '', raw_term, flags=re.I).strip(' "“”\' ,.-–')
```
- Duzeltme eforu: S

### [P1] Kavram `MENTIONS` eşleştirmesinde kanunlar arası anlam kayması, önek çakışması ve öz-atıf gürültüsü
- Konum: `src/step5_entities.py:470-484`, `src/step5_entities.py:600-613`, `data/step5_entities/kavramlar.json`, `data/step5_entities/relations.json`
- Kanit: Her kanuni tanım tüm 16 kanunda `\b<term>\w*` ile global aranmaktadır:
  - `KAVRAM:TASIMA` (`KANUN:2886` Devlet İhale Kanunu tanımı): **121** eşleşmenin **110'u (%91)** 2886 dışındadır — `KANUN:6136`'da **33** ("ateşli silah taşıma ruhsatı"), `KANUN:2920`'de **49** (hava taşımacılığı), `KANUN:657`'de **14**.
  - `KAVRAM:MUSTESAR` (`KANUN:4749` Hazine Müsteşarı): `\bMüsteşar\w*` deseni `"Müsteşarlık"` kelimesini de yakalar -> `KAVRAM:MUSTESARLIK` geçen **82/82 (%100)** düğüm aynı anda `KAVRAM:MUSTESAR` ile de eşleşmiştir; ayrıca `KANUN:3238`'de 13 ("Savunma Sanayii Müsteşarlığı") ve `KANUN:657`'de 17 yanlış bağlantı oluşmuştur.
  - `DEFINES` üreten **126 düğümün 104'ü (%82,5)** aynı kavrama gereksiz yere ikinci bir `MENTIONS` kenarı da açmaktadır.
  - `STOP_SINGLE_CONCEPTS` yüzünden **17/120** kavram `mention_count=0` kalırken (`İhale`, `İdare`, `Kurum`, `Mal`, `Hizmet`), `"Müsteşar"`, `"Müsteşarlık"`, `"Taşıma"`, `"Proje"` listede yoktur.
- Etki: Çok-atlamalı (multi-hop) graf sorgularında `6136` (silah) ile `2886` (ihale) veya `3238` (SSB) ile `4749` (Hazine) arasında sahte köprüler oluşmaktadır.
- Onerilen duzeltme: Tek kelimeli genel/kanun-özgü kavramlar (`Taşıma`, `Müsteşar`, `Müsteşarlık`, `Proje`, `Sözleşme`, `Teklif`) yalnızca tanımlandıkları norm (veya atıf yapan kardeş norm, ör. `4734->4735`) içinde eşleştirilmeli; `\bMüsteşar\w*` gibi önek çakışmaları için en uzun eşleşme (longest-match) veya morfolojik sınır (`Müsteşar(?:ı|ın|a|ca|lık dışı)`) kullanılmalı; `(source_id, target_id) in defines_pairs` iken `MENTIONS` atlanmalıdır.
- Duzeltme eforu: M

### [P1] Kurum varlık çözümlemesinde yüksek kapsam boşlukları ve sözlük tutarsızlıkları
- Konum: `src/step5_entities.py:51-332`, `data/step5_entities/kurumlar.json`
- Kanit:
  - Norm-içi kısaltmalar yalnızca `CBK:7`, `KANUN:3238`, `KANUN:5202` için tanımlıdır. Diğer kanunlarda büyük eksik yakalama (recall kaybı) vardır: `KANUN:4734`'te `"Kurum"` geçen **88/95** düğüm `KURUM:KAMU_IHALE_KURUMU`'na, `"Kurul"` geçen **36/41** düğüm `KURUM:KAMU_IHALE_KURULU`'na (`assigns=0`) bağlanmamıştır; `KANUN:4749`'da `"Müsteşarlık"` geçen **69/95** düğüm ve `KANUN:5018`'de `"Bakanlık"` geçen **32/95** düğüm `KURUM:HAZINE_VE_MALIYE_BAKANLIGI`'na bağlanmamıştır.
  - Metinde sık geçen kurumlar sözlükte yoktur: `Sosyal Güvenlik Kurumu` (**32** aktif düğüm), `Başbakanlık/Başbakan` (**25** aktif düğüm — satır 56'da `KURUM:CUMHURBASKANI.eski_adlar` içinde listelenmesine karşın regex deseni ve `SUCCEEDED_BY` düğümü yok), `Ticaret Bakanlığı` (**9**), `Çalışma ve Sosyal Güvenlik Bakanlığı` (**4**), `Tarım/Orman Bakanlığı` (**4**).
  - `KURUM:DEVLET_PERSONEL_BASKANLIGI` (Mülga, 53 eşleşme) için `SUCCEEDED_BY` kenarı tanımlanmamış; 5 bakanlıkta (`Adalet`, `Millî Eğitim`, `Sağlık`, `Sanayi ve Teknoloji`, `Çevre`) `Bakan\w*` deseni eksikken diğer bakanlıklarda mevcuttur.
- Etki: İhale (`4734/4735`), borçlanma (`4749`) ve kamu maliyesi (`5018`) kanunlarındaki ana sorumlu kurumların yetki ve geçiş yoğunluğu ciddi biçimde eksik ölçülmektedir.
- Onerilen duzeltme: `4734/4735` (`Kurum`/`Kurul`), `4749` (`Müsteşarlık`) ve `5018` (`Bakanlık`) için `norm_scoped_patterns` (negatif geri-bakışla başka kurum tamlamalarını dışlayarak) eklenmeli; `KURUM:SGK` ve tarihsel `KURUM:BASBAKANLIK` (`SUCCEEDED_BY -> CUMHURBASKANI`) tanımlanmalıdır.
- Duzeltme eforu: M

### [P1] Adım 4B performans/maliyet darboğazı: 33 çağrı 57 dakika, %86,5 `reasoning_tokens`
- Konum: `src/step4b_llm_citations.py:264-269`, `src/step4b_llm_citations.py:306-310`, `data/step4b_citations/_llm_metrics.json:4-12`
- Kanit: `_llm_metrics.json`: `calls=33`, `wall_clock_sec=3426.44` (~57 dk), `total_latency_sec=6444.93` (çağrı başı ortalama ~195 sn), `completion_tokens=95603`, `reasoning_tokens=82669` (**%86,5**). Promptta yalnızca `"Kısa düşün"` yazılmış; `max_tokens=8192` açık bırakılmış ve API düzeyinde düşünme/reasoning kısıtı verilmemiştir.
- Etki: Tüm 1.389 atıfta `--all-types` çalıştırıldığında (~93 çağrı) çalışma süresi ~2,5–3 saate çıkabilir ve gereksiz kredi/gecikme oluşur.
- Onerilen duzeltme: Evren API destekliyorsa `extra_body={"reasoning_effort": "low"}` / thinking kapatma parametresi kullanılmalı (desteklenmiyorsa bu sınıflandırma adımı için non-reasoning bir model seçilmeli); Görev A/B için `max_tokens` çıktı büyüklüğüne uygun (ör. 1500–2500) sınırlandırılmalıdır.
- Duzeltme eforu: S

### [P1] Adım 4B `_summary.json` ve `_llm_metrics.json` istatistikleri güncel değil ve eksik sayıyor
- Konum: `src/step4b_llm_citations.py:333-342`, `src/step4b_llm_citations.py:402-406`, `src/step4b_llm_citations.py:428-458`, `data/step4b_citations/_summary.json`, `data/step4b_citations/_llm_metrics.json`
- Kanit:
  - Satır 428-440 yalnızca `by_type`, `by_status`, `needs_llm_review`, `llm_updated_count` alanlarını günceller; `internal_same_norm`, `cross_among_16_norms`, `external_stub_citations` Adım 4A'dan bayat kalır. **7/16** normda bu sayılar fiili atıflarla uyuşmamaktadır (ör. `kanun_657`: raporlanan `internal_same_norm=293`, gerçek `301`; `kanun_4735`: raporlanan `cross_among_16_norms=29`, gerçek `30`).
  - Görev A'da `atif_turu` değişen **12** atıf (ör. `ATIF:KANUN:5202:3` `YOLLAMA->ISTISNA`, `ATIF:KANUN:6136:59` `YOLLAMA->YAPTIRIM`) `ablation.type_changed_count` (67) ve `type_changes_matrix` içine dahil edilmemiştir; gerçek 4A->4B tür değişimi **79**'dur.
  - Önbellek (`_llm_cache.json`) doluyken betik yeniden çalıştırılırsa `calls=0, total_tokens=0, credits_charged=0.0` ile `_llm_metrics.json` üzerine yazılır ve geçmiş telemetri silinir.
- Etki: Tez/makale ablation tablolarında tutarsız sayılar raporlanmasına yol açar.
- Onerilen duzeltme: `doc["stats"]` içindeki `internal_same_norm`, `cross_among_16_norms`, `external_stub_citations` yeniden hesaplanmalı; Görev A tür değişiklikleri de ablation sayacına (veya ayrı `task_a_type_changed_count` alanına) eklenmeli; `_llm_metrics.json` yalnızca `llm.metrics["calls"] > 0` ise güncellenmeli veya önbellek telemetrisi biriktirilmelidir.
- Duzeltme eforu: S

### [P1] `EvrenLLMClient` JSON ayrıştırma, yeniden deneme ve başarısız çağrı telemetrisi kırılganlıkları
- Konum: `src/llm_client.py:4`, `src/llm_client.py:40-46`, `src/llm_client.py:69-73`, `src/llm_client.py:124-165`
- Kanit:
  - `extract_json_payload` (satır 40-45): `m_arr = re.search(r"(\[[\s\S]*\])", text)` açgözlüdür ve `json.loads` çağrısı `try/except` ile sarılmamıştır; başında/sonunda köşeli parantez notu bulunan bir `{...}` yanıtında `m_obj` yedeğine hiç ulaşamadan `JSONDecodeError` fırlatır.
  - `OpenAI(...)` (satır 69-73) varsayılan `max_retries=2` değerini devralır; dışarıdaki `retries=5` döngüsüyle birleşince geçici hatalarda **5 × 3 = 15** denemeye kadar çıkabilir.
  - Satır 154 tüm `Exception` türlerini (400/401/403 gibi kalıcı istemci hataları dahil) 5 kez tekrar dener; docstring satır 4 `"exponential backoff"` derken satır 163 **doğrusal** bekleme (`6.0 * attempt` / `2.5 * attempt`) yapar, jitter ve `Retry-After` başlığı yoktur.
  - Akış (stream) tamamlanıp `extract_json_payload` hata verdiğinde harcanan token ve kredi `self.metrics`'e yazılmaz (`_llm_metrics.json`'da `failed_calls: 1` çağrısının maliyeti kayıptır).
  - `seed` veya `response_format` gönderilmediği için tekrar üretilebilirlik (determinizm) zayıftır.
- Etki: Maliyet muhasebesi eksik kalır; geçici/kalıcı API hatalarında gereksiz bekleme ve ayrıştırma hataları oluşur.
- Onerilen duzeltme: `OpenAI(..., max_retries=0)` yapılmalı; `m_arr`/`m_obj` adayları ayrı `try/except` ile denenmeli; telemetri kaydı `extract_json_payload` öncesine alınmalı; `AuthenticationError`/`BadRequestError` yeniden denenmemeli; üssel + jitter backoff (`min(60, 2**attempt + random.uniform(0, 1))`) ve `seed=42` eklenmelidir.
- Duzeltme eforu: M

### [P2] Adım 4B bağlam kesme, toplu yanıt bütünlük denetimi eksikliği ve atomik olmayan önbellek yazımı
- Konum: `src/step4b_llm_citations.py:177-181`, `src/step4b_llm_citations.py:206-209`, `src/step4b_llm_citations.py:260-261`, `src/step4b_llm_citations.py:270-278`, `src/step4b_llm_citations.py:311-319`
- Kanit:
  - Görev A'daki **66 belirsiz atfın 46'sında (%69,7)** `len(madde_text) > 650` olmasına karşın satır 260 metni `[:650]` ile kesmektedir (satır 206'daki `[:900]` kesmesi boşa gitmektedir); ayrıca `same_madde_valid_ids` (satır 208-209, 261) `bent` düğümlerini hiç içermez ve `[:10]` ile kesilir.
  - `run_resolve_batch` ve `run_type_batch` LLM'in döndürdüğü eleman sayısını/ID kümesini `batch` ile karşılaştırmaz; model bir ID'yi atlarsa sessizce işlenmeden kalır (bu koşuda 66/66 ve 238/238 eksiksiz dönmüş, ancak koruması yoktur).
  - `save_cache()` doğrudan `_llm_cache.json` üzerine yazar (geçici dosya + `os.replace` yok); kesinti anında 57 dakikalık önbellek bozulabilir.
- Etki: Uzun maddelerin son fıkralarındaki belirsiz atıflarda bağlam kaybı; kesinti veya eksik LLM yanıtında sessiz veri kaybı riski.
- Onerilen duzeltme: `madde_text` için atfın geçtiği cümle etrafında pencereli bağlam (en az 1.500–2.000 karakter) ve o maddenin tüm fıkra+bent ID'leri verilmeli; eksik ID'ler tespit edilip yeniden kuyruğa alınmalı; önbellek `.tmp` dosyasına yazılıp `os.replace` ile atomik güncellenmelidir.
- Duzeltme eforu: M

### [P2] `verify_step4b.py` kritik veri tutarsızlıklarını yakalayamıyor
- Konum: `src/verify_step4b.py:44-64`
- Kanit: Doğrulama betiği yalnızca `not target_is_stub and target_id not in ("UNRESOLVED", "GENERAL_NON_SPECIFIC")` için `target_id in valid_all` kontrolü yapar. Bu nedenle `EXTERNAL_STUB -> GENERAL_NON_SPECIFIC` kaybını, `RESOLVED_LLM_NORM` indirgemelerini, 7/16 dosyadaki bayat `stats` alanlarını, `step4b_stub_norms.json` tutarlılığını ve `ablation.type_changed_count` (67 vs 79) sapmasını tespit etmeden `[OK] 0 halüsinasyon` bildirir.
- Etki: Üretim hattındaki sessiz regresyonlar doğrulama kapısından fark edilmeden geçmektedir.
- Onerilen duzeltme: `verify_step4b.py` içine `edge_type == TYPE_TO_EDGE[atif_turu]`, `stats` yeniden hesaplama denkliği, `_llm_cache.json` `EXTERNAL_STUB` sayısı vs `RESOLVED_STUB_LLM` denkliği, `RESOLVED_LLM_NORM` uyarısı ve `step4b_stub_norms.json` çapraz kontrolü eklenmelidir.
- Duzeltme eforu: S

### [P2] Dokümantasyon-kod uyumsuzluğu ve import yan etkisi
- Konum: `src/step4b_llm_citations.py:12`, `src/step4b_llm_citations.py:90-103`, `src/step4b_llm_citations.py:289`, `src/llm_client.py:22`
- Kanit: `step4b_llm_citations.py` (satır 12, 289) Görev B'nin `"few-shot sınıflandırmayla"` çalıştığını belirtir, ancak `SYSTEM_PROMPT_TYPE` (satır 90-103) herhangi bir girdi-çıktı örneği içermeyen zero-shot bir prompttur. `src/llm_client.py:22` modül import edildiği anda `.env` yükler (test/izole çalıştırmalarda yan etki).
- Etki: Metodoloji/tez dokümantasyonu ile fiili uygulama çelişir; `llm_client` testlerinde ortam değişkeni izolasyonu zorlaşır.
- Onerilen duzeltme: `SYSTEM_PROMPT_TYPE`'a 4-6 adet gerçek hukuki few-shot örneği eklenmeli (veya dokümantasyon zero-shot olarak düzeltilmeli); `load_dotenv` çağrısı `EvrenLLMClient.__init__` içine taşınmalıdır.
- Duzeltme eforu: S

### [P3] Adım 5'te küçük verimlilik ve yapısal iyileştirme alanları
- Konum: `src/step5_entities.py:408`, `src/step5_entities.py:553-559`, `src/step4b_llm_citations.py:174`
- Kanit: `step5_entities.py:408` her fıkra için `d2["bents"]` üzerinde doğrusal `any(...)` taraması yapar (`O(F*B)`), satır 557 her cümle ve her kurumda `ci["global"] + ci["scoped"].get(norm_id, [])` listesi oluşturur. `step4b_llm_citations.py:174`'te `import threading` fonksiyon içinde yapılmıştır.
- Etki: Mevcut 16 mevzuat ölçeğinde çalışma süresi ihmal edilebilir düzeydedir, ancak norm sayısı büyüdüğünde bakım/verimlilik maliyeti artar.
- Onerilen duzeltme: `fikra_has_bent = {b["parent_id"] for b in d2["bents"]}` ön-hesaplanmalı; kurum desenleri norm bazında döngü dışında birleştirilmeli; `import threading` dosya başına alınmalıdır.
- Duzeltme eforu: S

## Doğrulanan Sağlam Noktalar
- **API anahtarı güvenliği:** Kapsamdaki 4 kaynak dosyada (`llm_client.py`, `step4b_llm_citations.py`, `step5_entities.py`, `verify_step4b.py`) gömülü anahtar yoktur; `.env` dosyası `.gitignore` içinde korunmakta ve `.env.example` yer tutucu (`evren_llm_YOUR_KEY_HERE`) kullanmaktadır.
- **Adım 4B toplam kayıt ve kenar tutarlılığı:** 16 mevzuatın tamamında Adım 4A ve Adım 4B atıf sayıları birebir eşittir (`1.389 == 1.389`), tüm 304 aday (`66` Görev A + `238` Görev B) önbellekte mevcuttur, `edge_type == TYPE_TO_EDGE[atif_turu]` uyuşmazlığı `0`'dır ve `verify_step4b.py` gerçek düğüm ID kontrolü 0 geçersiz hedef verir.
- **Adım 4B Görev B (tür düzeltme) ve genel ifade ayrımı kalitesi:** Örneklenen 15 Görev B değişikliğinde (`CBK:7:5` `YOLLAMA->YAPTIRIM`, `4734:83-84` `YOLLAMA->YAPTIRIM`, `4734:107` `ISTISNA->YOLLAMA`, `2920:63` `ISTISNA->YOLLAMA`) LLM kural tabanlı hataları isabetli düzeltmiştir. Önbellekteki 40 gerçek `GENERAL_NON_SPECIFIC` kaydının tamamı (`ilgili mevzuat`, `ilgili kanun*`, `diğer kanun hükümleri`) gerçekten belirsiz genel ifadelerdir.
- **Adım 5 fıkra-bent çift sayım koruması:** `step2`/`step3` verisinde 240 bentli fıkranın **0'ında** bent metni fıkra metnine tekrar eklenmiştir (`fikra_contains_bent=0`); dolayısıyla `scan_nodes`'un fıkra+bent taraması metin çift sayımına yol açmamaktadır.
- **Python `re.IGNORECASE` Türkçe `İ/I` davranışı:** `.venv` Python sürümünde test edildiğinde `re.IGNORECASE` ile `İ`/`i` ve `I`/`ı` eşleşmelerinde `NUANCED_TRIGGER_RE`, `Kurum` ve `Kavram` taramalarında **0** kaçırılan kayıt doğrulanmıştır.
- **Standart `Tanımlar` maddelerinde yüksek çıkarım doğruluğu:** `CBK:7:MADDE:2` (3/3), `KANUN:5018:MADDE:3` (15/15), `KANUN:5202:MADDE:3` (7/7), `KANUN:2886:MADDE:4` (15/15, 1 giriş satırı hariç), `KANUN:4734:MADDE:4` (35/35, 1 giriş + 1 mülga `(…)` hariç) ve `KANUN:4749:MADDE:3` (50/50, 1 giriş satırı hariç) eksiksiz çıkarılmıştır.

## Çapraz-Notlar
- **Adım 6 (`src/step6_neo4j_load.py:34-38, 502, 552-586`):** `step4b_citations` ve `step5_entities` çıktılarını doğrudan Neo4j'ye yükler ve `GENERAL_NON_SPECIFIC` hedeflerini atlar. Bu nedenle Adım 4B'de `GENERAL_NON_SPECIFIC`'e ezilen 9 geçerli `EXTERNAL_STUB` atfı ile Adım 5'teki hatalı `ASSIGNS` (16/16 `YASAK`) ve `CUMHURBASKANI` kenarları doğrudan canlı bilgi grafına yansımış durumdadır.
- **IP2 QA Üretimi (`ip2_dataset/src/d0_pools_and_embed.py:165-275`, `ip2_dataset/data/_ip2_summary.json`):** `definition` (500 soru) `DEFINES` kenarlarını, `authority_temporal` (487 soru, `train` bölümünde 13 eksiklik var) `ASSIGNS` kenarlarını kullanır. Adım 5'teki `2920 m.3` / `657 m.147` tanım eksiklikleri ve `ASSIGNS` gürültüsü IP2 soru havuzunun doğruluğunu ve kapsamasını doğrudan etkilemektedir.
- **Adım 3 / 4A (`data/step4a_citations/kanun_4734.json`):** `ATIF:KANUN:4734:57` gibi değişiklik dipnotu metinleri (`"16/11/2022 tarihli ve 7421 sayılı Kanunun 11 inci maddesiyle..."`) Adım 3 temizlemesinden sızıp Adım 4A/4B'ye normal atıf olarak girmiştir.
- **Veri sızıntısı (train/test):** Kapsam dahilindeki IP1 Adım 4B–5 betikleri eğitim/test ayrımı içermez (train/test sızıntısı IP2 alanında değerlendirilmelidir).
