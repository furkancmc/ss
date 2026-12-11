# IP2 / D5 Kalite Katmanları ve Nihai Veri Seti Bütünlüğü Denetim Raporu

## Ozet
- **Genel sağlık: Orta-Düşük (Yüksek Riskli Veri Bozulmaları Mevcut).** Nihai dosyalar yapısal olarak eksiksiz (5.000 QA, 500 Robustness, 12.000+1.500 LoRA, 500 CSV), ancak D5 onarım/temizlik adımlarının yan etkileri hem **Gold Test** hem de **IP4 LoRA** eğitim verisinde doğrudan yanlış etiket ve yanlış hukuki cevap üretmiştir.
- **En kritik risk 1 (Gold Test bozulması):** L2 ve L3'teki `[:900]` karakterlik metin kesmesi nedeniyle `50/220` `REPAIR` ve `14/81` `DROP` kararı, gerçekte tam metinde yer alan kanıtı göremeden verilmiş; Gold Test cevaplarına hukuken yanlış ifadeler enjekte edilmiştir (`Q_T_LAW__TE_1104_2`, `Q_T_LAW__TE_1111_1`).
- **En kritik risk 2 (LoRA etiket çelişkisi ve bozuk `DOGRU`/`BELIRSIZ`):** `dataset_ip4_lora_train_12000.jsonl` içinde `688`, `val` içinde `77` benzersiz `(question, chunk_text)` çifti (`1.530/13.500` satır, %11,3) iki zıt sınıfla etiketlidir (`80` çift doğrudan D5 `short_fixed` yan etkisi). Ayrıca `DROP` değişimi `7` `DOGRU` ve `68` `BELIRSIZ` LoRA satırını eski düşürülen sorunun ilgisiz parçasıyla bırakmıştır.
- **En kritik risk 3 (Metrik şişirme ve veri sızıntısı):** "Gold vs. Hard-Negative ROC-AUC = 0.9313" metriğinin %49,4'ü rastgele `irrelevant` negatiflerdir; gerçek zor negatiflerde ROC-AUC `0.8646`'dır. `train`–`test` arasında birebir soru çakışması `0` olsa da cevaplanabilir Gold Test sorularının **%40,5'i (`172/425`)** eğitim setiyle aynı `gold_node_id` maddesini paylaşmaktadır.
- **Raporlama tutarsızlığı:** [`_ip2_summary.json`](../../ip2_dataset/data/_ip2_summary.json) `v1.0` sayılarında donmuş durumdadır; [`d5_quality_report.json`](../../ip2_dataset/data/d5_quality_report.json) ise L3 temizliği öncesi `v1.0` L2 metriklerini `ip2_v1.1_clean` başlığıyla sunmaktadır.

## Bulgular

### [P0] `gold_text_for()` 900 karakter kesmesi nedeniyle geçerli cevapların bozulması ve yanlış düşürülmesi
- Konum: [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L120-L128), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L215), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L210-L218)
- Kanit:
  - `gold_text_for()` her düğümün metnini `nd['metin'][:900]`, toplamı `[:1800]` (Laya/Clef'te `[:1500]`) ile kesiyor.
  - Cevaplanabilir `4.250` QA'nın `1.866`'sında (%43,9) en az bir altın düğüm >900 karakter. Buna karşın L3 `REPAIR` kararlarının `190/220`'si (%86,4) ve `DROP` kararlarının `75/81`'i (%92,6) >900 karakter düğümlerde gerçekleşmiş.
  - `evidence_quote` metni `d0_node_index.json`'da tam olarak bulunup `[:900]` ile kesilen `209` QA'nın `63`'ü düşük rerank (`<0.35`), `20`'si Laya `DESTEKSIZ` bayrağı almış; L3'te **`50/220` `REPAIR`** ve **`14/81` `DROP`** doğrudan bu kesme yüzünden tetiklenmiştir.
  - Gold Test somut örneği (`Q_T_LAW__TE_1104_2`, [dataset_qa_5000.jsonl](../../ip2_dataset/data/dataset_qa_5000.jsonl)): Onarım öncesi Taşınır Mal Yönetmeliği Md.4'teki doğru "hurda" tanımı varken, 900. karakterde kesildiği için DeepSeek cevabı *"Taşınır Mal Yönetmeliği'nin 4. maddesinde hurda tanımı yer almamakta olup..."* şeklinde hukuken yanlış hale getirmiş. Benzer biçimde `Q_T_LAW__TE_1111_1` (Gold Test) yanlışlanmış, `Q_T_LAW__TE_1116_3` geçerli olduğu halde `DROP` edilmiştir.
- Etki: Gold Test ve eğitim setine hukuken hatalı "altın cevaplar" enjekte edilmiş, geçerli `single_article` ve `law_regulation` soruları gereksiz yere düşürülmüştür.
- Onerilen duzeltme: L2/L3'te tam düğüm metni (Neo4j'den çekilen kesintisiz `m.metin` veya en az 4.000-6.000 karakter + `evidence_quote` penceresi) kullanılmalı; kesilmiş metinler üzerinde `REPAIR`/`DROP` yapılan kayıtlar geri alınarak yeniden denetlenmelidir.
  ```python
  # d5_layer3_4_clean_and_stats.py / d5_layer2_discriminative.py
  parts.append(f"[{nd['id']} | {nd['name']}] {nd['metin']}")  # [:900] kesmesini kaldır
  return "\n".join(parts)[:6000]
  ```
