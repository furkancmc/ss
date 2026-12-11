# IP2 / D2-D4: Dogrulama, Tekillestirme, Dayaniklilik ve Insan Denetimi Denetim Raporu

## Ozet
- **Genel saglik: Zayif / Kritik veri bozulmasi mevcut.** D2-D4 boru hatti yapisal olarak calismis ve capraz-aile juri ayrimi ile `%15` abstain oranini korumustur; ancak juri baglam kirpmasi, IP4 LoRA egitim uclulerindeki celiskili/kestirme (shortcut) etiketleme, robustness negatiflerindeki ust/alt dugum cakismalari ve D5 sonrasi bayat rapor/CSV senkronizasyonu veri setinin egitim ve olcum gecerliligini dogrudan zedelemektedir.
- **En kritik risk 1 (IP4 LoRA egitimi gecersiz):** `d3_robustness.py`, her abstention sorusunda ayni `(soru, parca)` ciftini hem `YANLIS` hem `BELIRSIZ` olarak etiketlemekte (`lora_train`'de 600, `lora_val`'de 75 celiskili cift; D5 sonrasi toplam 681/76 celiskili cift = `%11,35` train satiri). Ayrica `DOGRU` sinifinin `%97,5`'i `[` onekiyle baslayip `BELIRSIZ`'in `%44,5`'i ` [...]` sonekiyle bittigi icin model hukuki icerik yerine bicim kestirmesi ezberler.
- **En kritik risk 2 (D2 juri yanlis ret patlamasi):** `d2_validate_dedup.py` dugumleri 320, toplam baglami 550 karakterde kestigi icin abstention disi sorularin `%51,2`'sinde (2.605/5.092) `evidence_quote` jurilerden gizlenmis; buna bagli cift-juri ret orani `%4,3`'ten `%34,3`'e (8x) sicramis ve kota doldurmak ugruna 454 (guncel veride 432) uzlasisiz soru final 5.000'e alinmistir.
- **En kritik risk 3 (Robustness gecersizligi ve split sizintisi):** `wrong_chunk`'ta 9/125 (`%7,2`), `conflicting_chunk`'ta 14/125 (`%11,2`) ve `lora_train`'de 113 `YANLIS` kayitta gold maddenin kendi fikrasi/ust maddesi negatif olarak enjekte edilmistir; `conflicting_chunk`'ta 25/30 mulga kaydi yalnizca ilgisiz `(Mülga: ...)` taslagidir. Abstention disi `test` sorularinin `%40,5`'i (172/425) `train` ile ortak `gold_node_id` paylasir.
- **En kritik risk 4 (Artefakt senkronizasyon kopuklugu):** D5 `dataset_qa_5000.jsonl` ve `d4_human_audit_gold_test_500.csv`'yi yerinde degistirdigi halde `d2_validation_report.json`, `d3_robustness_report.json`, `_ip2_summary.json` ve `d4_human_audit_train_spot_200.csv` eski D2-D4 calismasindan bayat kalmistir.

## Bulgular

### [P0] IP4 LoRA egitim/dogrulama kumelerinde ayni (soru, parca) ciftine celiskili etiket atanmasi
- Konum: `ip2_dataset/src/d3_robustness.py:314-320`
- Kanit:
  ```python
  if it["must_abstain"]:
      triples = [
          ("YANLIS", "hard_negative", hard_c),
          ("YANLIS", "irrelevant", irrel_c),
          ("BELIRSIZ", "borderline_topic", hard_c),
      ]
  ```
  `dataset_ip4_lora_train_12000.jsonl` icinde **600** abstention cifti (= 1.200 satir, orn. `IP4_TRAIN_10162` `YANLIS` vs `IP4_TRAIN_10164` `BELIRSIZ`, ikisi de `Q_T_ABST_TR_1276_1` + `KANUN:3238:MADDE:20`) ve `dataset_ip4_lora_val_1500.jsonl` icinde **75** abstention cifti (= 150 satir, orn. `IP4_VAL_01270` vs `IP4_VAL_01272`) birebir ayni `(question, chunk_node_id, chunk_text)` ile iki zit etiket tasir. Ayrica diskteki veride `DOGRU` vs `BELIRSIZ` celiskisiyle birlikte toplam **681** train cifti (`%11,35` satir) ve **76** val cifti (`%10,13` satir) celiskilidir.
