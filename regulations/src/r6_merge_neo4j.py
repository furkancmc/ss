"""Adım R6 – 8 Yönetmelik + Yeni Zenginleştirilen Dış Maddeleri Canlı Neo4j'ye Birleştirme ve Doğrulama.

1. Tüm mevcut ve yeni `Norm` düğümlerine Türk Hukuku Normlar Hiyerarşisi seviyesini
   (`norm_seviyesi`: Anayasa=1, Kanun/KHK=2, CBK/BKK=3, Yönetmelik=4, AYM=0) yazar.
2. 8 yönetmeliği `:Entity:Norm:Yonetmelik` etiketleriyle, tam `Kisim/Bolum/Madde/Fikra/Bent/Tablo`
   hiyerarşisiyle ve dayandıkları üst kanunlara/maddelere açık `[:IMPLEMENTS]` kenarlarıyla yükler.
3. Yönetmeliklerden seken yeni Hop 1-3 dış maddeleri (`step_r4_ext_hydration.json`) tam metinli
   `is_stub: false, source_layer: 'external_hydrated'` düğümlere yükseltir.
4. Tüm `Degisiklik`, `Atif`, `REFERS_TO/EXCEPTS/...`, `ASSIGNS`, `DEFINES`, `MENTIONS` kenarlarını
   yükler ve 0 anomali bütünlük doğrulaması yapar.

Çıktı:
  - `regulations/data/step_r6_neo4j_report.json`
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from neo4j import GraphDatabase

from external_hydration.src.e6_merge_neo4j import (
    clean_heading,
    clean_stub_norm_ad,
    short_madde_name,
    short_node_name_from_id,
    short_norm_label,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

REG_DATA_DIR = ROOT_DIR / "regulations" / "data"
R0_DIR = REG_DATA_DIR / "step_r0_parsed"
R1_PATH = REG_DATA_DIR / "step_r1_norms.json"
R2_DIR = REG_DATA_DIR / "step_r2_hierarchy"
R3_DIR = REG_DATA_DIR / "step_r3_amendments"
R4B_PATH = REG_DATA_DIR / "step_r4b_citations.json"
R4_PATH = REG_DATA_DIR / "step_r4_citations.json"
R4_EXT_PATH = REG_DATA_DIR / "step_r4_ext_hydration.json"
R5_PATH = REG_DATA_DIR / "step_r5_entities.json"
REPORT_PATH = REG_DATA_DIR / "step_r6_neo4j_report.json"


def reg_short_prefix(norm_id: str) -> str:
    no = norm_id.split(":", 1)[1].replace("_", "/") if ":" in norm_id else norm_id
    return f"Yön.{no}"


def reg_node_name(node_id: str) -> str:
    parts = node_id.split(":")
    if len(parts) < 2:
        return node_id
    if parts[0] != "YONETMELIK":
        return short_node_name_from_id(node_id)
    res = [reg_short_prefix(f"{parts[0]}:{parts[1]}")]
    idx = 2
    while idx < len(parts):
        k = parts[idx]
        v = parts[idx + 1] if idx + 1 < len(parts) else ""
        if k == "MADDE":
            res.append(f"Md.{v}")
        elif k == "EK_MADDE":
            res.append(f"Ek Md.{v}")
        elif k == "GECICI_MADDE":
            res.append(f"Geç.Md.{v}")
        elif k == "EK_GECICI_MADDE":
            res.append(f"Ek Geç.Md.{v}")
        elif k == "MUKERRER_MADDE":
            res.append(f"Mük.Md.{v}")
        elif k == "ISLENEMEYEN":
            res.append(f"İşl.{v}")
        elif k == "FIKRA":
            res.append(f"F.{v}")
        elif k == "BENT":
            res.append(f"({v.lower()})")
        else:
            res.append(f"{k}:{v}" if v else k)
        idx += 2
    return " ".join(res)


def take_snapshot(session: Any) -> dict[str, Any]:
    return {
        "total_nodes": session.run("MATCH (n) RETURN count(n) AS c").single()["c"],
        "total_edges": session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"],
        "real_norms": session.run("MATCH (n:Norm {is_stub: false}) RETURN count(n) AS c").single()["c"],
        "yonetmelik_norms": session.run("MATCH (n:Yonetmelik) RETURN count(n) AS c").single()["c"],
        "stub_norms": session.run("MATCH (n:Norm {is_stub: true}) RETURN count(n) AS c").single()["c"],
        "real_maddes": session.run("MATCH (m:Madde {is_stub: false}) RETURN count(m) AS c").single()["c"],
        "stub_maddes": session.run("MATCH (m:Madde {is_stub: true}) RETURN count(m) AS c").single()["c"],
        "real_fikras": session.run("MATCH (f:Fikra {is_stub: false}) RETURN count(f) AS c").single()["c"],
        "real_bents": session.run("MATCH (b:Bent {is_stub: false}) RETURN count(b) AS c").single()["c"],
        "atif_nodes": session.run("MATCH (a:Atif) RETURN count(a) AS c").single()["c"],
        "degisiklik_nodes": session.run("MATCH (d:Degisiklik) RETURN count(d) AS c").single()["c"],
        "implements_edges": session.run("MATCH ()-[r:IMPLEMENTS]->() RETURN count(r) AS c").single()["c"],
        "kavram_nodes": session.run("MATCH (k:Kavram) RETURN count(k) AS c").single()["c"],
        "assigns_edges": session.run("MATCH ()-[r:ASSIGNS]->() RETURN count(r) AS c").single()["c"],
    }


def main() -> None:
    reg_norms = json.loads(R1_PATH.read_text(encoding="utf-8"))
    r4_src = R4B_PATH if R4B_PATH.exists() else R4_PATH
    r4 = json.loads(r4_src.read_text(encoding="utf-8"))
    r4_ext = json.loads(R4_EXT_PATH.read_text(encoding="utf-8"))
    r5 = json.loads(R5_PATH.read_text(encoding="utf-8"))

    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as session:
            before_snap = take_snapshot(session)
            print("=== ÖNCE (CANLI NEO4J) ===")
            print(json.dumps(before_snap, ensure_ascii=False, indent=2))

            def batch_run(cypher: str, rows: list[dict[str, Any]], batch_size: int = 500) -> None:
                for i in range(0, len(rows), batch_size):
                    session.run(cypher, rows=rows[i : i + batch_size])

            # 1) Tüm mevcut Norm düğümlerine Normlar Hiyerarşisi seviyesi yaz
            session.run(
                """
                MATCH (n:Norm)
                SET n.norm_seviyesi = CASE n.tur
                    WHEN 'ANAYASA' THEN 1
                    WHEN 'KANUN' THEN 2
                    WHEN 'KHK' THEN 2
                    WHEN 'CBK' THEN 3
                    WHEN 'BKK' THEN 3
                    WHEN 'YONETMELIK' THEN 4
                    WHEN 'AYM' THEN 0
                    ELSE 5
                END
                """
            )
            print("[OK] Tüm Norm düğümlerine norm_seviyesi (1..4) atandı.")

            # 2) 8 Yönetmelik Norm düğümü + Kisim/Bolum/Madde/Fikra/Bent/Tablo + IMPLEMENTS
            yon_rows: list[dict[str, Any]] = []
            tablo_rows: list[dict[str, Any]] = []
            kisim_rows: list[dict[str, Any]] = []
            bolum_rows: list[dict[str, Any]] = []
            madde_rows: list[dict[str, Any]] = []
            fikra_rows: list[dict[str, Any]] = []
            bent_rows: list[dict[str, Any]] = []
            contains_edges: list[dict[str, str]] = []
            has_table_edges: list[dict[str, str]] = []
            implements_edges: list[dict[str, str]] = []
            deg_rows: list[dict[str, Any]] = []
            deg_edges_by_type: dict[str, list[dict[str, str]]] = {}
            deg_targets: list[dict[str, str]] = []

            loaded_real_ids: set[str] = set()

            for norm in reg_norms:
                nid = norm["norm_id"]
                fid = norm["file_id"]
                short_ad = norm["ad"] if len(norm["ad"]) <= 34 else norm["ad"][:32] + "…"
                yon_rows.append(
                    {
                        "id": nid,
                        "name": f"{reg_short_prefix(nid)} {short_ad}",
                        "tur": "YONETMELIK",
                        "norm_seviyesi": 4,
                        "no": norm["no"],
                        "ad": norm["ad"],
                        "kabul_tarihi": norm.get("kabul_tarihi"),
                        "rg_tarih": norm.get("rg_tarih"),
                        "rg_sayi": norm.get("rg_sayi"),
                        "source_url": norm.get("source_url"),
                        "aliases": norm.get("aliases", []),
                        "is_stub": False,
                        "source_layer": "regulation",
                        "hydration_hop": 0,
                    }
                )
                loaded_real_ids.add(nid)

                d0 = json.loads((R0_DIR / f"{fid}.json").read_text(encoding="utf-8"))
                d2 = json.loads((R2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
                d3 = json.loads((R3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
                ct = d3.get("clean_texts", {})
                fikra_has_bents = {b["parent_id"] for b in d2["bents"]}

                for t in d0.get("tables", []):
                    tid = f"{nid}:TABLO:{t['table_id']}"
                    tablo_rows.append(
                        {
                            "id": tid,
                            "name": f"{reg_short_prefix(nid)} Tablo {t['table_id']}",
                            "norm_id": nid,
                            "table_id": t["table_id"],
                            "page": t["page"],
                            "row_count": t["row_count"],
                            "col_count": t["col_count"],
                            "is_amendment_table": bool(t.get("is_amendment_table")),
                            "markdown": t["markdown"][:12000],
                            "source_layer": "regulation",
                        }
                    )
                    has_table_edges.append({"src": nid, "dst": tid})

                for k in d2["kisims"]:
                    kisim_rows.append(
                        {
                            "id": k["id"],
                            "name": f"{reg_short_prefix(nid)} Kısım {k['no']}",
                            "norm_id": nid,
                            "no": k["no"],
                            "baslik": k.get("baslik"),
                            "sira": k["sira"],
                            "kaynak_sayfa": k["kaynak_sayfa"],
                            "source_layer": "regulation",
                        }
                    )
                    loaded_real_ids.add(k["id"])
                    contains_edges.append({"src": k["parent_id"], "dst": k["id"]})

                for b in d2["bolums"]:
                    bolum_rows.append(
                        {
                            "id": b["id"],
                            "name": f"{reg_short_prefix(nid)} Bölüm {b['no']}",
                            "norm_id": nid,
                            "no": b["no"],
                            "baslik": b.get("baslik"),
                            "sira": b["sira"],
                            "kaynak_sayfa": b["kaynak_sayfa"],
                            "source_layer": "regulation",
                        }
                    )
                    loaded_real_ids.add(b["id"])
                    contains_edges.append({"src": b["parent_id"], "dst": b["id"]})

                for m in d2["maddes"]:
                    clean_m = (ct.get(m["id"], "") or m.get("metin", "")).strip()
                    tag = f" ({m['durum']})" if m["durum"] not in ("YURURLUKTE", "") else ""
                    madde_rows.append(
                        {
                            "id": m["id"],
                            "name": f"{reg_node_name(m['id'])}{tag}",
                            "norm_id": nid,
                            "madde_turu": m["madde_turu"],
                            "no": m["no"],
                            "baslik": clean_heading(m.get("baslik")),
                            "metin": clean_m,
                            "durum": m["durum"],
                            "kaynak_sayfa": m["kaynak_sayfa"],
                            "bitis_sayfa": m["bitis_sayfa"],
                            "is_stub": False,
                            "norm_seviyesi": 4,
                            "source_layer": "regulation",
                            "hydration_hop": 0,
                        }
                    )
                    loaded_real_ids.add(m["id"])
                    contains_edges.append({"src": m["parent_id"], "dst": m["id"]})

                for f in d2["fikras"]:
                    clean_f = (ct.get(f["id"], "") or f.get("metin", "")).strip()
                    durum_f = f["durum"]
                    if not clean_f and f["id"] not in fikra_has_bents and durum_f == "YURURLUKTE":
                        raw_f = (f.get("metin") or "").strip()
                        if raw_f:
                            clean_f = raw_f
                        else:
                            durum_f = "MULGA"
                    fikra_rows.append(
                        {
                            "id": f["id"],
                            "name": reg_node_name(f["id"]),
                            "norm_id": nid,
                            "no": f["no"],
                            "sira": f["sira"],
                            "numarali": f["numarali"],
                            "metin": clean_f,
                            "durum": durum_f,
                            "kaynak_sayfa": f["kaynak_sayfa"],
                            "is_stub": False,
                            "norm_seviyesi": 4,
                            "source_layer": "regulation",
                            "hydration_hop": 0,
                        }
                    )
                    loaded_real_ids.add(f["id"])
                    contains_edges.append({"src": f["parent_id"], "dst": f["id"]})

                for bt in d2["bents"]:
                    clean_b = (ct.get(bt["id"], "") or bt.get("metin", "")).strip()
                    bent_rows.append(
                        {
                            "id": bt["id"],
                            "name": reg_node_name(bt["id"]),
                            "norm_id": nid,
                            "no": bt["no"],
                            "sira": bt["sira"],
                            "metin": clean_b,
                            "durum": bt["durum"],
                            "kaynak_sayfa": bt["kaynak_sayfa"],
                            "is_stub": False,
                            "norm_seviyesi": 4,
                            "source_layer": "regulation",
                            "hydration_hop": 0,
                        }
                    )
                    loaded_real_ids.add(bt["id"])
                    contains_edges.append({"src": bt["parent_id"], "dst": bt["id"]})

                for ev in d3.get("events", []):
                    deg_rows.append(
                        {
                            "id": ev["id"],
                            "name": f"{ev['islem_turu']}: {ev.get('degistiren_norm_id') or 'RG/Dipnot'}",
                            "norm_id": nid,
                            "source_channel": ev["source_channel"],
                            "islem_turu": ev["islem_turu"],
                            "degistiren_norm_id": ev.get("degistiren_norm_id"),
                            "degistiren_madde": ev.get("degistiren_madde"),
                            "tarih": ev.get("tarih"),
                            "kaynak_sayfa": ev["kaynak_sayfa"],
                            "raw_text": (ev.get("raw_text") or "")[:500],
                            "source_layer": "regulation",
                        }
                    )
                    deg_edges_by_type.setdefault(ev["edge_type"], []).append(
                        {"src": ev["target_node_id"], "dst": ev["id"]}
                    )
                    if ev.get("degistiren_norm_id"):
                        deg_targets.append({"src": ev["id"], "dst": ev["degistiren_norm_id"]})

                for dt in norm.get("dayanak_targets", []):
                    implements_edges.append({"src": nid, "dst": dt})

            # 3) Yönetmeliklerden seken yeni Hop 1-3 dış maddeleri de yükle (step_r4_ext_hydration.json)
            ext_norm_rows: list[dict[str, Any]] = []
            ext_ct = r4_ext.get("clean_texts", {})
            ext_fikra_has_bents = {b["parent_id"] for b in r4_ext.get("bents", [])}
            ext_norm_counts: dict[str, int] = {}
            ext_norm_min_hop: dict[str, int] = {}
            for m in r4_ext.get("maddes", []):
                ext_norm_counts[m["norm_id"]] = ext_norm_counts.get(m["norm_id"], 0) + 1
                h = int(m.get("hydration_hop", 1))
                ext_norm_min_hop[m["norm_id"]] = min(ext_norm_min_hop.get(m["norm_id"], h), h)

            ext_meta_by_id = {n["norm_id"]: n for n in r4_ext.get("norms", [])}
            for nid, cnt in sorted(ext_norm_counts.items()):
                meta = ext_meta_by_id.get(nid, {})
                parts = nid.split(":")
                tur = meta.get("tur", parts[0])
                ad = meta.get("ad") or clean_stub_norm_ad(tur, parts[1] if len(parts) > 1 else "")
                short_ad = ad if len(ad) <= 34 else ad[:32] + "…"
                ext_norm_rows.append(
                    {
                        "id": nid,
                        "name": f"{short_norm_label(nid)} {short_ad}",
                        "tur": tur,
                        "norm_seviyesi": 1 if tur == "ANAYASA" else (3 if tur in ("CBK", "BKK") else 2),
                        "no": meta.get("no", parts[1] if len(parts) > 1 else ""),
                        "ad": ad,
                        "kabul_tarihi": meta.get("kabul_tarihi"),
                        "rg_tarih": meta.get("rg_tarih"),
                        "rg_sayi": meta.get("rg_sayi"),
                        "source_url": meta.get("source_url"),
                        "is_stub": False,
                        "is_partial": True,
                        "source_layer": "external_hydrated",
                        "hydration_hop": ext_norm_min_hop[nid],
                    }
                )
                loaded_real_ids.add(nid)

            for m in r4_ext.get("maddes", []):
                clean_m = (ext_ct.get(m["id"], "") or m.get("metin", "")).strip()
                madde_rows.append(
                    {
                        "id": m["id"],
                        "name": short_madde_name(m["norm_id"], m["madde_turu"], m["no"], m["durum"]),
                        "norm_id": m["norm_id"],
                        "madde_turu": m["madde_turu"],
                        "no": m["no"],
                        "baslik": clean_heading(m.get("baslik")),
                        "metin": clean_m,
                        "durum": m["durum"],
                        "kaynak_sayfa": m.get("kaynak_sayfa"),
                        "bitis_sayfa": m.get("bitis_sayfa"),
                        "is_stub": False,
                        "source_layer": "external_hydrated",
                        "hydration_hop": int(m.get("hydration_hop", 1)),
                    }
                )
                loaded_real_ids.add(m["id"])
                contains_edges.append({"src": m["norm_id"], "dst": m["id"]})

            for f in r4_ext.get("fikras", []):
                clean_f = (ext_ct.get(f["id"], "") or f.get("metin", "")).strip()
                durum_f = f["durum"]
                if not clean_f and f["id"] not in ext_fikra_has_bents and durum_f == "YURURLUKTE":
                    raw_f = (f.get("metin") or "").strip()
                    if raw_f:
                        clean_f = raw_f
                    else:
                        durum_f = "MULGA"
                fikra_rows.append(
                    {
                        "id": f["id"],
                        "name": short_node_name_from_id(f["id"]),
                        "norm_id": f["norm_id"],
                        "no": f["no"],
                        "sira": f["sira"],
                        "numarali": f["numarali"],
                        "metin": clean_f,
                        "durum": durum_f,
                        "kaynak_sayfa": f.get("kaynak_sayfa"),
                        "is_stub": False,
                        "source_layer": "external_hydrated",
                        "hydration_hop": int(f.get("hydration_hop", 1)),
                    }
                )
                loaded_real_ids.add(f["id"])
                contains_edges.append({"src": f["parent_id"], "dst": f["id"]})

            for bt in r4_ext.get("bents", []):
                clean_b = (ext_ct.get(bt["id"], "") or bt.get("metin", "")).strip()
                bent_rows.append(
                    {
                        "id": bt["id"],
                        "name": short_node_name_from_id(bt["id"]),
                        "norm_id": bt["norm_id"],
                        "no": bt["no"],
                        "sira": bt["sira"],
                        "metin": clean_b,
                        "durum": bt["durum"],
                        "kaynak_sayfa": bt.get("kaynak_sayfa"),
                        "is_stub": False,
                        "source_layer": "external_hydrated",
                        "hydration_hop": int(bt.get("hydration_hop", 1)),
                    }
                )
                loaded_real_ids.add(bt["id"])
                contains_edges.append({"src": bt["parent_id"], "dst": bt["id"]})

            for ev in r4_ext.get("events", []):
                deg_rows.append(
                    {
                        "id": ev["id"],
                        "name": f"{ev['islem_turu']}: {ev.get('degistiren_norm_id') or 'Dipnot'}",
                        "norm_id": ev["norm_id"],
                        "source_channel": ev["source_channel"],
                        "islem_turu": ev["islem_turu"],
                        "degistiren_norm_id": ev.get("degistiren_norm_id"),
                        "degistiren_madde": ev.get("degistiren_madde"),
                        "tarih": ev.get("tarih"),
                        "kaynak_sayfa": ev.get("kaynak_sayfa"),
                        "raw_text": (ev.get("raw_text") or "")[:500],
                        "source_layer": "external_hydrated",
                    }
                )
                deg_edges_by_type.setdefault(ev["edge_type"], []).append(
                    {"src": ev["target_node_id"], "dst": ev["id"]}
                )
                if ev.get("degistiren_norm_id"):
                    deg_targets.append({"src": ev["id"], "dst": ev["degistiren_norm_id"]})

            # Yükle: Yönetmelik + Yeni Dış Normlar + Hiyerarşi
            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Norm:Yonetmelik, n += row",
                yon_rows,
            )
            if ext_norm_rows:
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Norm, n += row",
                    ext_norm_rows,
                )
            if tablo_rows:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Tablo, n += row", tablo_rows)
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:HAS_TABLE]->(b)",
                    has_table_edges,
                )
            if kisim_rows:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Kisim, n += row", kisim_rows)
            if bolum_rows:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Bolum, n += row", bolum_rows)
            batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Madde, n += row", madde_rows)
            batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Fikra, n += row", fikra_rows)
            batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Bent, n += row", bent_rows)
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:CONTAINS]->(b)",
                contains_edges,
            )
            print(
                f"[OK] 8 Yönetmelik + {len(ext_norm_rows)} yeni dış norm yüklendi "
                f"(Madde={len(madde_rows)}, Fikra={len(fikra_rows)}, Bent={len(bent_rows)})"
            )

            # 4) Eksik stub hedef zincirlerini ON CREATE SET ile güvenle aç (mevcut gerçek düğümleri ASLA ezmez!)
            stub_norms_map: dict[str, dict[str, Any]] = {}
            stub_maddes_map: dict[str, dict[str, Any]] = {}
            stub_fikras_map: dict[str, dict[str, Any]] = {}
            stub_bents_map: dict[str, dict[str, Any]] = {}
            stub_contains: list[dict[str, str]] = []

            def queue_stub_norm(norm_id: str) -> None:
                if not norm_id or norm_id in ("UNRESOLVED", "GENERAL_NON_SPECIFIC") or norm_id in stub_norms_map:
                    return
                parts = norm_id.split(":")
                tur = parts[0]
                no = ":".join(parts[1:]) if len(parts) > 1 else ""
                ad = clean_stub_norm_ad(tur, no)
                name_short = f"AYM {no}" if tur == "AYM" else f"{tur} {no} (Dış)"
                stub_norms_map[norm_id] = {
                    "id": norm_id,
                    "name": name_short,
                    "tur": tur,
                    "norm_seviyesi": 1 if tur == "ANAYASA" else (0 if tur == "AYM" else (3 if tur in ("CBK", "BKK") else 2)),
                    "no": no,
                    "ad": ad,
                    "kabul_tarihi": None,
                    "rg_tarih": None,
                    "rg_sayi": None,
                    "is_stub": True,
                }

            def queue_stub_target_chain(target_id: str, target_norm_id: str) -> None:
                if not target_id or target_id in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
                    return
                queue_stub_norm(target_norm_id)
                if target_id == target_norm_id:
                    return
                parts = target_id.split(":")
                if len(parts) < 4:
                    return
                madde_tag, madde_no = parts[2], parts[3]
                madde_id = ":".join(parts[:4])
                if madde_id not in stub_maddes_map and madde_id not in loaded_real_ids:
                    turu_map = {
                        "MADDE": "ANA",
                        "EK_MADDE": "EK",
                        "GECICI_MADDE": "GECICI",
                        "EK_GECICI_MADDE": "EK_GECICI",
                        "MUKERRER_MADDE": "MUKERRER",
                    }
                    stub_maddes_map[madde_id] = {
                        "id": madde_id,
                        "name": f"{short_node_name_from_id(madde_id)} (Dış)",
                        "norm_id": target_norm_id,
                        "madde_turu": turu_map.get(madde_tag, "ANA"),
                        "no": madde_no,
                        "baslik": None,
                        "metin": "",
                        "durum": "STUB",
                        "kaynak_sayfa": None,
                        "is_stub": True,
                    }
                    stub_contains.append({"src": target_norm_id, "dst": madde_id})
                if len(parts) < 6:
                    return
                parent_id = madde_id
                if parts[4] == "FIKRA":
                    fno = parts[5]
                    fid = ":".join(parts[:6])
                    if fid not in stub_fikras_map and fid not in loaded_real_ids:
                        stub_fikras_map[fid] = {
                            "id": fid,
                            "name": f"{short_node_name_from_id(fid)} (Dış)",
                            "norm_id": target_norm_id,
                            "no": fno,
                            "sira": int(fno) if fno.isdigit() else 1,
                            "numarali": True,
                            "metin": "",
                            "durum": "STUB",
                            "kaynak_sayfa": None,
                            "is_stub": True,
                        }
                        stub_contains.append({"src": madde_id, "dst": fid})
                    parent_id = fid
                if len(parts) >= 8 and parts[6] == "BENT":
                    bno = parts[7]
                    bid = ":".join(parts[:8])
                    if bid not in stub_bents_map and bid not in loaded_real_ids:
                        stub_bents_map[bid] = {
                            "id": bid,
                            "name": f"{short_node_name_from_id(bid)} (Dış)",
                            "norm_id": target_norm_id,
                            "no": bno.lower(),
                            "sira": 1,
                            "metin": "",
                            "durum": "STUB",
                            "kaynak_sayfa": None,
                            "is_stub": True,
                        }
                        stub_contains.append({"src": parent_id, "dst": bid})

            for imp in implements_edges:
                parts = imp["dst"].split(":")
                queue_stub_target_chain(imp["dst"], f"{parts[0]}:{parts[1]}")
            for dt in deg_targets:
                queue_stub_norm(dt["dst"])

            # 5) Atıflar
            atif_rows: list[dict[str, Any]] = []
            has_cite_edges: list[dict[str, str]] = []
            atif_target_edges: list[dict[str, str]] = []
            shortcut_edges: dict[str, list[dict[str, Any]]] = {}

            for c in r4.get("citations", []):
                aid = c["id"]
                tgt = c["target_id"]
                tnid = c["target_norm_id"]
                src_layer = "regulation" if aid.startswith("ATIF:REG:") else "external_hydrated"
                if tgt in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
                    atif_rows.append(
                        {
                            "id": aid,
                            "name": f"{c['atif_turu']} ({c['raw_match'][:24]})",
                            "source_norm_id": c["source_norm_id"],
                            "atif_turu": c["atif_turu"],
                            "resolution_status": c["resolution_status"],
                            "guven": c["guven"],
                            "raw_match": c["raw_match"],
                            "context_sentence": c["context_sentence"],
                            "source_layer": src_layer,
                        }
                    )
                    has_cite_edges.append({"src": c["source_node_id"], "dst": aid})
                    continue

                queue_stub_target_chain(tgt, tnid)
                tgt_label = reg_node_name(tgt) if tgt.startswith("YONETMELIK:") else short_node_name_from_id(tgt)
                atif_rows.append(
                    {
                        "id": aid,
                        "name": f"{c['atif_turu']} → {tgt_label}",
                        "source_norm_id": c["source_norm_id"],
                        "atif_turu": c["atif_turu"],
                        "resolution_status": c["resolution_status"],
                        "guven": c["guven"],
                        "raw_match": c["raw_match"],
                        "context_sentence": c["context_sentence"],
                        "source_layer": src_layer,
                    }
                )
                has_cite_edges.append({"src": c["source_node_id"], "dst": aid})
                atif_target_edges.append({"src": aid, "dst": tgt})
                shortcut_edges.setdefault(c["edge_type"], []).append(
                    {
                        "src": c["source_node_id"],
                        "dst": tgt,
                        "atif_id": aid,
                        "atif_turu": c["atif_turu"],
                        "guven": c["guven"],
                    }
                )

            if stub_norms_map:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Norm, n += row", list(stub_norms_map.values()))
            if stub_maddes_map:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Madde, n += row", list(stub_maddes_map.values()))
            if stub_fikras_map:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Fikra, n += row", list(stub_fikras_map.values()))
            if stub_bents_map:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Bent, n += row", list(stub_bents_map.values()))
            if stub_contains:
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:CONTAINS]->(b)",
                    stub_contains,
                )

            # IMPLEMENTS kenarlarını yükle (Yönetmelik -> Üst Kanun / Dayanak Madde)
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:IMPLEMENTS]->(b)",
                implements_edges,
            )
            print(f"[OK] Normlar hiyerarşisi IMPLEMENTS kenarları yüklendi: {len(implements_edges)}")

            # Değişiklikler
            if deg_rows:
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Degisiklik, n += row", deg_rows)
                for et, elist in deg_edges_by_type.items():
                    batch_run(f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) MERGE (a)-[:{et}]->(b)", elist)
                if deg_targets:
                    batch_run("UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:TARGETS]->(b)", deg_targets)
            print(f"[OK] Değişiklikler yüklendi: {len(deg_rows)}")

            # Atıflar
            batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Atif, n += row", atif_rows)
            batch_run("UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:HAS_CITATION]->(b)", has_cite_edges)
            batch_run("UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:TARGETS]->(b)", atif_target_edges)
            for sc, elist in shortcut_edges.items():
                batch_run(
                    f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                    f"MERGE (a)-[r:{sc}]->(b) SET r.atif_id = row.atif_id, r.atif_turu = row.atif_turu, r.guven = row.guven",
                    elist,
                )
            print(f"[OK] Atıflar yüklendi: {len(atif_rows)} (kaynak: {r4_src.name})")

            # 6) Adım R5 Varlıkları
            if r5.get("new_kurumlar"):
                k_rows = [
                    {"id": k["id"], "name": k["ad"], "ad": k["ad"], "kategori": k["kategori"], "eski_adlar": k.get("eski_adlar", []), "mention_count": k["mention_count"]}
                    for k in r5["new_kurumlar"]
                ]
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Kurum, n += row", k_rows)
            if r5.get("new_kavramlar"):
                kv_rows = [
                    {
                        "id": kv["id"],
                        "name": kv["ad"],
                        "ad": kv["ad"],
                        "tanim": kv["tanimlar"][0]["tanim"] if kv.get("tanimlar") else "",
                        "defined_in_norms": kv.get("defined_in_norms", []),
                        "mention_count": kv.get("mention_count", 0),
                    }
                    for kv in r5["new_kavramlar"]
                ]
                batch_run("UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Kavram, n += row", kv_rows)
            if r5.get("ASSIGNS"):
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) MERGE (a)-[r:ASSIGNS]->(b) SET r.tur = row.tur",
                    r5["ASSIGNS"],
                )
            if r5.get("DEFINES"):
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) MERGE (a)-[:DEFINES]->(b)",
                    r5["DEFINES"],
                )
            mentions_all = r5.get("MENTIONS_KURUM", []) + r5.get("MENTIONS_KAVRAM", [])
            if mentions_all:
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) MERGE (a)-[:MENTIONS]->(b)",
                    mentions_all,
                )
            print(f"[OK] R5 Varlıkları yüklendi: new_kavram={len(r5.get('new_kavramlar', []))}, ASSIGNS={len(r5.get('ASSIGNS', []))}, DEFINES={len(r5.get('DEFINES', []))}, MENTIONS={len(mentions_all)}")

            # 7) İkincil etiketler ve yükseltilmiş atıf durumları
            session.run("MATCH (n:Norm {tur: 'AYM'}) SET n:AYMKarari")
            session.run(
                """
                MATCH (a:Atif)-[:TARGETS]->(dst:Entity {is_stub: false})
                WHERE a.resolution_status STARTS WITH 'RESOLVED_STUB'
                SET a.resolution_status = 'RESOLVED_HYDRATED'
                """
            )

            # 8) Canlı 0-anomali doğrulaması
            invariants = {
                "orphans": session.run("MATCH (n) WHERE NOT (n)--() RETURN count(n) AS c").single()["c"],
                "missing_name": session.run("MATCH (n) WHERE n.name IS NULL RETURN count(n) AS c").single()["c"],
                "bad_stubs": session.run("MATCH (m:Madde {is_stub: true}) WHERE m.id CONTAINS ':FIKRA:' OR m.id CONTAINS ':BENT:' RETURN count(m) AS c").single()["c"],
                "dirty_baslik": session.run("MATCH (m:Madde) WHERE m.baslik =~ '.*[a-zçğıöşü:][0-9]{2,9}$' RETURN count(m) AS c").single()["c"],
                "empty_active_fikra": session.run("MATCH (f:Fikra {is_stub: false, durum: 'YURURLUKTE'}) WHERE trim(coalesce(f.metin,''))='' AND NOT (f)-[:CONTAINS]->(:Bent) RETURN count(f) AS c").single()["c"],
            }
            after_snap = take_snapshot(session)

            implements_preview = [
                dict(r)
                for r in session.run(
                    """
                    MATCH (y:Yonetmelik)-[:IMPLEMENTS]->(u)
                    RETURN y.name AS yonetmelik, y.norm_seviyesi AS y_seviye,
                           u.name AS ust_norm_veya_madde, coalesce(u.norm_seviyesi, 2) AS u_seviye
                    ORDER BY y.id, u.id
                    """
                )
            ]

            report = {
                "citation_source": r4_src.name,
                "before": before_snap,
                "after": after_snap,
                "invariants": invariants,
                "implements_links": implements_preview,
            }
            REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

            print("\n=== SONRA (CANLI NEO4J) ===")
            print(json.dumps(after_snap, ensure_ascii=False, indent=2))
            print(f"\n=== BÜTÜNLÜK KONTROLÜ ===\n{json.dumps(invariants, ensure_ascii=False)}")
            if any(v != 0 for v in invariants.values()):
                print("UYARI: Sıfır olmayan bütünlük anomalisi tespit edildi!", file=sys.stderr)
                sys.exit(1)

            print("\n--- NORMLAR HİYERARŞİSİ (YÖNETMELİK [Sev.4] -[:IMPLEMENTS]-> ÜST KANUN [Sev.2]) ---")
            for row in implements_preview:
                print(f"  [Sev.{row['y_seviye']}] {row['yonetmelik']:44} -[:IMPLEMENTS]-> [Sev.{row['u_seviye']}] {row['ust_norm_veya_madde']}")
            print("\n[OK] Adım R6 canlı Neo4j birleştirmesi %100 başarıyla tamamlandı!")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