- Duzeltme eforu: M

### [P0] LoRA setlerinde %11,3 çelişkili etiket (`688` train + `77` val çifti) ve `short_fixed` kaynaklı altın kanıt sızıntısı
- Konum: [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L434-L442), [dataset_ip4_lora_train_12000.jsonl](../../ip2_dataset/data/dataset_ip4_lora_train_12000.jsonl), [dataset_ip4_lora_val_1500.jsonl](../../ip2_dataset/data/dataset_ip4_lora_val_1500.jsonl)
- Kanit:
  - Satır 434-437: `len(chunk_text) < 35` koşulunda hem `DOGRU` hem `BELIRSIZ` satırları aynı `f"[{r['chunk_node_id']}] {src_q['evidence_quote']}"` dizesiyle dolduruluyor.
  - Sonuç: `dataset_ip4_lora_train_12000.jsonl` içinde **`80`** `(DOGRU, BELIRSIZ)` çifti birebir aynı `(question, chunk_text)` ile zıt etiketli (örn. `IP4_TRAIN_02686` `DOGRU` vs `IP4_TRAIN_02687` `BELIRSIZ`, metin: `"[YONETMELIK:26315:MADDE:3:FIKRA:1:BENT:A] Bakanlık: Maliye Bakanlığını,"`). Toplamda `114` train + `2` val `BELIRSIZ` kaydına tam altın kanıt/cevap yazılmış.
  - Ek olarak D5'in tespit etmediği D3 kaynaklı `600` train + `75` val `('BELIRSIZ', 'borderline_topic')` vs `('YANLIS', 'hard_negative')` (tüm 675 abstention sorusunun %100'ü), `8` `missing_hop` vs `hard_negative` ve `2` `missing_hop` vs `DOGRU` çakışması ile toplam `765` çelişkili çift (`1.530/13.500` satır) mevcut.
- Etki: IP4 CRAG sınıflandırıcısı aynı girdi için eşzamanlı olarak hem `DOGRU` hem `BELIRSIZ` (veya hem `BELIRSIZ` hem `YANLIS`) öğrenmeye zorlanır; doğrulama metrikleri gürültülü ve tutarsız hale gelir.
- Onerilen duzeltme: `BELIRSIZ` için asla tam `evidence_quote`/`expected_answer` yazılmamalı (kısa maddelerde `truncated_partial` yerine farklı `missing_hop`/kısmi bağlam üretilmeli) ve yazım öncesi `(question, chunk_text)` bazlı etiket çelişki kontrolü (`assert`) eklenmelidir.
  ```python
  if len((r.get("chunk_text") or "").strip()) < 35:
      if r["label"] == "DOGRU" and src_q:
          r["chunk_text"] = f"[{r['chunk_node_id']}] {src_q.get('evidence_quote', '')}"
      elif r["label"] == "BELIRSIZ":
          # Tam kanıt yerine kısmi/komşu düğüm seç veya kaydı yeniden örnekle
          ...
  ```
- Duzeltme eforu: M