- Etki: Ayni girdi icin imkansiz hedef dagilimi olusur; LoRA/QLoRA siniflandiricisi abstention orneklerinde `YANLIS`/`BELIRSIZ` sinirini ogrenemez ve dogrulama metrikleri anlamsizlasir.
- Onerilen duzeltme: Abstention sorulari icin ya 2. farkli bir hard-negative aday (`top_idx` icinden 2. siradaki farkli madde) secilmeli ya da abstention icin yalnizca `YANLIS` uretilip `BELIRSIZ` sinifi yalnizca gercek kismi/celiskili korpus-ici orneklerden olusturulmalidir:
  ```python
  hard_c1, hard_c2, irrel_c = find_negatives(qi, set(), set())
  # Abstention'da dogru kanit korpusta yoktur; her iki parca da YANLIS veya ayri hard_c2 kullanilmali
  ```
- Duzeltme eforu: S

### [P0] IP4 LoRA verisinde yuzeysel bicim sizintisi (shortcut learning) ve kirpilmamis `truncated_partial`
- Konum: `ip2_dataset/src/d3_robustness.py:322-349`
- Kanit:
  - Satir 322-327 `DOGRU` parcasini `f"[{get_chunk(g)['name']}] {get_chunk(g)['text']}"` biciminde sarmalarken `BELIRSIZ` ve `YANLIS` ham `chunk["text"]` kullanir. `dataset_ip4_lora_train_12000.jsonl` sayimi: `[` ile baslayanlar `DOGRU`: **3.315/3.400 (%97,5)**, `BELIRSIZ`: **114/4.000 (%2,85)**, `YANLIS`: **0/4.600 (%0,0)** (`lora_val`: `DOGRU` 413/425, `BELIRSIZ` 2/500, `YANLIS` 0/575).
  - Satir 339 `BELIRSIZ` icin `c0["text"][: max(120, len(c0["text"]) // 2)] + " [...]"` yazar. ` [...]` ile bitenler `BELIRSIZ`: **1.781/4.000 (%44,5)** (`val`: 255/500), `DOGRU`: **0**, `YANLIS`: **0**.
  - `max(120, len // 2)` nedeniyle uzunlugu `<=120` karakter olan dugumler hic kirpilmaz: `lora_train`'de **118**, `lora_val`'de **14** `truncated_partial` kaydi tam metin + `" [...]"` olup cevabi eksiksiz icerdigi halde `BELIRSIZ` etiketlidir.
- Etki: Egitilen CRAG degerlendiricisi yalnizca `[` onekine ve ` [...]` sonekine bakarak yuksek val skoru alir, gercek RAG cikariminda bu isaretler olmadiginda coker.
- Onerilen duzeltme: Tum siniflarda (`DOGRU`, `BELIRSIZ`, `YANLIS`) birebir ayni metin bicimi kullanilmali (`[Ad]` sarmalayicisi ya hepsinde ya hicbirinde olmali), `" [...]"` soneki kaldirilmali ve kisa metinlerde cumle/sozcuk tabanli gercek kirpma (`len(text) // 2` ve en az 1 temel bilgi parcasi eksiltilerek; `<120` karakterse `truncated_partial` yerine baska senaryo) uygulanmalidir.
- Duzeltme eforu: M

### [P0] D2 juri baglam/cevap kirpmasinin kaniti gizleyerek 8 kat yanlis ret uretmesi
- Konum: `ip2_dataset/src/d2_validate_dedup.py:116-117, 210-213`
- Kanit:
  - Satir 211 her dugumu `nd['metin'][:320]` ile, satir 117 birlesik baglami `[:550]` ile, satir 116 cevabi `[:380]` ile keser.
  - `d1_raw_qa.jsonl` (5.992 soru) + `d0_pools.json` olcumu: cevap `>380`: **1.954 (%32,6)**; herhangi bir dugum `>320`: **4.392 (%73,3)**; birlesik `d2_ctx > 550`: **2.256 (%37,7)** (`law_regulation`: **1.100/1.200 = %91,7**, `multi_hop`: **1.032/1.492 = %69,2**); 3 dugumlu **116** soruda 3. dugum juriden tamamen kesilmistir.
  - Abstention disi 5.092 sorunun **2.605'inde (%51,2)** `evidence_quote[:40]` jurinin gordugu `ctx[:550]` icinde yoktur. Kanit gorunurken `dual_fail` **%4,3 (108/2.487)** iken, kanit kesildiginde **%34,3 (894/2.605)** olmaktadir.
  - `deepseek-v4.1-flash` uretimi (`multi_hop` + `law_regulation`) sorularda Gemma vs Qwen **Cohen kappa = 0,204**'e dusmustur (uyum `%81,4`, `PF=103`, `FP=287`).
