// ============================================================================
// Mevzuat Bilgi Grafı – Neo4j 5.x Şema, Kısıtlar ve İndeksler
// ============================================================================

// 1. Benzersizlik Kısıtları (Uniqueness Constraints -> otomatik indeks oluşturur)
CREATE CONSTRAINT entity_id_unique IF NOT EXISTS
FOR (e:Entity) REQUIRE e.id IS UNIQUE;

CREATE CONSTRAINT norm_id_unique IF NOT EXISTS
FOR (n:Norm) REQUIRE n.id IS UNIQUE;

CREATE CONSTRAINT kisim_id_unique IF NOT EXISTS
FOR (k:Kisim) REQUIRE k.id IS UNIQUE;

CREATE CONSTRAINT bolum_id_unique IF NOT EXISTS
FOR (b:Bolum) REQUIRE b.id IS UNIQUE;

CREATE CONSTRAINT madde_id_unique IF NOT EXISTS
FOR (m:Madde) REQUIRE m.id IS UNIQUE;

CREATE CONSTRAINT fikra_id_unique IF NOT EXISTS
FOR (f:Fikra) REQUIRE f.id IS UNIQUE;

CREATE CONSTRAINT bent_id_unique IF NOT EXISTS
FOR (b:Bent) REQUIRE b.id IS UNIQUE;

CREATE CONSTRAINT degisiklik_id_unique IF NOT EXISTS
FOR (d:Degisiklik) REQUIRE d.id IS UNIQUE;

CREATE CONSTRAINT atif_id_unique IF NOT EXISTS
FOR (a:Atif) REQUIRE a.id IS UNIQUE;

CREATE CONSTRAINT kurum_id_unique IF NOT EXISTS
FOR (k:Kurum) REQUIRE k.id IS UNIQUE;

CREATE CONSTRAINT kavram_id_unique IF NOT EXISTS
FOR (k:Kavram) REQUIRE k.id IS UNIQUE;

CREATE CONSTRAINT tablo_id_unique IF NOT EXISTS
FOR (t:Tablo) REQUIRE t.id IS UNIQUE;

CREATE CONSTRAINT topluluk_id_unique IF NOT EXISTS
FOR (c:Topluluk) REQUIRE c.id IS UNIQUE;

// 2. Sorgu Performansı İndeksleri
CREATE INDEX norm_tur_idx IF NOT EXISTS FOR (n:Norm) ON (n.tur);
CREATE INDEX norm_stub_idx IF NOT EXISTS FOR (n:Norm) ON (n.is_stub);
CREATE INDEX madde_norm_idx IF NOT EXISTS FOR (m:Madde) ON (m.norm_id);
CREATE INDEX madde_durum_idx IF NOT EXISTS FOR (m:Madde) ON (m.durum);
CREATE INDEX madde_turu_idx IF NOT EXISTS FOR (m:Madde) ON (m.madde_turu);
CREATE INDEX fikra_norm_idx IF NOT EXISTS FOR (f:Fikra) ON (f.norm_id);
CREATE INDEX bent_norm_idx IF NOT EXISTS FOR (b:Bent) ON (b.norm_id);
CREATE INDEX atif_turu_idx IF NOT EXISTS FOR (a:Atif) ON (a.atif_turu);
CREATE INDEX degisiklik_tarih_idx IF NOT EXISTS FOR (d:Degisiklik) ON (d.tarih);
CREATE INDEX kurum_kategori_idx IF NOT EXISTS FOR (k:Kurum) ON (k.kategori);

// 3. Hibrit Arama için Full-Text (BM25) İndeksi (Adım 7 GraphRAG)
CREATE FULLTEXT INDEX mevzuat_fulltext_idx IF NOT EXISTS
FOR (n:Madde|Fikra|Bent)
ON EACH [n.baslik, n.metin];

// 4. Vektör İndeksi Şablonu (Adım 7'de seçilen embedding boyutuna göre açılır, ör. bge-m3 = 1024)
// CREATE VECTOR INDEX fikra_embedding_idx IF NOT EXISTS
// FOR (f:Fikra) ON (f.embedding)
// OPTIONS { indexConfig: { `vector.dimensions`: 1024, `vector.similarity_function`: 'cosine' } };