### [P0] `DROP` yedek değişiminin (`replaced_from_reserve`) LoRA `DOGRU`/`BELIRSIZ`, Robustness `missing_chunk` ve QA bütünlüğünü bozması
- Konum: [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L278-L365), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L388-L426), [dataset_qa_5000.jsonl](../../ip2_dataset/data/dataset_qa_5000.jsonl), [dataset_robustness_test_500.jsonl](../../ip2_dataset/data/dataset_robustness_test_500.jsonl)
- Kanit:
  - **LoRA `DOGRU` bozulması (`7` train satırı):** Satır 420-423'te `node_by_id.get(gid)` `None` dönünce `chunk_node_id`/`chunk_text` güncellenmemiş; `IP4_TRAIN_10066`, `10069`, `10132`, `10135`, `10141`, `10147`, `10159` kayıtları eski düşürülen sorunun ilgisiz kanun metnini `DOGRU` etiketiyle taşıyor (örn. `IP4_TRAIN_10135`: 3238 Geçici Md.3 sorusuna `DOGRU` olarak `657 Md.7` siyasi parti yasağı metni!).
  - **LoRA `BELIRSIZ` bozulması (`56/58` train, `12/12` val):** Satır 418 yalnızca `r["label"] == "DOGRU"` dalını güncelliyor; `68` `BELIRSIZ` satırında yeni soru eski sorunun ilgisiz parçasıyla eşleşik kalmış.
  - **Robustness `missing_chunk` bozulması (`3/3` kayıt):** Satır 389-395 `injected_chunks`'ı güncellemiyor (`ROB_MISS_0136`: `gold=['KANUN:6136:GECICI_MADDE:6']`, `injected=[('KANUN:5018:MADDE:18')]`; `ROB_MISS_0176` ve `0183` de aynı). Ayrıca satır 392 yalnızca bu `8` kayda `category` anahtarı ekleyerek `492`/`8` şema ayrımı yaratmış.
  - **QA 5000 tekrar ve şema sapması:** `reserve_pool` D2 deduplication'dan geçmeden [`d1_raw_qa.jsonl`](../../ip2_dataset/data/d1_raw_qa.jsonl)'dan okunduğu için `2` tam tekrar grubu (`5` kayıt: `val`'da `Q_T_MULT_VA_0777_1 == Q_T_MULT_VA_0750_1`, `train`'de `Q_T_AUTH_TR_1207_3 == Q_T_AUTH_TR_1147_4 == Q_T_AUTH_TR_1152_4`) oluşmuş. `81` `replaced_from_reserve` kaydında `rerank_gold_score`, `laya_*`, `clef_*` anahtarları yok (`4.919` kayıtta `28` anahtar, `81` kayıtta `23` anahtar; [`d4_human_audit_gold_test_500.csv`](../../ip2_dataset/data/d4_human_audit_gold_test_500.csv) içinde `11` cevaplanabilir Gold Test satırında L2 sütunları boş). Bu `81` kayıt L1/L2'den geçmediği için `3` yeni `quote_not_verified` ve `5` yeni `target_norm_spoiler` eklenmiştir.
- Etki: Eğitimde yanlış pozitifler, dayanıklılık testinde bozuk senaryolar, doğrulama setinde birebir tekrar ve şema kırılması oluşmuştur.
- Onerilen duzeltme: `reserve_pool` D2 deduplication + L1/L2 süzgecinden geçirilmeli, şema alanları (`None` ile) eşitlenmeli; değiştirilen QA'ların LoRA (`DOGRU` + `BELIRSIZ`) ve Robustness (`injected_chunks`) türevleri D3 mantığıyla sıfırdan yeniden üretilmelidir.
- Duzeltme eforu: M

