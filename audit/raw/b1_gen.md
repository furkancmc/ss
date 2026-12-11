# IP2 / D0-D1: Havuz, Embedding ve QA Üretimi Denetim Raporu

## Özet
- **Genel sağlık: Orta-Düşük (kritik veri bütünlüğü ve sızıntı sorunları mevcut).** D0 embedding katmanı (`9.222×1024`, L2-normalize) ve D1 temel JSONL kayıt tutarlılığı sağlam çalışsa da, veri setinin çekirdek değerlendirme geçerliliğini zedeleyen 3 adet **P0** veri/etiket hatası saptanmıştır.
- **Sıfır sızıntı iddiası geçersizdir:** `test` görevlerinin **%52,7'si (79/150)** ve `val` görevlerinin **%56,7'si (85/150)** `train` ile aynı üst maddeyi paylaşmaktadır; `out_of_corpus` konularının tamamı (%100) `train` ile örtüşmekte ve 3 soru metni birebir hem `train` hem `test` içinde yer almaktadır.
- **Yanlış abstention etiketleri:** Çekirdek 16 kanundan biri olan **2886 sayılı Devlet İhale Kanunu** (korpusta 406 düğüm) `OUT_OF_CORPUS_TOPICS` listesine konmuş, Gold Test dahil 12 adet cevaplanabilir soru `"bilgi yetersiz"` olarak etiketlenmiştir; ayrıca 12 `external_hydrated` kanun da aynı listededir.
- **Eval kör noktası ve doğrulama kırığı:** `MULGA`/`IPTAL` maddelerinin %100'ü `train`'e düşmektedir (`val`/`test`=0); `authority_temporal` alıntı doğrulaması `baslik` alanını yok saydığı için 110/600 geçerli alıntıyı yanlışlıkla `False` işaretlemektedir.
- **Altyapı dar boğazları:** `evren_async.py` retry beklemesini (`time.sleep`) semaforlar kilitliyken yapmakta (601 retry); D1'de 2 görev kaybolmasına rağmen faz koşulsuz `done` işaretlenmiştir.

## Bulgular