- Etki: Gecerli cok-sekmeli ve kanun+yonetmelik sorulari jurilerce "uydurma" sanilarak elenmis/dusuk puanlanmis, bunun sonucu olarak `law_regulation` (`test:-24, val:-33, train:-126`) ve `multi_hop` (`train:-54`) kotalari cift-uzlasili sorularla dolamamistir.
- Onerilen duzeltme: `batch_size`'i `4-6`'ya dusurup `ctx` sinirini dugum basina en az `1.200` karakter / toplam `3.000` karaktere, `expected_answer`'i tam metne (veya `>=1.000` karaktere) cikarin; kesme gerekiyorsa `evidence_quote` etrafindaki pencereyi koruyun.
- Duzeltme eforu: S

### [P0] D3 hard-negative yedek akisinda ayni maddenin fikra/ust-dugumunun `YANLIS` ve `conflicting_chunk` olarak etiketlenmesi
- Konum: `ip2_dataset/src/d3_robustness.py:126-144`
- Kanit:
  ```python
  if hard_nd is None:
      for ni in top_idx:
          cand = node_index[int(ni)]
          if cand["id"] not in forbid_ids and len(cand["metin"]) >= 60:
              hard_nd = cand
              break
  ```
  Ilk 40 komsu ayni normdan geldiginde yedek dongu `forbid_norms`'u birakip yalnizca tam ID esitligine bakar; `MADDE:41` ile `MADDE:41:FIKRA:1` ust/alt iliskisini engellemez:
  - `dataset_robustness_test_500.jsonl` `wrong_chunk`: **9/125 (%7,2)** ust/alt dugum cakismasi (orn. `ROB_WRON_0045`: gold `KANUN:657:MADDE:41`, enjekte `KANUN:657:MADDE:41:FIKRA:1`; `ROB_WRON_0019`: gold `KANUN:4749:EK_MADDE:4:FIKRA:1`, enjekte `KANUN:4749:EK_MADDE:4`).
  - `conflicting_chunk`: **14/125 (%11,2)** kayitta `c1`, gold maddenin kendi alt fikrasi/ust maddesidir (orn. `ROB_CONF_0274`: `c0=KANUN:657:MADDE:41`, `c1=KANUN:657:MADDE:41:FIKRA:1`).
  - `dataset_ip4_lora_train_12000.jsonl`: **113** `YANLIS (hard_negative)` kayitta; `lora_val`: **13** `YANLIS` kayitta ayni ust/alt dugum cakismasi vardir (orn. `IP4_TRAIN_00111`: gold `KANUN:2920:MADDE:83`, `YANLIS` parca `KANUN:2920:MADDE:83:FIKRA:2`).
- Etki: Dogru cevabi bizzat tasiyan parcalar testte `YANLIS`/celiskili, egitimde `YANLIS` olarak etiketlenerek hem benchmark'i hem LoRA modelini zehirler.
- Onerilen duzeltme: Aday sayisini artirin (orn. `top_k=200` veya maskelenmis vektorde `argmax`) ve her geciste soy-agaci filtresi uygulayin:
  ```python
  def is_lineage(cid: str, forbid: set[str]) -> bool:
      return any(cid == g or cid.startswith(g + ":") or g.startswith(cid + ":") for g in forbid)
  ```
- Duzeltme eforu: S

### [P0] `conflicting_chunk` senaryosunun anlamsal gecersizligi (rastgele ilgisiz mulga taslaklari ve eksik gold baglam)
- Konum: `ip2_dataset/src/d3_robustness.py:224-252`
- Kanit:
  - Satir 232-234: `elif k % 3 == 0 and mulgas: ml = rng.choice(mulgas)` sorunun konusuyla ilgisiz rastgele bir mulga madde ceker ve `f"{ml['name']} ({ml['durum']})"` ile zaten `(MULGA)` iceren adlara ikinci kez `(MULGA)` ekler.
  - `dataset_robustness_test_500.jsonl` (`conflicting_chunk`, n=125) incelemesi: **30** mulgali kaydin **25'i** yalnizca `(Mülga: ...)` ibaresinden olusan taslaktir (orn. `ROB_CONF_0251`: `c0=KANUN:5018:MADDE:41`, `c1=KANUN:5018:MADDE:59`, `name="5018 Md.59 (MULGA) (MULGA)"`, `text="(Mülga: 22/12/2005-5436/10 md.)"`).
  - **62/125 (%49,6)** kayitta `len(gold_node_ids) >= 2` olmasina ragmen satir 226 yalnizca `gids[0]`'i `gold_c` olarak verir; yani ikinci kanit dugumu eksikken `gold_action="REFINE_AND_ANSWER"` beklenmektedir.