### [P0] "Gold vs. Hard-Negative ROC-AUC = 0.9313" metriğinin rastgele negatiflerle şişirilmesi ve ön-temizlik metriklerinin `v1.1_clean` olarak sunulması
- Konum: [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L6-L11), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L498-L503), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L542-L562), [d5_quality_report.json](../../ip2_dataset/data/d5_quality_report.json#L31-L41)
- Kanit:
  - [`d5_l2_rerank.jsonl`](../../ip2_dataset/data/d5_l2_rerank.jsonl) içindeki `4.001` negatifin `1.975`'i (%49,4) kolay rastgele `irrelevant` (`1.912`, ortalama `0.0009`) + `irrelevant_result` (`63`, ortalama `0.0008`) olup tek başına ROC-AUC=`0.9998` üretiyor.
  - Yalnızca gerçek zor negatifler (`hard_negative` `1.913` + `wrong_chunk` `113` = `2.026`, ortalama `0.2543`) üzerinden hesaplanan **gerçek Gold vs. Hard-Negative ROC-AUC = `0.8646`** (raporlanan `0.9313`'ten `-0.0667` düşük).
  - Ayrıca [`d5_quality_report.json`](../../ip2_dataset/data/d5_quality_report.json) `dataset_version: "ip2_v1.1_clean"` altında L3 onarım/değişim ÖNCESİ L2 skorlarını raporluyor; [`dataset_qa_5000.jsonl`](../../ip2_dataset/data/dataset_qa_5000.jsonl) içindeki `220` `repaired` kaydın `61`'inde hâlâ eski `laya_destek: "DESTEKSIZ"`, `151`'inde eski `rerank_gold_score < 0.35` değeri duruyor.
- Etki: Tez/akademik raporda `v1.1_clean` kalitesi ve zor-negatif ayırt ediciliği metodolojik olarak olduğundan yüksek gösterilmektedir.
- Onerilen duzeltme: ROC-AUC `hard_negative` ve `irrelevant` için ayrı raporlanmalı; L3 sonrası değişen `220+81` QA ile temizlenen `86` negatif L2'den yeniden geçirilerek `v1.1_clean` metrikleri güncellenmelidir.
  ```python
  hard_neg = [r["neg_score"] for r in rr_map.values() if r.get("neg_kind") in ("hard_negative", "wrong_chunk")]
  irrel_neg = [r["neg_score"] for r in rr_map.values() if r.get("neg_kind") in ("irrelevant", "irrelevant_result")]
  ```
- Duzeltme eforu: S

### [P1] Eğitim/Test ayrımında düğüm bazlı veri sızıntısı (%40,5) ve yetersiz L1 örtüşme denetimi
- Konum: [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L110-L116), [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L195-L199), [dataset_qa_5000.jsonl](../../ip2_dataset/data/dataset_qa_5000.jsonl)
- Kanit:
  - L1 yalnızca `q.lower()` birebir eşleşmesine bakıp `exact_split_overlap: 0` raporluyor.
  - Gerçek veride `train` (`1.054` benzersiz altın düğüm) ile `test` (`154` benzersiz altın düğüm) arasında **`38` ortak `gold_node_id`** (`7` birebir aynı düğüm kümesi) var; `425` cevaplanabilir Gold Test sorusunun **`172`'si (%40,5)** eğitim setiyle aynı kanun maddesini paylaşıyor (örn. `KANUN:5018:GECICI_MADDE:3` üzerinde testteki `Q_T_SING_TE_0283_1` ve eğitimdeki `Q_T_LAW__TR_0879_1` aynı muhasebe standartları yetkilisini soruyor).
  - Ayrıca `train`–`test` arasında token Jaccard `0.833` olan yakın tekrar (`Q_T_DEFI_TE_0438_1` / `Q_T_DEFI_TR_0397_1`) ve aynı split içinde `133` yakın tekrar çifti (`30`'u `replaced_from_reserve` kaynaklı) mevcut.
- Etki: LoRA/GraphRAG modelleri değerlendirilirken test setinde daha önce eğitimde ezberlenmiş kanun maddeleri üzerinden şişmiş doğruluk elde edilir.
- Onerilen duzeltme: L1'e düğüm/madde örtüşmesi ve embedding kosinüs/Jaccard yakın-tekrar denetimi eklenmeli; gerçek genelleme ölçümü için test split'i ya düğüm-ayrık (node-disjoint) yeniden bölünmeli ya da raporlamada `seen-node` vs `unseen-node` ayrımı yapılmalıdır.
- Duzeltme eforu: M

### [P1] `_ip2_summary.json` dosyasının `v1.0`'da kalması ve gerçek veriyle sayısal çelişkisi
- Konum: [_ip2_summary.json](../../ip2_dataset/data/_ip2_summary.json#L2-L44), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L542-L576)
- Kanit:
  - [`_ip2_summary.json`](../../ip2_dataset/data/_ip2_summary.json) hâlâ `"dataset_version": "ip2_v1.0"` yazıyor ve gerçek [`dataset_qa_5000.jsonl`](../../ip2_dataset/data/dataset_qa_5000.jsonl) sayılarıyla çelişiyor:
    - `single_article`: rapor `1015` vs gerçek `977`
    - `multi_hop`: rapor `1249` vs gerçek `1288`
    - `authority_temporal`: rapor `487` vs gerçek `486`
    - `qa_by_model`: `gemma-4-31b` `2509` vs `2462`; `deepseek-v4.1-flash` `1741` vs `1788`
    - `final_dual_consensus_pct`: `90.92` vs `91.36`
- Etki: Özet dosyayı okuyan aşağı akış script'ler veya tez tabloları eski `v1.0` dağılımlarını gerçek `v1.1_clean` verisi sanarak raporlar.
- Onerilen duzeltme: `d5_layer3_4_clean_and_stats.py` sonunda `_ip2_summary.json` da `cleaned_qa`, `rob` ve LoRA güncel sayılarıyla senkronize edilmelidir.
- Duzeltme eforu: S

### [P1] `d0_node_index.json` dışında kalan `138` altın düğümde döngüsel kendi-kendini doğrulama
- Konum: [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L120-L128), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L210-L218)
- Kanit:
  - `138` cevaplanabilir QA'nın (`123` tüm düğümleri, `15` kısmi; `118` `authority_temporal`, `15` `multi_hop`, `5` `definition`) `gold_node_ids` değerleri [`d0_node_index.json`](../../ip2_dataset/data/d0_node_index.json) içinde yok (`d0_node_index` en kısa metin uzunluğu 30 karakter; ayrıca `15` eksik düğümün normu [`step4a_stub_norms.json`](../../data/step4a_stub_norms.json) listesinde: `KANUN:442`, `KHK:652`, `YONETMELIK:26315`, `KANUN:5345`).
  - `gold_text_for()` düğüm bulamadığında `it["evidence_quote"]` alanına geri dönüyor; böylece Laya, Clef ve DeepSeek cevabı gerçek graf düğümü yerine LLM'in kendi ürettiği `evidence_quote` ile doğruluyor (`15` kısmi kayıtta ise eksik atlama sessizce düşürülüyor).
- Etki: `123` kayıtta kaynak graf eşleşmesi doğrulaması döngüsel (self-referential) hale gelmiş, `15` çoklu-atlamalı kayıtta eksik bağlamla yanlış bayrak üretilmiştir.
- Onerilen duzeltme: D5 düğüm metinlerini `d0_node_index.json`'da bulamadığında canlı Neo4j'den (veya tam düğüm önbelleğinden) okumalı; `evidence_quote` geri dönüşü bir doğrulama hatası olarak bayraklanmalıdır.
- Duzeltme eforu: S

### [P1] L2 Reranker'ın eksik kapsamı ve `neg_by_qa` üzerine yazma hatası
- Konum: [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L6-L11), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L107-L118), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L160-L182)
- Kanit:
  - Docstring her QA için `[gold_chunk, hard_negative_chunk, irrelevant_chunk]` üçlüsünü ve "500 Dayanıklılık Gold Test parçalarının tamamını" skorladığını iddia ediyor.
  - Gerçekte `neg_by_qa[source_qa_id]` sözlüğü her QA için tek negatif saklayıp öncekini eziyor (`train`'de `600`, `val`'de `75` QA'da 2 `YANLIS` satırı var). [`d5_l2_rerank.jsonl`](../../ip2_dataset/data/d5_l2_rerank.jsonl) içinde Gold Test'teki `425` cevaplanabilir QA'nın `249`'unda `neg_score: None`; `500` dayanıklılık kaydının sadece `176`'sı (`113` `wrong_chunk`, `63` `irrelevant_result`) skorlanmış, `conflicting_chunk` (`125`), `missing_chunk` (`125`) ve `abstention` (`75`) hiç rerank edilmemiştir.
- Etki: Hem sahte-negatif temizliği (`neg_score >= 0.85`) yalnızca skorlanabilen tek negatif koluna uygulanabilmiş, hem de dayanıklılık testinin %64,8'i reranker denetiminden geçmemiştir.
- Onerilen duzeltme: `neg_by_qa` `dict[str, list[dict]]` yapılarak her QA'nın tüm `YANLIS` ve dayanıklılık parçaları tek `/rerank` çağrısında birlikte skorlanmalıdır.
- Duzeltme eforu: S

### [P1] L4 Hakemler Arası Uzlaşı (IAA) hesaplamasında metodolojik uyumsuzluk ve kritik düşük uzlaşı
- Konum: [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L465-L496), [d5_quality_report.json](../../ip2_dataset/data/d5_quality_report.json#L58-L87)
- Kanit:
  - `laya_vs_clef_gold_test` (`n=425`): `cohen_kappa = 0.0187` (şans düzeyinde). Karışıklık matrisi: `(DESTEKLI, DESTEKLI)=371`, `(DESTEKLI, KISMEN)=38`, `(DESTEKSIZ, DESTEKLI)=14`, `(DESTEKSIZ, KISMEN)=2`; Clef hiç `DESTEKSIZ` (`0`), Laya hiç `KISMEN` (`0`) vermemiş — iki hakem neredeyse tamamen ayrık alt kümeleri bayraklıyor.
  - `krippendorff_alpha_nominal_4judges` (`0.3145`), ham `d1_raw_qa.jsonl` (5.992 kayıt) üzerindeki 3 LLM jürisinin `PASS/FAIL` kararları ile yalnızca seçilmiş cevaplanabilir 4.250 kayda uygulanan Laya'nın `DESTEKLI / değil` kararlarını tek matriste birleştiriyor. `3llm_juries` Alpha değeri de `0.3637` olup standart `≥0.67` eşiğinin çok altındadır.
- Etki: Akademik doğrulama tablosunda elma-armut karşılaştırması yapılmakta; ayrıca `κ=0.0187` ve `α=0.3145` veri kalitesinde ciddi hakem uyuşmazlığına işaret etmektedir.
- Onerilen duzeltme: Krippendorff's Alpha yalnızca aynı evren ve aynı görev tanımındaki hakemler için (ör. 3 LLM jürisi ham havuzda, Laya+Clef 3 sınıflı ordinal/nominal olarak Gold Test'te) ayrı hesaplanmalı; düşük `κ` nedeni (Clef'in `KISMEN` eşiği ve 900-karakter kesmesi) giderilmelidir.
- Duzeltme eforu: S

### [P1] Çözülmeden kalan L1 yapısal bayrakları ve denetlenmemiş `passed_all_layers` etiketleri
- Konum: [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L133-L142), [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L202-L216), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L195-L204)
- Kanit:
  - Nihai [`dataset_qa_5000.jsonl`](../../ip2_dataset/data/dataset_qa_5000.jsonl) içinde hâlâ `373` `multi_node_under_2` (çoklu-atlamalı/kanun-yönetmelik kategorisinde tek düğüm), `99` `target_norm_spoiler` (soruda hedef kanun numarası sızması; L1'de `95` iken yedekle `99`'a çıkmış), `409` `single_or_low_jury_consensus` ve `55` `quote_not_verified` (`41` `verified_keep`, `11` `repaired`, `3` `replaced_from_reserve`, tamamı `authority_temporal`) mevcut.
  - Ayrıca `750` `abstention` kaydı L2 ve L3'ten hiç geçirilmediği halde satır 363'te `"audit_status": "passed_all_layers"` etiketi alıyor.
- Etki: `multi_hop` ve `law_regulation` değerlendirme dilimleri tek-düğümlü ve spoiler içeren sorularla kirlenmiş; `passed_all_layers` etiketi gerçekte denetlenmemiş kayıtları kapsadığı için yanıltıcıdır.
- Onerilen duzeltme: `multi_node_under_2` kayıtları yeniden kategorize edilmeli veya çoklu-düğümle tamamlanmalı; `abstention` için ayrı `audit_status: "l1_only_abstain"` kullanılmalı; `repaired` sonrası `evidence_quote` ve `quote_verified` yeniden doğrulanmalıdır.
- Duzeltme eforu: M

### [P2] `d5_layer3_4_clean_and_stats.py` idempotent değil ve yerinde (non-atomic) dosya üzerine yazıyor
- Konum: [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L327-L368), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L405-L445), [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L182-L184)
- Kanit:
  - Tüm nihai JSONL dosyaları yedeksiz `"w"` moduyla doğrudan üzerine yazılıyor (kesinti anında dosya boşalır/bozulur).
  - Script ikinci kez çalıştırıldığında: `DROP` edilen ID'ler artık `QA_PATH`'te olmadığından `replaced_map` boş kalır, [`d5_quality_report.json`](../../ip2_dataset/data/d5_quality_report.json) `replaced_from_reserve: 0` yazar ve `fn_set` negatifleri yeniden rastgele değiştirilir.
  - Satır 326-361 kenar durumu: `act == "REPAIR"` ama `len(repaired_answer) < 25` olursa `action_counts["REPAIR"]` artırıldığı halde kayıt `else` dalına düşüp onarılmadan `verified_keep` işaretlenir (mevcut koşuda 0 kez tetiklense de mantık hatasıdır).
- Etki: Tekrar çalıştırılabilirlik (reproducibility) bozulur ve olası kesintide nihai veri dosyaları geri dönülemez biçimde bozulabilir.
- Onerilen duzeltme: Giriş (`*_v1.0.jsonl`) ve çıkış (`*_v1.1_clean.jsonl`) yolları ayrılmalı; yazımlar geçici dosyaya yapılıp `os.replace()` ile atomik taşınmalıdır.
- Duzeltme eforu: S

### [P2] `conflicting_chunk` L1 düzeltmesinde sabit `[0]` tekrarı ve 2 atlanan farklı-kanun mülga kaydı
- Konum: [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L157-L180), [dataset_robustness_test_500.jsonl](../../ip2_dataset/data/dataset_robustness_test_500.jsonl)
- Kanit:
  - Satır 161 ve 165'te `exc_by_src[...][0]` ve `mulga_by_norm[g_norm][0]` sabit ilk elemanı seçtiği için `KANUN:5018:MADDE:59` `13` kez, `KANUN:4734:GECICI_MADDE:17` `5` kez tekrarlanmış.
  - `ROB_CONF_0284` (`YONETMELIK:9014`) ve `ROB_CONF_0332` (`YONETMELIK:26315`) `d0_node_index.json`'da bulunmadığı için 3 öncelik de başarısız olmuş (`replacement = None`) ve farklı kanundan mülga parçalar (`657 Geç.Md.17 (MULGA) (MULGA)`, `3359 Md.5 (MULGA) (MULGA)`) düzeltilmeden kalmış.
- Etki: Dayanıklılık testinde `conflicting_chunk` çeşitliliği düşüyor ve 2 kayıtta hedeflenen düzeltme uygulanmamış oluyor.
- Onerilen duzeltme: Deterministik bir seed/sayaçla havuz içi döngüsel seçim (`mulga_by_norm[g_norm][i % len(...)]`) yapılmalı ve `node_pos_by_id`'de olmayan düğümler için norm bazlı veya soru-metni embedding geri dönüşü eklenmelidir.
- Duzeltme eforu: S

### [P2] Dosya I/O darboğazı, sessiz hata yutma, boş `forbid_norms` ve kırılgan `has_target_spoiler`
- Konum: [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L43-L54), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L183-L189), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L233-L239), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L263-L269), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L439)
- Kanit:
  - `d5_layer2_discriminative.py:184,234` her tek kayıt için global kilit altında JSONL dosyasını açıp kapatıyor (~8.925 `open/write/close`).
  - L2 (`188,238`) ve L3 (`268`) worker hataları yalnızca `print` edilip yutuluyor; başarısız çağrılar özet raporuna veya çıkış koduna yansımıyor. L3 satır `263`, `pmap`'te eksik dönen kayıt olsa bile `done_l3["n"] += len(batch)` artırıyor.
  - `d5_layer3_4_clean_and_stats.py:439` kısa `YANLIS` düzeltmesinde `pick_clean_negative(set())` çağırarak altın normu yasaklamıyor.
  - `has_target_spoiler()` yalnızca `gids[1]`'e bakıyor (`len(gids) >= 3` olan `44` QA'daki 3.+ düğümleri atlıyor) ve kelime sınırı (`\b`) olmadan ham `norm_no in q` kontrolü yapıyor (`<=3` haneli `norm_no` içeren `26` eşleşme mevcut).