### [P0] Train/Val/Test havuzlarında yaygın veri sızıntısı (madde ve konu örtüşmesi)
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:6, 180-191, 388, 421, 471-478`
- Kanıt:
  - Kod: `d0_pools_and_embed.py:6` *"Aynı çekirdek madde asla hem eğitimde hem testte yer almaz (sıfır veri sızıntısı)"* der. Ancak:
    - `definition` (`:180-191`) `kavram_id` üzerinden `madde_split`'ten bağımsız bölünür.
    - `multi_hop` (`:388`) yalnızca `split_of(x["a_id"])` kontrol eder; `b_id` ve `c_id` kontrol edilmez.
    - `law_regulation` (`:421`) yalnızca `split_of(x["ym_id"])` kontrol eder; `km_id` kontrol edilmez.
    - `out_of_corpus` (`:471-478`) 40 konuyu `train=91, val=11, test=11` için `t_idx % 40` ile döndürerek tüm 40 konuyu `train`'de 2-3 kez tüketip `val`/`test`'e tekrar atar.
  - Veri (`d0_pools.json` ve `d1_raw_qa.jsonl`):
    - `train ∩ test`: **45** birebir düğüm ID, **53** üst `Madde` ID örtüşmesi (`KANUN:2886:MADDE:1`, `KANUN:2920:MADDE:29`, vb.).
    - `train` ile >=1 ortak madde paylaşan `test` görevleri: **79/150 (%52,7)** — `definition`: **15/15 (%100)**, `law_regulation`: **29/30 (%96,7)**, `multi_hop`: **29/38 (%76,3)**, `single_article`: **3/30 (%10)**, `abstention/empty_retrieval`: **3/11 (%27,3)**.
    - `val` için aynı oran **85/150 (%56,7)**.
    - `out_of_corpus` konu örtüşmesi: `test` 11/11 (%100), `val` 11/11 (%100) `train` ile ortak.
    - `d1_raw_qa.jsonl`'de **3 soru metni** birebir hem `train` hem `test`'te, **1 soru** hem `train` hem `val`'da tekrar ediyor (ör. `"Savunma Sanayii Başkanlığı'nda üst düzey yönetici olarak görev yapan personelin, 3628 sayılı Kanun kapsamında mal bildirim..."`).
- Etki: Eğitim/ince-ayar (LoRA/RAG) modellerinin `val`/`test` başarımı yapay olarak şişer; sızıntısız değerlendirme garantisi bozulur.
- Önerilen düzeltme:
  - Tüm çoklu düğüm görevlerinde (`multi_hop`, `law_regulation`) tüm düğümlerin aynı split'te olması şartını (`len({split_of(n) for n in nodes}) == 1`) veya bağlı bileşen (connected component) bazlı graf bölünmesini uygulayın.
  - `definition` bölünmesini `src_id`'nin `madde_split` değerine bağlayın.
  - `OUT_OF_CORPUS_TOPICS` listesini en az 113 benzersiz konuya genişletin ve split'lere ayrık (disjoint) dilimler halinde dağıtın (`train[:91]`, `val[91:102]`, `test[102:113]`).
- Düzeltme eforu: M

### [P0] Çekirdek korpustaki 2886 sayılı Kanun ve 12 external_hydrated kanunun `out_of_corpus` abstention olarak etiketlenmesi
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:52-88` (özellikle `:78`), `ip2_dataset/data/d0_pools.json`, `ip2_dataset/data/d1_raw_qa.jsonl`
- Kanıt:
  - `d0_pools_and_embed.py:78`: `"2886 sayılı Devlet İhale Kanunu kapalı teklif usulünde geçici teminat iadesi"` kapsam dışı listesinde. Oysa `KANUN:2886` 16 çekirdek kanundan biridir (`README.md:8`, `d0_pools.json`'da 95 aktif madde, `d0_node_index.json`'da **406 `core` düğüm**).
  - `d0_node_index.json`'da `KANUN:2886:MADDE:26:FIKRA:2` cevabı açıkça içerir: *"Üzerlerine ihale yapılanların teminat mektupları ihaleden sonra mal sandıklarına teslim edilir ve üzerlerine ihale yapılmayan isteklilerin geçici teminatları hemen geri verilir."*
  - `d1_raw_qa.jsonl`'de bu konu için **12 soru** (`T_ABST_TR_1305`, `T_ABST_TR_1345` ve Gold Test `T_ABST_TE_1385`) üretilmiş ve `must_abstain=true` / `"yeterli bilgi bulunmamaktadır"` ile etiketlenmiştir (ör. `Q_T_ABST_TE_1385_1`: *"2886 sayılı Devlet İhale Kanunu kapsamında... ihale üzerinde kalan istekli dışındaki diğer katılımcıların yatırdığı geçici teminatların iade süreci..."*).
  - Ayrıca `OUT_OF_CORPUS_TOPICS` içindeki **12 kanun daha** (`KANUN:2004, 213, 4721, 4857, 5237, 5326, 5393, 5411, 5520, 6098, 6102, 6183`) `d0_node_index.json`'da `external_hydrated` katmanında toplam **430 düğüm** (ör. `KANUN:5411`: 91, `KANUN:4857`: 70, `KANUN:5393`: 60) olarak mevcuttur; hatta `KANUN:2004:MADDE:1` `law_regulation` görevlerinde cevaplanabilir düğüm olarak kullanılmıştır.
- Etki: Doğru bilgiyi getiren RAG sistemi Gold Test'te sahte halüsinasyon cezası alır; abstention metrikleri ve LoRA eğitim sinyali kirlenir.
- Önerilen düzeltme:
  ```python
  # D0 içinde otomatik korpus çakışma doğrulaması ekleyin:
  corpus_norm_nums = {r["norm_id"].split(":")[1] for r in all_graph_norms if ":" in r["norm_id"]}
  for topic in OUT_OF_CORPUS_TOPICS:
      nums = re.findall(r"\b(\d{3,4})\s+sayılı", topic)
      assert not any(n in corpus_norm_nums for n in nums), f"Korpusta mevcut kanun OOC listesinde: {topic}"
  ```
  `2886` ve korpusta düğümü bulunan 12 kanunu listeden çıkarıp gerçek korpus-dışı konularla değiştirin.
- Düzeltme eforu: S