- Etki: Gercek hukuki celiski icermeyen (ilgisiz bir mulga ibaresi veya eksik cok-sekmeli baglam sunan) ornekler uzerinden CRAG'in celiski cozme yetenegi yanlis olculur.
- Onerilen duzeltme: Mulga secimini yalnizca ayni konulu/yuksek kosinus benzerlikli ve gercek hüküm metni iceren (`len >= 120`, `(Mülga:` ile baslamayan) maddelerle sinirlayin; cok-dugumlu sorularda tum `gold_node_ids` metinlerini `injected_chunks`'a ekleyin veya `conflicting_chunk`'i tek-dugumlu sorular + gercek `EXCEPTS`/`AMENDS` komsulariyla kurun; cift `(MULGA)` eklemesini engelleyin.
- Duzeltme eforu: M

### [P1] D2 cift-aile uzlasisinin zorunlu filtre olmamasi: basarisiz ve cift-FAIL sorularin final 5.000'e girmesi
- Konum: `ip2_dataset/src/d2_validate_dedup.py:140-148, 269, 299-301, 315-334`
- Kanit:
  - Satir 299 yorumu `# En az 3.5 ortalama puan altı kesin çöpleri baştan ele` derken satir 300 `if x["consensus_score"] >= 3.0:` kullanir ve `dual_consensus_pass == True` sarti aramaz.
  - `d2_validation_report.json`: `final_dual_consensus_pct = 90.92` (**454** uzlasisiz soru). Guncel `dataset_qa_5000.jsonl`: **432** uzlasisiz soru (`train=326`, `val=67`, `test=39`; ozellikle `law_regulation=219`, `multi_hop=125`).
  - Iki jurinin de `FAIL` verdigi **5** soru `val` setinde yer aliyor (`Q_T_LAW__VA_1089_1`, `1089_2`, `1091_1`, `1091_3`, `1095_4`; Qwen=3/FAIL, DeepSeek=3/FAIL). Bir jurinin `faithfulness=1, overall=1, FAIL` verdigi sorular da `val`'e girmis (`Q_T_MULT_VA_0750_3`, `0751_3`, `0751_4`, skor 3.0).
  - Satir 140-147: LLM JSON'da `v`/`f`/`n`/`o` alanini atlarsa kod sessizce `v="P"` ve puan=`4` (gecer esik) varsayar; satir 269 `consensus` hesabinda `faithfulness >= 4` ve `naturalness >= 4` acikca kontrol edilmez (gercek veride `deepseek` 14, `qwen` 1 kayitta `naturalness < 4` iken `PASS` vermis).
- Etki: Gold `test` ve `val` kumeleri juri tarafindan reddedilmis sorular icerir; eksik alanlar iyimser olarak PASS sayilir.
- Onerilen duzeltme: Eksik juri alanlarini `FAIL`/`0` varsayin; `verdict` yerine `f >= 4 and n >= 4 and o >= 4` kuralini Python'da zorunlu kilin; en azindan `test` ve `val` icin `dual_consensus_pass == True` zorunlulugu getirin (baglam kirpmasi duzeltildiginde havuz fazlasiyla yetecektir).
- Duzeltme eforu: S

### [P1] Train/Val/Test split'leri arasinda yuksek dugum sizintisi ve D3'un "sifir sizinti" iddiasiyla celiski
- Konum: `ip2_dataset/src/d2_validate_dedup.py:307-334`, `ip2_dataset/src/d3_robustness.py:4, 155-368`
- Kanit:
  - `dataset_qa_5000.jsonl` analizi: `test` ile `train` arasinda **38** ortak `gold_node_id` (42 `source_node_id`, 18 ortak norm); abstention disi `test` sorularinin **172/425'i (%40,5)** (`law_regulation`: 93/100, `multi_hop`: 69/125, `single_article`: 10/100) ve `val` sorularinin **164/425'i (%38,6)** `train` ile en az bir `gold_node_id` paylasiyor.
  - `d3_robustness.py:4` "sıfır veri sızıntısıyla" iddiasina karsin, `dataset_ip4_lora_train_12000.jsonl` icindeki `chunk_node_id`'lerin **224/405'i (%55,3)** `dataset_robustness_test_500.jsonl` enjekte parcalariyla ve **67/154'u (%43,5)** `test` gold dugumleriyle aynidir (`lora_train` & `lora_val` ortak dugum: **362/592 = %61,1**).
- Etki: Egitim sirasinda gorulen mevzuat maddeleri testte tekrar karsilastigindan RAG/LoRA genelleme performansi iyimser olculur.
- Onerilen duzeltme: D2 seciminde split'ler arasi `gold_node_id` kesisimini dogrulayan bir kapi (`assert`) ekleyin; D3'te negatif havuzunu (`node_index`) `train`/`val`/`test` dugum kumelerine gore izole edin veya belgeleme iddiasini "soru duzeyinde sifir sizinti, korpus/dugum paylasimli" seklinde durustce duzeltin.
- Duzeltme eforu: M