- Etki: Gereksiz I/O gecikmesi, sessiz eksik kayıt riski ve kısa negatif düzeltmesinde aynı-norm sızıntısı olasılığı.
- Onerilen duzeltme: JSONL dosya tanıtıcıları thread havuzu dışında bir kez açılıp `flush()` edilmeli; başarısız ID sayısı takip edilip nonzero çıkış/uyarı üretilmeli; `439`'da `gnorms` geçilmeli; `has_target_spoiler` tüm `gids[1:]` için `\b{re.escape(norm_no)}\b` kullanmalıdır.
- Duzeltme eforu: S

### [P3] Kullanılmayan kod/importlar, yanlış concurrency yorumu ve eksik `StateTracker` kapanışları
- Konum: [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L20), [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L59), [d5_layer1_deterministic.py](../../ip2_dataset/src/d5_layer1_deterministic.py#L65), [d5_layer2_discriminative.py](../../ip2_dataset/src/d5_layer2_discriminative.py#L241-L253), [d5_layer3_4_clean_and_stats.py](../../ip2_dataset/src/d5_layer3_4_clean_and_stats.py#L44), [pipeline_state.json](../../ip2_dataset/data/pipeline_state.json#L2-L11)
- Kanit:
  - `d5_layer1_deterministic.py`'de `import re` ve `node_by_id` hiç kullanılmıyor; `tracker.set_phase("D5_L1", "running", ...)` çağrılıp `mark_phase_done` hiç çağrılmıyor (`pipeline_state.json`'da `D5_L1` ve `D5_L3` tamamlanmış fazlarda yok).
  - `d5_layer3_4_clean_and_stats.py:44`'teki `NODE_EMB_PATH` kullanılmıyor.
  - `d5_layer2_discriminative.py:241` yorumda `clef: 1w -> toplam 5 paralel` yazarken satır `253`'te `3` worker (`toplam 7`) veriliyor.