### [P0] `authority_temporal` kategorisinde `MULGA` ve `IPTAL` maddelerinin tamamının `train`'e düşmesi (`val`/`test` = 0)
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:122, 161-163, 286-288, 440-441`
- Kanıt:
  - `madde_split` (`:122`) yalnızca `m.durum = 'YURURLUKTE'` maddelerini içerir. `auth_temporal` (`:288`) ise `MULGA` ve `IPTAL` maddelerini de çeker.
  - `split_of(nid)` (`:163`): `return madde_split.get(mid, "train")` — `madde_split`'te olmayan her düğümü sessizce `"train"` yapar.
  - Veri (`d0_pools.json`, 150 `authority_temporal` görevi):
    - `train`: `ASSIGNS=35, YURURLUKTE=48, MULGA=35, IPTAL=2`
    - `val`: `ASSIGNS=4, YURURLUKTE=11, MULGA=0, IPTAL=0`
    - `test`: `ASSIGNS=7, YURURLUKTE=8, MULGA=0, IPTAL=0`
- Etki: Mülga/iptal hükmünü tespit etme kabiliyeti doğrulama ve Gold Test setlerinde hiç ölçülemez (sıfır kapsama).
- Önerilen düzeltme: `madde_split` oluşturulurken `MULGA`/`IPTAL` maddelerini de tabakalı (durum × katman) olarak 80/10/10 split'e dahil edin (`single_article` sorgusunda `durum == 'YURURLUKTE'` filtresini ayrı koruyarak) ve `split_of` bilinmeyen ID için sessizce `"train"` dönmek yerine deterministik hash-tabanlı split veya açık hata versin.
- Düzeltme eforu: S

### [P1] `verify_evidence_quote` `nd["baslik"]` alanını dışladığı için `authority_temporal` alıntılarının %18,3'ü yanlış reddediliyor
- Konum: `ip2_dataset/src/d1_generate_qa.py:233, 271`, `ip2_dataset/src/d0_pools_and_embed.py:442-463`
- Kanıt:
  - `d0_pools_and_embed.py:442-463`, kurum halefiyeti (`halef_ad`) ve yürürlük/değişiklik bilgisini (`Yürürlük Durumu: MULGA | İşlem: REPEALED_BY ... | Not: ...`) düğümün `baslik` alanına yazar; mülga maddelerde `metin` çoğunlukla boş veya kısa kalır.
  - `d1_generate_qa.py:233`: `node_texts = [nd["metin"] for nd in task["nodes"]]` — `nd["baslik"]` doğrulamaya verilmez.
  - Veri (`d1_raw_qa.jsonl`): `authority_temporal` içinde **110/600 (%18,3)** soru `quote_verified=False` (diğer tüm kategorilerde toplam 1/5.392). Bu 110 sorunun **110/110'u (%100)** `nd["baslik"]` metne dahil edildiğinde doğrulanmaktadır (ör. `Q_T_AUTH_TR_1128_2`: alıntı `'REPEALED_BY (KANUN:3920 / 1993-12-02)'`, `baslik` içinde birebir mevcut).
- Etki: Geçerli 110 `authority_temporal` sorusu düşük kalite sinyali alır (D2'de bu kategorideki eksikliğin muhtemel kaynağı).
- Önerilen düzeltme: `d1_generate_qa.py:233` satırını `node_texts = [f"{nd.get('baslik', '')} {nd['metin']}" for nd in task["nodes"]]` şeklinde güncelleyin.
- Düzeltme eforu: S

### [P1] `multi_hop` ve `law_regulation` yapısal bütünlük ve etiket eksikleri
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:201, 223, 252-262, 455`, `ip2_dataset/src/d1_generate_qa.py:267-269`
- Kanıt:
  - **Aynı madde içi sahte multi-hop:** `d0_pools_and_embed.py:201, 219` yalnızca `a.id <> b.id` kontrol eder. Veri (`d0_pools.json`): **40/375 (%10,7)** `multi_hop` görevinde >=2 düğüm aynı üst `Madde`'ye aittir (ör. `T_MULT_TR_0470`: `YONETMELIK:91_1779:MADDE:16:FIKRA:4 -> FIKRA:1 -> FIKRA:2`). Ayrıca `hop2_raw` (`:223`) ara düğüm `b` için `:Madde|:Fikra|:Bent` kısıtı koymaz (mevcut veride 375/375 şans eseri madde türevi dönmüş olsa da şema kırılgan).
  - **Zayıf `IMPLEMENTS` eşleşmeleri:** `law_regulation` görevlerinin **288/300'ü (%96)** ortak `Kavram` (`MENTIONS`) üzerinden eşleşen `IMPLEMENTS` çiftleridir; yalnızca 60 benzersiz `km_id` ortalama 5 kez (ör. `KANUN:5018:MADDE:44` 16 kez) tekrarlanmıştır. Alakasız çift örneği: `T_LAW__TR_0828` (`KANUN:6136:GECICI_MADDE:10` [Başbakanlık personeli kazanılmış hakkı] ↔ `YONETMELIK:91_1779:MADDE:30` [SSM ithal silah satış bedeli]).
  - **Tek düğüme çöken `gold_node_ids` ve sessiz fallback:** `d1_generate_qa.py:267-269` çok-düğümlü kategorilerde `len(g_ids) >= 2` zorunlu kılmaz ve boş/geçersiz ID çıktısında tüm düğümleri sessizce atar. Veri (`d1_raw_qa.jsonl`): `multi_hop`'ta **240/1.492 (%16,1)** ve `law_regulation`'da **264/1.200 (%22,0)** sorunun yalnızca **1** `gold_node_ids`'si vardır; 3 düğümlü (`hop_count=2`) 200 sorunun yalnızca **47'si (%23,5)** 3 düğümü de kullanır.
  - **Hatalı `hop_count`:** `d0_pools_and_embed.py:455` tek düğümlü `authority_temporal` görevlerine sabit `"hop_count": 1` yazar (`nodes` uzunluğu 1).