### [P1] Kategori-ici dedup sinirinin kategoriler/split'ler arasi yakin-kopya kacirmasi ve O(N^2*d) bellek darbogazi
- Konum: `ip2_dataset/src/d2_validate_dedup.py:193-201, 295-305`
- Kanit:
  - Satir 295-304 dedup islemini yalnizca `by_cat_in[cat]` icinde yapar; farkli kategorilerdeki sorular hic karsilastirilmaz. `dataset_qa_5000.jsonl` token-Jaccard `>= 0.80` taramasi: **3** farkli-kategori cift (orn. `0.933`: `Q_T_SING_TR_0211_1` [`single_article`] vs `Q_T_AUTH_TR_1238_1` [`authority_temporal`]; test icinde `0.842`: `Q_T_SING_TE_0276_1` vs `Q_T_AUTH_TE_1274_2`), **1** split-arasi cift (`0.840`: `Q_T_DEFI_TE_0438_1` [`test`] vs `Q_T_DEFI_TR_0397_1` [`train`]) ve **80** ayni-kategori cift (ek olarak D5 yedek eklemesiyle giren 2 birebir ayni soru grubu, 5 satir).
  - Satir 197: `sims = np.dot(np.stack(kept_vecs), v)` dongu icinde her adimda tum `kept_vecs` listesini yeni bir `(k, 1024)` matrisine kopyalar ($O(N^2 \cdot d)$ bellek kopyalamasi).
- Etki: Kategoriler ve split'ler arasinda neredeyse ayni sorular kopya olarak kalir; buyuk veri setlerinde dedup bellek/CPU darbogazina girer.
- Onerilen duzeltme: Dedup'i tum kategoriler uzerinde global (ve `test` oncelikli, sonra `val`, sonra `train` sirasiyla) calistirin; `kept_mat = np.empty((len(items), mat.shape[1]), dtype=np.float32)` on-ayirimi ile `kept_mat[:k] @ v` kullanin (veya `0.88-0.90` esik + normalize edilmis tam metin dedup ekleyin).
- Duzeltme eforu: S

### [P1] D2 kota acigi doldurma mantiginda kategori dagilim kaymasi ve abstain orani bozulma riski
- Konum: `ip2_dataset/src/d2_validate_dedup.py:302-304, 325-334`
- Kanit:
  - `deduped` listesi `by_cat_in` eklenme sirasina gore kategori bloklari halinde biriktirilir; satir 330 `extras = [x for x in deduped if x["split"] == sp and x["id"] not in used_ids]` listeyi puana gore yeniden siralamaz ve `must_abstain=True` kayitlari dislamaz.
  - `d2_validation_report.json`: 3 hucredeki toplam 15 acigin (`val:multi_hop=1`, `val:law_regulation=1`, `train:authority_temporal=13`) tamami ilk kategori olan `single_article`'a yuklenmistir (`1000 -> 1015`).
- Etki: Aciklar tek bir kategoriye yigilarak dagilim kaymasina yol acar; `by_cat_in` sirasi degistiginde `abstention` sinifindan fazla ornek cekilerek `%15` abstain kotasi bozulabilir.
- Onerilen duzeltme: `extras` seciminde `not x["must_abstain"]` filtresi koyun, puana gore global siralayin ve acigi kategoriler arasinda orantili (round-robin) dagitin.
- Duzeltme eforu: S

### [P1] D2/D3/D4 raporlari ve `train_spot_200.csv` ile guncel `dataset_qa_5000.jsonl` arasinda senkronizasyon kopuklugu
- Konum: `ip2_dataset/data/d2_validation_report.json:1-26`, `ip2_dataset/data/_ip2_summary.json:9-21`, `ip2_dataset/data/d4_human_audit_train_spot_200.csv`, `ip2_dataset/data/d4_human_audit_gold_test_500.csv`
- Kanit:
  - Dosya zaman damgalari: `d2_validation_report.json`, `d3_robustness_report.json`, `_ip2_summary.json`, `d4_human_audit_train_spot_200.csv` `09:21-09:23` tarihli; `dataset_qa_5000.jsonl`, `dataset_robustness_test_500.jsonl`, `dataset_ip4_lora_*.jsonl` ve `d4_human_audit_gold_test_500.csv` `12:44` tarihli (D5 tarafindan uzerine yazilmis).
  - `_ip2_summary.json` / `d2_validation_report.json`: `single_article=1015, multi_hop=1249, authority_temporal=487, gemma-4-31b=2509, deepseek=1741, dual_consensus_pct=90.92`; gercek `dataset_qa_5000.jsonl`: `single_article=977, multi_hop=1288, authority_temporal=486, gemma-4-31b=2462, deepseek=1788, dual_consensus_pct=91.36`.
  - `d4_human_audit_train_spot_200.csv` (15 sutun, `split` var, `deepseek_score` yok) ile `d4_human_audit_gold_test_500.csv` (19 sutun, `split` yok, `deepseek_score`/`audit_status` var) farkli semalara sahip; `train_spot_200.csv`'de `dataset_qa_5000.jsonl`'de artik bulunmayan **1** ID (`Q_T_SING_TR_0220_3`) ve **5** eski cevap / **1** eski soru (`Q_T_AUTH_TR_1194_3`, `Q_T_LAW__TR_0847_3`, `0933_4`, `Q_T_MULT_TR_0514_1`, `Q_T_AUTH_TR_1221_1`) mevcut.