- Etki: Bakım ve izlenebilirlik karmaşası.
- Onerilen duzeltme: Ölü tanımlar temizlenmeli, `D5_L1`/`D5_L3` için `mark_phase_done` eklenmeli ve yorum-kod eşleştirilmelidir.
- Duzeltme eforu: S

## Dogrulanan Saglam Noktalar
- **Dosya bütünlüğü ve satır sayıları:** [`dataset_qa_5000.jsonl`](../../ip2_dataset/data/dataset_qa_5000.jsonl) (`5.000` benzersiz ID; `train=4000`, `val=500`, `test=500`), [`dataset_robustness_test_500.jsonl`](../../ip2_dataset/data/dataset_robustness_test_500.jsonl) (`500` benzersiz ID; 4 senaryo x 125), [`dataset_ip4_lora_train_12000.jsonl`](../../ip2_dataset/data/dataset_ip4_lora_train_12000.jsonl) (`12.000`), [`dataset_ip4_lora_val_1500.jsonl`](../../ip2_dataset/data/dataset_ip4_lora_val_1500.jsonl) (`1.500`) ve [`d4_human_audit_gold_test_500.csv`](../../ip2_dataset/data/d4_human_audit_gold_test_500.csv) (`500` satır, test ID sırası QA test split ile birebir eşleşik) bozuk JSON/CSV satırı olmadan ayrıştırılabiliyor.
- **Kısa/boş metin ve `abstention` hijyeni:** `dataset_qa_5000.jsonl` içinde `<25` karakter soru veya cevap `0`; `750` (%15,0) `abstention` kaydının tamamında `gold_node_ids=[]`, `hop_count=0` ve standart ret cümlesi tutarlı; cevaplanabilir kayıtlarda ret cümlesi sızıntısı `0`. LoRA train/val ve Robustness dosyalarında boş veya `<35` karakter `chunk_text` sayısı `0`.
- **Referans ve split bütünlüğü (LoRA & Robustness -> QA):** Tüm `12.000` LoRA train, `1.500` LoRA val ve `500` Robustness kaydının `source_qa_id` değeri `dataset_qa_5000.jsonl` içinde mevcut (`missing_src=0`), split uyumu %100 (`wrong_split=0`), soru metinleri senkron (`q_mismatch=0`) ve hiçbir `YANLIS` LoRA/Robustness satırında `chunk_node_id` altın düğümlerle çakışmıyor (`gold_in_yanlis=0`, `wrong_is_gold=0`).
- **Kosinüs benzerliği ve istatistik fonksiyonları:** `d0_node_embeddings.npy` (`9222 x 1024`) tüm satırlarda tam L2-normalize (`norm min=1.000000, max=1.000000`), bu nedenle L1'deki iç çarpım (`node_mat @ node_mat[pos]`) doğru kosinüs benzerliği verir. `d5_quality_report.json` içindeki L2/L3/L4 sayıları ham checkpoint'lerle ([`d5_l2_rerank.jsonl`](../../ip2_dataset/data/d5_l2_rerank.jsonl) `4.250`, [`d5_l2_laya.jsonl`](../../ip2_dataset/data/d5_l2_laya.jsonl) `4.250`, [`d5_l2_clef.jsonl`](../../ip2_dataset/data/d5_l2_clef.jsonl) `425`, [`d5_l3_repairs.jsonl`](../../ip2_dataset/data/d5_l3_repairs.jsonl) `693` = `392 KEEP + 220 REPAIR + 81 DROP`; `86` FN = `3 rob + 72 train + 11 val`) birebir örtüşmektedir.
- **Not (Neo4j canlı doğrulaması):** [`d5_layer1_audit.json`](../../ip2_dataset/data/d5_layer1_audit.json) `v1.0` üzerinde `gold_node_not_real_in_neo4j = 0` raporlamışsa da, denetimde canlı Neo4j sorgulanmadığı için L3 ile sonradan eklenen `81` `replaced_from_reserve` kaydının canlı Neo4j'deki `is_stub: false` durumu **DOGRULANAMADI**.