- Etki: Çok-sekmeli ve kanun+yönetmelik kıyaslaması gerçekte tek-düğümlü veya ilgisiz çiftlerden oluşan sorularla sulanır; `hop_count` üst verisi tutarsızlaşır.
- Önerilen düzeltme: `multi_hop` sorgusunda üst madde eşitsizliği (`node_to_madde_id(a) != node_to_madde_id(b)`) zorunlu kılın; `law_reg_impl`'de genel kavramları (`Kanun`, `Bakanlık`, `Başkanlık`) hariç tutup embedding benzerliği eşiği (ör. `cos >= 0.55`) ekleyin; D1'de `multi_hop`/`law_regulation` için `len(g_ids) < 2` olan soruları reddedip loglayın; `authority_temporal` için `hop_count=0` yapın (halefiyet varsa 1).
- Düzeltme eforu: M

### [P1] `CONTAINS*1..3` sorgusunda `DISTINCT` eksikliği ve `sample_by_split` tekrarlı görev üretimi
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:121-150, 319-320`
- Kanıt:
  - `d0_pools_and_embed.py:121`: `MATCH (n:Norm)-[:CONTAINS*1..3]->(m:Madde)` sorgusunda `DISTINCT` yok. Veri (`d0_pools.json`): `stats.total_active_maddes = 1249`, ancak `len(madde_split) = 1211` (**38 madde** birden fazla yoldan geldiği için listede çiftlenmiş). Döngü (`:143-149`) `madde_split[item["id"]]` değerini son indekste ezerek çift maddeleri `train` lehine kaydırır ve `sample_by_split`'te 2× ağırlık verir (`single_article/train`: 240 görevde 239 benzersiz).
  - `d0_pools_and_embed.py:320`: `pool[idx % len(pool)]` havuz kotadan küçükse aynı görev paketini birebir kopyalar. Veri (`d0_pools.json`): aynı `(category, split)` içinde toplam **87 tekrarlı görev** — `abstention/train`: 51/181 (3× tekrar), `definition/train`: 20/120, `multi_hop/val`: **11/38 (%28,9)**, `authority_temporal/train`: 4/120, `single_article/train`: 1/240.
  - `d1_generate_qa.py:244` sabit `seed=2026` kullandığı için aynı görev paketleri `d1_raw_qa.jsonl`'de **50 birebir aynı soru metni** üretmiştir.
- Etki: API kredisi israf edilir, `val` setinde %28,9 görev tekrarı oluşur ve `madde_split` dağılımı çarpılır.
- Önerilen düzeltme: `:125` satırına `RETURN DISTINCT` ekleyin; `sample_by_split`'te `idx % len(pool)` yerine `min(q, len(pool))` ile tekrarsız örnekleme yapın ve yetersiz havuzda uyarı basıp kota açığını raporlayın; aynı pakete birden fazla geçiş gerekirse farklı `seed` ve çeşitlilik kısıtı kullanın.
- Düzeltme eforu: S

### [P1] D1'de 2 görev kaybolmasına rağmen fazın koşulsuz `done` işaretlenmesi ve atomik olmayan JSONL yazımı
- Konum: `ip2_dataset/src/d1_generate_qa.py:295-300, 337-349`, `ip2_dataset/data/d1_done_tasks.jsonl`, `ip2_dataset/data/pipeline_state.json`
- Kanıt:
  - Veri: `d0_pools.json` 1.500 görev içerir, ancak `d1_done_tasks.jsonl` **1.498** satır ve `d1_raw_qa.jsonl` **5.992** soru içerir. Eksik 2 görev: `T_MULT_TE_0820` (`multi_hop`, **Gold Test**) ve `T_MULT_TR_0582` (`multi_hop`, `train`).
  - Kod (`d1_generate_qa.py:337-349`): Kurtarma geçişi sonrası hâlâ eksik görev olup olmadığı kontrol edilmeden `tracker.mark_phase_done("D1", ...)` çağrılır. `pipeline_state.json`'da `"D1"` `completed_phases` listesine eklenmiş olduğundan `run_ip2.py --resume` bu 2 kayıp görevi bir daha asla çalıştırmaz.
  - Ayrıca `:296-300` iki ayrı `open("a")` çağrısı yapar; `RAW_QA_PATH` yazıldıktan hemen sonra süreç kesilirse `DONE_TASKS_PATH` güncellenmez ve `--resume` aynı `Q_{tid}_{idx}` kimlikleriyle çift kayıt yazar.
  - `:253-256`'da filtrelenen sorular sayaçlanmaz; bir paketten 0 soru kalsa bile görev `done` olarak işaretlenir.
- Etki: "Sıfır kayıplı resume" garantisi ihlal edilir (Gold Test'te 4 soru eksik kalmış); çökme anında çift QA ID riski oluşur.
- Önerilen düzeltme: Kurtarma sonrası `remaining = [t for t in all_tasks if t["task_id"] not in load_done_tasks()]` boş değilse `mark_phase_done` çağırmayıp `status="incomplete"` yazın ve sıfır olmayan çıkış kodu dönün. D1 başlangıcında `RAW_QA_PATH` içindeki `task_id`'leri de tarayıp yarım yazılmış görevleri temizleyin.
- Düzeltme eforu: S

### [P1] Retry `time.sleep()` çağrılarının semaforlar tutulurken yapılması ve `embed_batch` kırılgan hata yönetimi
- Konum: `ip2_dataset/src/evren_async.py:196, 232, 239, 246, 259-265`
- Kanıt:
  - `chat_json` (`:196, 232, 239`) ve `embed_batch` (`:246, 260, 265`) içinde `time.sleep(wait_s)` (30 sn'ye kadar) `with self._global_sem, m_sem:` bloğunun **içinde** çalışır. `pipeline_state.json`'da **601 retry** (3.121 çağrının %19,3'ü) kaydedilmiştir; her bekleme 4 slotluk global havuzun %25'ini boşta kilitler.
  - `embed_batch` (`:259`): `float(e.response.headers.get("Retry-After", 0) or 0)` çağrısı `try/except` koruması olmadan yazılmıştır (HTTP-date biçimli `Retry-After` `ValueError` ile çökertir) ve `chat_json`'dan farklı olarak 400/401/403 gibi kalıcı istemci hatalarında da 6 kez bekleyip yeniden dener.
- Etki: 429/503 anlarında diğer modellerin de bloklanmasıyla ciddi verim kaybı; `embed_batch`'te beklenmedik çökme veya boşa bekleme.
- Önerilen düzeltme:
  ```python
  wait_s = 0.0
  with self._global_sem, m_sem:
      try:
          ...
          return parsed
      except APIStatusError as e:
          if e.status_code not in (429, 500, 502, 503, 504):
              raise
          wait_s = _parse_retry_after(e, attempt)
  if wait_s > 0:
      time.sleep(wait_s)  # Semaforlar serbest bırakıldıktan sonra uyu
  ```
- Düzeltme eforu: S

### [P1] Tekrar üretilebilirlik kırıklığı (`ORDER BY` eksikliği) ve D0↔D1 %100 model atama uyumsuzluğu
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:120-296, 330-529`, `ip2_dataset/src/d1_generate_qa.py:4-5, 204, 216-226`
- Kanıt:
  - `build_subgraph_pools` içindeki 7 Cypher sorgusunun **hiçbirinde** `ORDER BY` yoktur (`LIMIT 1200` `:208`, `LIMIT 400` `:229`, `LIMIT 900` `:262`, `LIMIT 600` `:293` dahil; oysa `build_node_embeddings:571` `ORDER BY n.id` kullanır). Neo4j satır sırası deterministik olmadığından `random.Random(2026)` aynı havuzu yeniden üretemez.
  - `d0_pools.json` her göreve `"model": "glm-5.3"` (675) veya `"deepseek-v4.1-flash"` (825) yazar; `d1_generate_qa.py:4-5, 204` de aynı iki modeli raporlar. Ancak `d1_generate_qa.py:216-226` `task["model"]` alanını tamamen yok sayıp `assign_fast_model()` ile farklı modeller atar (`gemma-4-31b`: 3.000, `deepseek-v4.1-flash`: 2.092, `qwen3.8-flash-next`: 900). Veri: `d1_raw_qa.jsonl`'deki **5.992/5.992 (%100)** satırda `generator_model != d0_pools[task]["model"]`.
  - Ayrıca `evren_async.py:5` docstring `deepseek: 4, gemma: 4` derken `DEFAULT_MODEL_CONCURRENCY` (`:30-36`) her ikisini `2` olarak tanımlar.
