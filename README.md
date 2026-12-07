# Mevzuat Bilgi Grafı ve GraphRAG Hattı (16 Mevzuat → Neo4j)

Savunma sanayii ve kamu hukuku eksenindeki 16 mevzuat PDF'inden (15 Kanun + 1 Cumhurbaşkanlığı Kararnamesi) yapısal bilgi çıkarımı yaparak **Neo4j Bilgi Grafı** ve **GraphRAG** mimarisi kurma projesi.

## Kaynak Mevzuat Listesi (16 PDF)
- 244 Sayılı Milletlerarası Andlaşmaların Yapılması, Yürürlüğü ve Yayınlanması Hakkında Kanun
- 2531 Sayılı Kamu Görevlerinden Ayrılanların Yapamayacakları İşler Hakkında Kanun
- 2886 Sayılı Devlet İhale Kanunu
- 2920 Sayılı Türk Sivil Havacılık Kanunu
- 3212 Sayılı Silahlı Kuvvetler İhtiyaç Fazlası Mal ve Hizmetlerinin Satış, Hibe, Devir ve Elden Çıkarılması Hakkında Kanun
- 3238 Sayılı Savunma Sanayii ile İlgili Bazı Düzenlemeler Hakkında Kanun
- 3833 Sayılı TSK Stratejik Hedef Planının Gerçekleştirilmesi Maksadıyla Gelecek Yıllara Sâri Taahhütlere Girişme Yetkisi Verilmesi Hakkında Kanun
- 4734 Sayılı Kamu İhale Kanunu
- 4735 Sayılı Kamu İhale Sözleşmeleri Kanunu
- 4749 Sayılı Kamu Finansmanı ve Borç Yönetiminin Düzenlenmesi Hakkında Kanun
- 5018 Sayılı Kamu Malî Yönetimi ve Kontrol Kanunu
- 5201 Sayılı Harp Araç ve Gereçleri ile Silâh, Mühimmat ve Patlayıcı Madde Üreten Sanayi Kuruluşlarının Denetimi Hakkında Kanun
- 5202 Sayılı Savunma Sanayii Güvenliği Kanunu
- 6136 Sayılı Ateşli Silahlar ve Bıçaklar ile Diğer Aletler Hakkında Kanun
- 657 Sayılı Devlet Memurları Kanunu
- Savunma Sanayii Başkanlığı Hakkında Cumhurbaşkanlığı Kararnamesi

## Tez Dokümantasyonu
Her adımın *ne yaptık, neden böyle yaptık, nasıl uyguladık ve nasıl doğruladık* kayıtları sade Türkçe ile [docs/TEZ_METODOLOJI.md](docs/TEZ_METODOLOJI.md) dosyasında tutulmaktadır.

## Planlanan Çıkarım Hattı
1. **Adım 0 – PDF Yapısal Ayrıştırma:** ✅ Tamamlandı (`src/step0_extract.py`, `src/ocr_winrt.py`, `data/step0_parsed/`)
2. **Adım 1 – Künye & Norm Tipi:** ✅ Tamamlandı (`src/step1_norms.py`, `data/step1_norms.json`)
3. **Adım 2 – Hiyerarşi & Kanonik ID:** ✅ Tamamlandı (`src/step2_hierarchy.py`, `src/verify_step2.py`, `data/step2_hierarchy/`) — 1.198 Madde, 2.923 Fıkra, 1.349 Bent, 0 çakışma.
4. **Adım 3 – Dipnot & Değişiklik Metadata:** Satır içi `(Değişik/Mülga/İptal)` etiketleri ve dipnotların `Degisiklik` düğümlerine bağlanması.
5. **Adım 4 – Atıf Çıkarımı & Çözümleme:** Hibrit regex + LLM çözümleme, atıf türü sınıflandırması, kısayol kenarları ve `TRANSITIONAL_FOR`.
6. **Adım 5 – Kurum, Kavram ve Yetki/Yükümlülük:** Entity resolution + deontik ilişkiler (`ASSIGNS`).
7. **Adım 6 – Neo4j Yükleme & Yapısal Doğrulama:** `schema.cypher`, `UNWIND + MERGE` ve tutarlılık testleri.
8. **Adım 7 – Bağlamsal Embedding, Hibrit İndeks & GraphRAG:** Hiyerarşi başlığı zenginleştirmeli fıkra embedding'leri, BM25 ve Leiden toplulukları.
9. **Adım 8 – Değerlendirme:** Altın küme (Precision/Recall/Macro-F1) ve Düz RAG vs. GraphRAG karşılaştırması.