- Etki: Raporlanan istatistikler ve insan spot-kontrol CSV'si gercek veri setini yansitmaz; denetciler degismis/silinmis sorulari puanlar.
- Onerilen duzeltme: D4 export ve ozet rapor uretimi D5'ten SONRA tek bir kaynak-dogruluk adimi olarak calistirilmali ve her iki CSV ayni semadan uretilmelidir.
- Duzeltme eforu: S

### [P1] `d4_human_export.py`'de `deepseek_score` eksikligi ve katmanlandirilmamis spot ornekleme yanliligi
- Konum: `ip2_dataset/src/d4_human_export.py:28-69, 79-80`
- Kanit:
  - Satir 29-45 yalnizca `gemma_score` ve `qwen_score` sutunlarini yazar; 3. juri olan `deepseek_score` (ayrica `consensus_score`, `dual_consensus_pass`, `quote_verified`) hic dahil edilmez. `d4_human_audit_train_spot_200.csv`'de **84/200 (%42)** satirda `gemma_score`, **34/200 (%17)** satirda `qwen_score` bos olup ikinci juri puani gorunmez.
  - Satir 80 `rng.sample(train_rows, min(200, len(train_rows)))` katmanlandirmasiz rastgele ornekleme yapar. Sonuc (`train_spot_200` vs `train_4000`): `single_article` **%12,0 (24/200)** vs **%19,4 (778/4000)** (beklenen 38,9; $\chi^2=8,47$), `multi_hop` `%29,5` vs `%25,9`, `law_regulation` `%22,5` vs `%20,0`, `abstention` `%17,0` vs `%15,0`.
- Etki: Insan denetci cift-juri uzlasisini goremez ve `train` spot orneklemi `single_article` kategorisini `%38` oraninda eksik temsil eder.
- Onerilen duzeltme: `fields` listesine `deepseek_score`, `consensus_score`, `dual_consensus_pass` ekleyin; `spot_rows` secimini `category` (ve `dual_consensus_pass`) bazinda orantili katmanli ornekleme ile yapin:
  ```python
  # Her kategoriden round(200 * len(cat_rows) / len(train_rows)) ornek cek
  ```
- Duzeltme eforu: S

### [P2] D3 `missing_chunk` kisa dugum kenar durumu, `irrelevant_result` kisa taslaklari ve senaryolar arasi soru tekrari
- Konum: `ip2_dataset/src/d3_robustness.py:147-148, 201-202, 255-256`
- Kanit:
  - Satir 201 `if len(gids) <= 1 and len(first_c["text"]) > 220:` sarti nedeniyle `<=220` karakterlik tek dugumler kirpilmadan tam metinle `missing_chunk` (`BELIRSIZ`) olarak yazilir (ek olarak guncel veride `ROB_MISS_0136` 1 dugum / 900 karakter / kirpilmamis durumda).
  - Satir 147-148 `low_idx = np.argpartition(sims, 60)[:60]` minimum metin uzunlugu ve `forbid_ids` filtresi koymaz: `lora_train`'de **46**, `lora_val`'de **12** adet `<40` karakterlik parca (`'(b) alt bendinde yazılı kazançlardan,'` vb.) `irrelevant` olarak secilmistir.
  - Satir 220 `test_ans`'i karistirip ilk 125'i `conflicting_chunk` icin aldiktan sonra satir 256 `test_ans[(k + 50) % len(test_ans)]` ile ayni listeden yeniden karistirmadan 63 soru ceker: `conflicting_chunk` ile `irrelevant_result` korpus-ici sorulari **63/63 (%100)** ortusur; 500 robustness kaydi yalnizca **344** benzersiz test sorusunu kapsar (85 soru 2 kez, 28 soru 3 kez, 5 soru 4 senaryoda birden kullanilmistir).