- Etki: Deneyler yeniden çalıştırıldığında farklı train/test bölünmeleri oluşur; `d0_pools.json` ve durum mesajları gerçek model yönlendirmesiyle tamamen çelişir.
- Önerilen düzeltme: D0'daki tüm Cypher sorgularına deterministik `ORDER BY` (ör. `ORDER BY m.id`, `ORDER BY a.id, b.id, type(r)`) ekleyin; model yönlendirmesini tek kaynakta (D0 veya D1 konfigürasyonu) birleştirip docstring/durum metinlerini güncelleyin.
- Düzeltme eforu: S

### [P2] `dashboard_server.py`'de XSS riski, kilitsiz POST yazımı ve yüksek disk I/O darboğazı
- Konum: `ip2_dataset/src/dashboard_server.py:65-70, 270, 343-344, 352, 392, 400-412`
- Kanıt:
  - **XSS / JS enjeksiyonu (`:270, 343-344`):** `esc()` yalnızca `&`, `<`, `>` kaçışlar; `'` ve `"` kaçışlanmadığı için `onclick="vote('${esc(item.id)}','approved')"` tek tırnak içeren bir `id` ile kırılır.
  - **Kilitsiz eşzamanlı yazım ve doğrulamasız POST (`:400-412`):** `ThreadingHTTPServer` çok iş parçacıklı çalışmasına rağmen `HUMAN_LOG_PATH.open("a")` çağrısı kilit (`threading.Lock`) olmadan yapılır; `Content-Length` üst sınırı, JSON hata yakalama ve `status in {"approved","rejected"}` doğrulaması yoktur.
  - **Her 2,5 sn'de ve her tuş vuruşunda ~16 MB JSONL yeniden okuma (`:65-70, 352, 356`):** `build_status_payload()` her istekte 6 JSONL dosyasının tamamını (`d1_raw_qa.jsonl` 6,9 MB + `dataset_qa_5000.jsonl` 7,2 MB + 4 dosya ~2,4 MB) baştan parse eder; `searchBox` `input` olayında debounce yoktur; `limit=int(...)` (`:392`) geçersiz değerde 500 fırlatır ve üst sınırsızdır.
