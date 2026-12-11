"""Adım 6B – Canlı Neo4j Bilgi Grafı Doğrulama ve Örnek Hukuki Cypher Sorguları."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")
INV_PATH = ROOT_DIR / "data" / "step6_graph_inventory.json"


def main() -> None:
    inv = json.loads(INV_PATH.read_text(encoding="utf-8"))
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            live_nodes = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
            live_edges = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            orphans = s.run("MATCH (n) WHERE NOT (n)--() RETURN count(n) AS c").single()["c"]
            real_norms = s.run("MATCH (n:Norm {is_stub: false}) RETURN count(n) AS c").single()["c"]
            stub_norms = s.run("MATCH (n:Norm {is_stub: true}) RETURN count(n) AS c").single()["c"]
            aym_cnt = s.run("MATCH (n:AYMKarari) RETURN count(n) AS c").single()["c"]
            bad_stubs = s.run("MATCH (m:Madde {is_stub: true}) WHERE m.id CONTAINS ':FIKRA:' OR m.id CONTAINS ':BENT:' RETURN count(m) AS c").single()["c"]
            dirty_baslik = s.run("MATCH (m:Madde) WHERE m.baslik =~ '.*[a-zçğıöşü:][0-9]{2,9}$' RETURN count(m) AS c").single()["c"]
            empty_f = s.run("MATCH (f:Fikra {is_stub: false, durum: 'YURURLUKTE'}) WHERE trim(coalesce(f.metin,''))='' AND NOT (f)-[:CONTAINS]->(:Bent) RETURN count(f) AS c").single()["c"]
            missing_name = s.run("MATCH (n) WHERE n.name IS NULL RETURN count(n) AS c").single()["c"]

            print("=== CANLI NEO4J DOĞRULAMA ===")
            print(f"  Düğüm sayısı (Canlı / Beklenen): {live_nodes} / {inv['total_nodes']}")
            print(f"  Kenar sayısı (Canlı / Beklenen): {live_edges} / {inv['total_edges']}")
            print(f"  Gerçek Norm / Dış Stub Norm:     {real_norms} / {stub_norms} (AYMKarari={aym_cnt})")
            print(f"  Yetim / Eksik name / Yanlış stub / Kirli başlık / Boş fıkra: "
                  f"{orphans} / {missing_name} / {bad_stubs} / {dirty_baslik} / {empty_f}")

            assert live_nodes == inv["total_nodes"], f"Düğüm sayısı tutmuyor: {live_nodes} != {inv['total_nodes']}"
            assert live_edges == inv["total_edges"], f"Kenar sayısı tutmuyor: {live_edges} != {inv['total_edges']}"
            assert real_norms == 16, f"Gerçek norm sayısı 16 olmalı, bulunan: {real_norms}"
            assert orphans == 0, f"Yetim düğüm var: {orphans}"
            assert missing_name == 0, f"Eksik name var: {missing_name}"
            assert bad_stubs == 0, f"Yanlış etiketli stub var: {bad_stubs}"
            assert dirty_baslik == 0, f"Kirli başlık var: {dirty_baslik}"
            assert empty_f == 0, f"Boş yürürlükte fıkra var: {empty_f}"

            print("\n--- SORGU 1: CBK:7'den Diğer Mevzuatlara Giden Atıflar ---")
            q1 = s.run(
                """
                MATCH (src)-[r:REFERS_TO|EXCEPTS|DELEGATES_TO|SANCTIONS_BY|DEFINES_BY]->(dst)
                WHERE src.norm_id = 'CBK:7'
                RETURN src.id AS kaynak, type(r) AS iliski, dst.id AS hedef, coalesce(dst.is_stub, false) AS stub
                ORDER BY src.id
                """
            )
            for row in q1:
                print(f"  {row['kaynak']} -[{row['iliski']}]-> {row['hedef']} (stub={row['stub']})")

            print("\n--- SORGU 2: En Çok Atıf Alan (Merkezi) Top 5 Madde ---")
            q2 = s.run(
                """
                MATCH ()-[r:REFERS_TO|EXCEPTS|TRANSITIONAL_FOR|SANCTIONS_BY]->(m:Madde {is_stub: false})
                RETURN m.id AS madde, m.baslik AS baslik, count(r) AS gelen_atif
                ORDER BY gelen_atif DESC LIMIT 5
                """
            )
            for row in q2:
                print(f"  {row['madde']:30} | gelen_atif={row['gelen_atif']:3} | baslik={row['baslik']}")

            print("\n--- SORGU 3: Savunma Sanayii Başkanlığı & MSB Yetki/Yükümlülükleri (Top 6) ---")
            q3 = s.run(
                """
                MATCH (src)-[r:ASSIGNS]->(k:Kurum)
                WHERE k.id IN ['KURUM:SAVUNMA_SANAYII_BASKANLIGI', 'KURUM:MILLI_SAVUNMA_BAKANLIGI']
                RETURN src.id AS kaynak, r.tur AS tur, k.ad AS kurum
                ORDER BY src.id LIMIT 6
                """
            )
            for row in q3:
                print(f"  {row['kaynak']:35} -[{row['tur']}]-> {row['kurum']}")

            print("\n--- SORGU 4: Full-Text (BM25) Arama Testi ('gizlilik dereceli proje') ---")
            q4 = s.run(
                """
                CALL db.index.fulltext.queryNodes('mevzuat_fulltext_idx', 'gizlilik dereceli proje')
                YIELD node, score
                RETURN node.id AS id, round(score * 100) / 100 AS skor, left(node.metin, 85) AS ozet
                LIMIT 4
                """
            )
            for row in q4:
                print(f"  [{row['skor']}] {row['id']:35} | {row['ozet']}")

            print("\n[OK] Canlı Neo4j doğrulaması ve tüm Cypher testleri başarıyla geçti!")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
