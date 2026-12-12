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