- Etki: Yoğun tarama/arama sırasında CPU ve disk tıkanır (Windows'ta `pipeline_state.json` dosya kilidi çakışmasını artırır); eşzamanlı incelemede bozuk JSONL satırı ve enjeksiyon riski oluşur.
- Önerilen düzeltme: `esc()` içine `"`/`'` kaçışı veya `data-id` özniteliğiyle `addEventListener` kullanın; POST yazımını modül seviyesi `threading.Lock` ve şema doğrulamasıyla koruyun; JSONL okuyucuya `(mtime, size)` tabanlı önbellek, aramaya 250 ms debounce ve `limit` için `max(1, min(200, val))` ekleyin.
- Düzeltme eforu: M

### [P2] `run_ip2.py` CLI bayrak mantığı hatası ve eksik `D5` fazı
- Konum: `ip2_dataset/src/run_ip2.py:11, 17-23, 28, 36-43`
- Kanıt:
  - `:28`: `--resume` `action="store_true", default=True` olarak tanımlı ve kodda `args.resume` hiç okunmuyor (bayrak kapatılamayan ölü parametre).
  - `:36-43`: `--from-phase` geçersiz bir değer (ör. `--from-phase D9` veya yazım hatası) aldığında `force_started` hiç `True` olmaz, tüm fazlar atlanır ve `:48` *"tamamı kayıpsız olarak tamamlandı!"* basar.
  - `:17-23`: `PHASES` yalnızca `D0..D4` içerir; `pipeline_state.json` ve `dashboard_server.py:258` ise `D5` aşamasını takip eder.
  - `:11`: `import sys` kullanılmamaktadır.
- Etki: Yanlış CLI argümanıyla sessiz yanlış-başarı üretilir; tam hat tek komutla D5'e kadar koşturulamaz.
- Önerilen düzeltme: `--from-phase` için `choices=["D0", "D1", "D2", "D3", "D4", "D5"]` (veya açık `ValueError`) ekleyin, `--no-resume` desteği sağlayın ve kullanılmayan `sys` importunu kaldırın.
- Düzeltme eforu: S

### [P2] `StateTracker.add_metrics` aşırı disk yazımı ve `BANNED_PHRASES_RE` kapsama boşluğu
- Konum: `ip2_dataset/src/evren_async.py:103-111`, `ip2_dataset/src/d1_generate_qa.py:30-34`
- Kanıt:
  - `evren_async.py:103-111`: Her tekil API çağrısında ve her retry'da `_flush()` diske tam JSON + atomik `replace` yapar (3.722+ disk yeniden yazımı).
  - `d1_generate_qa.py:30-34`: `BANNED_PHRASES_RE` yalnızca `"yukarıdaki/verilen/aşağıdaki metne..."` kalıplarını yakalar. `d1_raw_qa.jsonl` taramasında **53/5.992** soruda `"atıf yapmaktadır"`, `"bu hükümler..."` gibi meta/yapay kalıplar filtreden geçmiştir (ör. `Q_T_MULT_TR_0461_3`: *"...4734 sayılı Kanun'un 61. maddesi hangi yaptırım maddelerine atıf yapmaktadır..."*). Ayrıca `multi_hop` içinde 2 soruda hedef madde numarası spoiler olarak geçmiştir (`Q_T_MULT_TR_0547_4`, `Q_T_MULT_TR_0678_3`).
- Etki: Windows'ta gereksiz dosya kilidi çekişmesi (`PermissionError` döngüsü) ve veri setinde az sayıda yapay/meta soru kalıntısı.
- Önerilen düzeltme: `add_metrics` içinde `_flush()` çağrısını zaman tabanlı (ör. 2 sn'de bir) throttle edin (`set_phase`/`mark_phase_done` anında yazmaya devam etsin); `BANNED_PHRASES_RE`'yi `"hangi.*madde.*atıf"`, `"bu (?:metinde|parçada|hükümde)"` ve hedef madde numarası spoiler denetimiyle genişletin.
- Düzeltme eforu: S

### [P3] Dokümantasyon ve arayüz etiket tutarsızlıkları
- Konum: `ip2_dataset/src/d0_pools_and_embed.py:3`, `ip2_dataset/src/dashboard_server.py:254, 263`
- Kanıt:
  - `d0_pools_and_embed.py:3` `1.585` madde der; gerçek çekilen `1.249` satır (`1.211` benzersiz madde).
  - `dashboard_server.py:254` `"D1: 5.800 Ham Üretim"` yazar (gerçek hedef `6.000`, çıktı `5.992`); `:263` `"3. Çok-Sekmeli 1-3 Hop"` yazar (D0 yalnızca 1-hop ve 2-hop üretir; 3-hop hiç yoktur: `hop_count: {1: 325, 2: 50}`).
- Etki: Yanıltıcı raporlama/arayüz bilgisi.
- Önerilen düzeltme: Sabit metinleri gerçek değerlerle (`~1.211 madde`, `6.000 Ham Üretim`, `1-2 Hop`) hizalayın.
- Düzeltme eforu: S

## Doğrulanan Sağlam Noktalar
- **Embedding kalitesi ve bütünlüğü (`d0_node_index.json` + `d0_node_embeddings.npy`):** `9.222` düğüm × `1024` boyut (`float32`), `0` NaN, `0` Inf, `0` sıfır vektör; tüm L2 normları tam `1.000000`; `9.222/9.222` benzersiz düğüm ID; `metin < 30` karakter olan `0` kayıt. Anlamsal ayrım sağlam: aynı maddenin üst `Madde`↔alt `Fikra` çiftlerinde (n=4.933) ortalama kosinüs benzerliği **0,8187** (medyan 0,8285), rastgele çiftlerde (n=2.000) **0,3940** (p95=0,5717). `build_node_embeddings` sorgusu (`:571`) deterministik `ORDER BY n.id` içerir.
- **D1 dosya tutarlılığı ve şema uyumu:** `d1_done_tasks.jsonl` (1.498 benzersiz `task_id`, 0 tekrar) ile `d1_raw_qa.jsonl` (5.992 benzersiz `id`, 0 tekrar) arasında görev-soru sayısı uyuşmazlığı **0** (`1.498 × 4 = 5.992`). `abstention` şema ihlali **0** (tümü boş `gold_node_ids` ve standart ret cümlesi). Kısa/bozuk cevap (<40 karakter) **0** (medyan soru 179, cevap 280 karakter).
- **Spoiler yasağı uyumu:** `multi_hop` sorularında yalnızca 2/1.492 (%0,13) ve `law_regulation` sorularında 0/1.200 (%0) açık hedef madde numarası spoiler'ı görülmüştür; prompt kuralı büyük ölçüde çalışmıştır.
- **Kayıtlı gizli anahtar sızıntısı yok:** Kapsamdaki tüm Python ve veri dosyalarında `NEO4J_PASSWORD` ve `LLM_API_KEY` yalnızca ortam değişkenlerinden (`.env`) okunur; sabit kodlanmış anahtar bulunmamıştır.
- **Üretimde kota/kredi takibi:** `pipeline_state.json` canlı token (11,2M), önbellek isabeti (1,45M cached token, %13) ve kredi (8,34 CR) metriklerini tutarlı biçimde kaydetmiştir.

## Çapraz-Notlar
- **D2 (`d2_validate_dedup.py`) / `_ip2_summary.json`:** D0'daki train/test sızıntısı ve `KANUN:2886` sahte abstention kayıtlarının nihai `dataset_qa_5000.jsonl`, `d4_human_audit_gold_test_500.csv` ve D3 LoRA (`12.000/1.500`) setlerine doğrudan taşınmış olma riski yüksektir; D2/D3 denetçisi nihai split ayrımını ve 2886 abstention kayıtlarını kontrol etmelidir. Ayrıca `_ip2_summary.json:49`'daki `shortfalls.train:authority_temporal = 13` açığı, D1'de `baslik` dışlandığı için `quote_verified=False` düşen 110 `authority_temporal` sorusuyla ilişkili olabilir.
- **IP1 (Neo4j graf yapısı):** `d0_pools_and_embed.py:121` `CONTAINS*1..3` sorgusunda 38 maddenin birden fazla yoldan dönmesi, Neo4j grafında bazı `Madde` düğümlerine hem doğrudan `Norm->Madde` hem `Norm->Bolum->Madde` gibi çoklu `CONTAINS` kenarı bağlandığını göstermektedir; IP1 graf yükleme aşamasında denetlenmelidir.
- **D5 (`d5_*`) / `pipeline_state.json`:** `pipeline_state.json` `"D5"`, `"D5_L2"`, `"D5_L4"` fazlarını içerirken `run_ip2.py` yalnızca `D0..D4` çalıştırmaktadır; D5 entegrasyonunun orkestratöre bağlanması D5 denetiminde değerlendirilmelidir.