- Etki: Test kapsami daralir ve `irrelevant` sinifinda anlamsiz kisa bent kirintilari yuzeysel ipucu olusturur.
- Onerilen duzeltme: `low_idx` adaylarinda `len(metin) >= 80` ve `not is_lineage(...)` sarti arayin; `test_ans` (425 soru) icinden 4 senaryoya ayrık dilimler (`[0:125]`, `[125:250]`, `[250:375]`, `[375:425]+...`) vererek soru tekrarini minimize edin.
- Duzeltme eforu: S

### [P2] D2'de sessiz batch hata yutma, yaniltici ilerleme sayimi ve deterministik olmayan siralama
- Konum: `ip2_dataset/src/d2_validate_dedup.py:134-158, 285-292`
- Kanit:
  - Satir 144-146 `int(...)` donusumu gecersiz/None degerde `TypeError`/`ValueError` firlatirsa, satir 135'teki append acik dosya blogundan cikilip satir 157'deki `except Exception` tarafindan yutulur; batch'in kalan sorulari yeniden denenmeden sessizce puansiz kalir. Satir 151 `shared_progress["done"] += len(batch)` ise `if not r: continue` ile atlanan kayitlari da tamamlanmis sayar.
  - Satir 285 `scored.sort(key=lambda x: (consensus, quote_verified, consensus_score), reverse=True)` ikincil tie-breaker (`id`) kullanmaz; giris sirasi D1'in cok-is-parcacikli yazim sirasina bagli oldugundan esit puanli sorularda acgozlu dedup sonucu calistirmalar arasi degisir.
- Etki: Hata durumunda sessiz veri/puan kaybi ve tekrar uretilebilirlik (determinizm) kaybi.
- Onerilen duzeltme: Her kaydi ayri `try/except` ile parse edin, basarisiz ID'leri toplayip en az 1 kez yeniden deneyin; `scored.sort` anahtarina deterministik ikincil siralama (orn. `x["id"]`) ekleyin.
- Duzeltme eforu: S

### [P2] D3'te gereksiz tekrar hesaplama ve `node_mat` norm varsayimi
- Konum: `ip2_dataset/src/d3_robustness.py:110, 127, 322-324`
- Kanit:
  - Satir 127 `node_mat @ q_mat[q_idx]` test sorulari icin senaryolar boyunca (4 senaryoya kadar) tekrar hesaplanir.
  - Satir 323 `[f"[{get_chunk(g)['name']}] {get_chunk(g)['text']}" for g in gids if get_chunk(g)["text"]]` ayni `g` icin `get_chunk(g)` fonksiyonunu 3 kez cagirir.
  - Satir 110 `node_mat = np.load(NODE_EMB_PATH)` satir 66-68'deki `q_mat` gibi L2-normalize edilmeden nokta carpimda kullanilir.
- Etki: Gereksiz CPU/dict yuklenmesi ve `d0_node_embeddings.npy` normalize degilse yanlis kosinus siralamasi riski.
- Onerilen duzeltme: `node_mat` yuklendiginde satir 66-68'deki gibi L2-normalizasyon uygulayin, `find_hard_and_irrelevant` sonuclarini `q_idx` bazli cache'leyin ve `get_chunk(g)` sonucunu tek seferde degiskene alin.
- Duzeltme eforu: S

