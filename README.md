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

## Mevzuat Atlası

Proje kökünde sanal ortam etkin durumdayken `python -m ip2_dataset.src.dashboard_server --port 8766` komutunu çalıştırın. [Mevzuat Atlası](http://127.0.0.1:8766/tez) aynı sunucuda [soru izleme paneli](http://127.0.0.1:8766/) ve [akış paneli](http://127.0.0.1:8766/ops) ile birlikte açılır. Ayrı bir Git çalışma dizininden canlı veriyi izlemek için sunucuyu başlatmadan önce PowerShell'de `$env:MEVZUAT_DATA_ROOT` değişkenini canlı deponun tam yoluna ayarlayın. Graf özeti Adım 6 envanterinin anlık görüntüsüdür. Her kalite göstergesinin kaynak raporu ekranda belirtilir.

### Ekranlar ve veri bağlantıları

- **Araştırma** bölümünde soru ve dayanıklılık setleri dosyadan, graf gezgini Neo4j’den okunur. Soru ayrıntısındaki dayanak kimliği ilgili graf düğümüne gider. Neo4j bağlantısı için mevcut `NEO4J_URI`, `NEO4J_USER` ve `NEO4J_PASSWORD` değerleri sunucu ortamından veya veri kökündeki `.env` dosyasından okunur.
- **İzleme** bölümünde model toplamları `pipeline_state.json` dosyasından, kredi tarifesi EVREN istemcisinden gelir. Aşama başına model sayaçları kaynakta bulunmadığı sürece bu döküm boş kalır. Akış kontrol düğmeleri seçili veri kökündeki `ops/control.json` dosyasını günceller.
- **Deneyler** bölümünde sorgu, değerlendirme ve yöntem karşılaştırması için bağlantı noktaları bulunur. `ip2_dataset/src/rag_backend.py` içindeki `RagBackend` sözleşmesini uygulayan bir sağlayıcı `backend` değişkenine bağlandığında uygun yöntemler çalışır. Teslim edilen sağlayıcı bağlı yöntem bildirmez.
- Değerlendirmede yalnızca test bölümü kullanılır. Alt düğümler madde kimliğine indirgenir. Yanıttan kaçınma ayrı değerlendirilir. Karşılaştırma aynı test seçimini her iki yönteme verir. Ölçüm kontrolleri için `python -m unittest discover -s ip2_dataset/tests` çalıştırılabilir.