## Capraz-Notlar
- **IP2 / D0 (`d0_node_index.json`):** Düğüm metinleri D0 aşamasında `1.200` karakterde kesilmiş (`605/9.222` düğüm tam `1.200` karakter) ve `<30` karakterlik düğümler indekse alınmamıştır. Bu durum D5'teki `138` eksik düğüm ve uzun maddelerde bağlam kesilmesi sorunlarının kök nedenlerinden biridir.
- **IP2 / D3 (`d3_robustness`):** LoRA train (`600`) ve val (`75`) setlerindeki tüm `675` `abstention` sorusunda `('BELIRSIZ', 'borderline_topic')` ile `('YANLIS', 'hard_negative')` satırlarının birebir aynı `chunk_text` ile üretilmiş olması D3 kaynaklıdır; `conflicting_chunk` kayıtlarındaki `"(MULGA) (MULGA)"` çift etiketi de D3'ten gelmektedir.
- **IP1 / D0-D2 (Split ayrımı ve dış/stub normlar):** `train`–`test` arasındaki `38` ortak `gold_node_id` (`172/425` Gold Test sorusu) split ayrımının madde/düğüm düzeyinde yapılmamasından kaynaklanmaktadır. Ayrıca [`step4a_stub_norms.json`](../../data/step4a_stub_norms.json) içindeki bazı normların (`KANUN:442`, `KHK:652`, `YONETMELIK:26315`, `KANUN:5345` vb.) `gold_node_ids` içine girmiş olması IP1'deki `is_stub` etiketlemesi ile D0 havuz filtrelemesi açısından ayrıca incelenmelidir.