### [P2] D4 CSV cikisinda formul enjeksiyonu korumasi eksikligi ve platforma bagimli yol yazimi
- Konum: `ip2_dataset/src/d4_human_export.py:46-68, 96-97`
- Kanit:
  - Satir 50-68 LLM uretimi `question`/`expected_answer`/`evidence_quote` hucrelerini `=`, `+`, `-`, `@` oneklerine karsi kacirmadan yazar (mevcut disk CSV'lerinde `0` tetiklenen hucre, ancak gelecek uretimler icin acik).
  - Satir 96-97 `str(CSV_TEST_PATH.relative_to(...))` `_ip2_summary.json:24-25`'e Windows ters egik cizgisi (`"ip2_dataset\\data\\..."`) yazar.
- Etki: Excel/Sheets acilisinda formul enjeksiyonu riski ve Linux/macOS araclarinda yol uyumsuzlugu.
- Onerilen duzeltme: Formul karakteriyle baslayan hucrelere tek tirnak (`'`) oneki ekleyen yardimci fonksiyon yazin; satir 96-97'de `.as_posix()` kullanin.
- Duzeltme eforu: S

### [P3] D2 dokumantasyon-kod uyumsuzlugu ve kullanilmayan `time` import'u
- Konum: `ip2_dataset/src/d2_validate_dedup.py:1-7, 20, 154, 299-300`
- Kanit:
  - Docstring satir 1-7: 2 juri (`gemma 4w + qwen 2w`, `batch=8`, toplam 6 worker) yazar; gercek kod satir 105 ve 240-250'de 3 juri (`gemma 2w + qwen 1w + deepseek 1w`, `batch=12`, `global_limit=4`) calistirir.
  - Satir 154 durum mesaji DeepSeek calisirken bile `(Gemma+Qwen)` yazar; satir 299 yorumu `3.5` derken satir 300 `3.0` kullanir; satir 20 `import time` hic kullanilmaz.
- Etki: Bakim zorlugu ve denetim/izleme karisikligi.
- Onerilen duzeltme: Docstring, log metni ve esik yorumunu kodla uyumlu hale getirin; `import time` satirini kaldirin.
- Duzeltme eforu: S

## Dogrulanan Saglam Noktalar
- **Gercek capraz-aile juri ayrimi (`d2_validate_dedup.py:229-265`):** Diskteki `d2_val_gemma.jsonl` (2.992), `d2_val_qwen.jsonl` (5.092) ve `d2_val_deepseek.jsonl` (3.900) dosyalarinda **0** bozuk JSON satiri ve **0** kendi kendini puanlama (`self-judge=0`) vardir. 5.992 ham sorunun tamami (`5.992/5.992`) kendisini uretmeyen tam **2** farkli model ailesi tarafindan puanlanmis; `dataset_qa_5000.jsonl` ile juri dosyalari arasinda **0** puan uyusmazligi saptanmistir.
- **Hedef split ve abstain oranlari (`dataset_qa_5000.jsonl`):** 5.000 benzersiz ID, **0** bozuk satir; split dagilimi tam `train=4.000 / val=500 / test=500`; abstain orani her uc split'te tam **`%15,00`** (`600 / 75 / 75`), `must_abstain == (category == "abstention")` kurali **5.000/5.000** tutarli.
- **Robustness test temel yapi tutarliligi (`dataset_robustness_test_500.jsonl`):** 500 kaydin tamami yalnizca `test` split'inden secilmis (`rob_non_test=0`, `rob_missing_in_qa=0`), 4 senaryo tam `4 × 125 = 500` dengeli, `irrelevant_result` icinde `63 GRAPH_RE_RETRIEVE + 62 ABSTAIN` ayrimi eksiksiz ve bos parca metni yok (`empty_chunk_txt=0`).
- **Guvenlik ve karakter kodlamasi (`d3_robustness.py:33, 72-74`, `d4_human_export.py:46`):** Kodda sabitlenmis API anahtari veya Neo4j parolasi yok (`os.environ`/`.env` kullaniliyor); D4 CSV yazimi `utf-8-sig` ve `newline=""` ile Turkce karakter uyumludur.

## Capraz-Notlar
- **D0 (`ip2_dataset/src/d0_pools_and_embed.py`):** `dataset_qa_5000.jsonl`'deki yuksek `train`/`test` `gold_node_id` ortusmesinin (`test`'te 172/425 = `%40,5`, `val`'de 164/425 = `%38,6`) kok nedeni split atamasinin D0'da yapilmasi; D0 bolme algoritmasinda norm/bagli bilesen izolasyonu incelenmeli.
- **D1 (`ip2_dataset/src/d1_generate_qa.py`):** Uretici model ile kategori birebir ortusuyor (`abstention`=%100 `qwen`, `single_article`/`definition`/`authority_temporal`=%100 `gemma`, `multi_hop`=%100 `deepseek`). Bu durum D2'de juri ciftinin kategoriye gore sabitlenmesine ve model yanliliginin kategoriyle karismasina yol aciyor.
- **D5 (`ip2_dataset/src/d5_layer3_4_clean_and_stats.py`):** D5 adimi `12:44`'te D2-D4 ciktilarini yerinde degistirirken (1) D2/D3/D4 raporlarini ve `d4_human_audit_train_spot_200.csv`'yi guncellememis, (2) `replaced_from_reserve` ile `dataset_qa_5000.jsonl`'ye 2 birebir kopya soru grubu (`Q_T_MULT_VA_0777_1`/`0750_1` ve `Q_T_AUTH_TR_1207_3`/`1147_4`/`1152_4`) eklemis, (3) `dataset_ip4_lora_train_12000.jsonl`'de `DOGRU` vs `BELIRSIZ` arasinda 81 (ve `val`'de 1) birebir ayni metinli celiskili cift ile `ROB_MISS_0136`'da kirpilmamis tek-dugum `missing_chunk` olusturmustur — D5 denetiminde detayli incelenmelidir.
- **Ortak istemci (`ip2_dataset/src/evren_async.py`):** D2 ve D3'un kullandigi `chat_json` / `embed_batch` yeniden deneme, zaman asimi ve JSON ayristirma davranisi kapsam disi oldugundan dogrudan dogrulanmamistir (`DOGRULANAMADI`).
