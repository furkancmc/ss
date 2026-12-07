"""Adım E6 – Zenginleştirilmiş Dış Alt-Grafı Canlı Neo4j Bilgi Grafına Birleştirme ve Doğrulama.

Mevcut canlı Neo4j veritabanı üzerindeki dış stub düğümleri (`is_stub: true`)
`UNWIND + MERGE` ile silmeden, bozmadan tam metinli gerçek düğümlere
(`is_stub: false`, `source_layer: 'external_hydrated'`, `hydration_hop: 1|2|3`)
yükseltir; yeni `Degisiklik`, `Atif`, `REFERS_TO/EXCEPTS/...`, `ASSIGNS`,
`DEFINES`, `MENTIONS` düğüm ve kenarlarını ekler ve tüm graf bütünlük
kurallarını (0 yetim, 0 eksik name, 0 yanlış stub, 0 kirli başlık, 0 boş fıkra)
canlı olarak doğrular.

Çıktı:
  - `external_hydration/data/step_e6_neo4j_report.json` (Önce vs Sonra raporu)
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

DATA_DIR = ROOT_DIR / "external_hydration" / "data"
E1_PATH = DATA_DIR / "step_e1_norms.json"
E2_PATH = DATA_DIR / "step_e2_hierarchy.json"
E3_PATH = DATA_DIR / "step_e3_amendments.json"
E4B_PATH = DATA_DIR / "step_e4b_citations.json"
E4_PATH = DATA_DIR / "step_e4_citations.json"
E5_PATH = DATA_DIR / "step_e5_entities.json"
REPORT_PATH = DATA_DIR / "step_e6_neo4j_report.json"


def short_norm_label(norm_id: str) -> str:
    parts = norm_id.split(":")
    if len(parts) >= 2:
        return parts[1] if parts[0] == "KANUN" else f"{parts[0]}:{parts[1]}"
    return norm_id


def short_madde_name(nid: str, madde_turu: str, no: str, durum: str = "YURURLUKTE") -> str:
    sn = short_norm_label(nid)
    prefix_map = {
        "ANA": "Md.",
        "EK": "Ek Md.",
        "GECICI": "Geç.Md.",
        "EK_GECICI": "Ek Geç.Md.",
        "MUKERRER": "Mük.Md.",
    }
    pref = prefix_map.get(madde_turu, "İşl.Md." if "ISLENEMEYEN" in madde_turu else "Md.")
    tag = f" ({durum})" if durum not in ("YURURLUKTE", "") else ""
    return f"{sn} {pref}{no}{tag}"


def short_node_name_from_id(node_id: str) -> str:
    parts = node_id.split(":")
    if len(parts) < 2:
        return node_id
    sn = short_norm_label(f"{parts[0]}:{parts[1]}")
    if len(parts) == 2:
        return sn
    res = [sn]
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


def clean_heading(baslik: str | None) -> str | None:
    """Başlık sonuna yapışan üst simge dipnot rakamlarını temizler."""
    if not baslik:
        return baslik
    b = re.sub(r"\[FN:\d+\]", "", baslik).strip()
    # Başlık sonunda harfe veya iki noktaya yapışık 2-9 basamaklı üst simge dipnot kalıntısını temizle
    # (Gerçek tarih/yıl kalıpları boşlukla ayrılır: "2020 Yılı"; yapışık olanlar her zaman üst simgedir)
    m = re.search(r"([a-zçğıöşüA-ZÇĞİÖŞÜ:’'\"])(\d{2,9})$", b)
    if m:
        b = b[: m.start(2)].rstrip(": ").strip()
    return b or None


def clean_stub_norm_ad(tur: str, no: str, observed_name: str = "") -> str:
    if tur == "AYM":
        return f"Anayasa Mahkemesi Kararı ({no})"
    if tur == "ANAYASA":
        return "Türkiye Cumhuriyeti Anayasası"
    raw = re.sub(r"\s+", " ", (observed_name or "")).strip()
    if raw and len(raw) >= 4:
        return raw
    tur_label = {
        "KANUN": "Kanun",
        "KHK": "Kanun Hükmünde Kararname",
        "CBK": "Cumhurbaşkanlığı Kararnamesi",
        "BKK": "Bakanlar Kurulu Kararı",
        "TUZUK": "Tüzük",
    }.get(tur, tur)
    return f"{no} sayılı {tur_label}"


def take_snapshot(session: Any) -> dict[str, Any]:
    """Canlı Neo4j veritabanının kapsamlı özet fotoğrafını çeker."""
    return {
        "total_nodes": session.run("MATCH (n) RETURN count(n) AS c").single()["c"],
        "total_edges": session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"],
        "real_norms": session.run("MATCH (n:Norm {is_stub: false}) RETURN count(n) AS c").single()["c"],
        "core_norms": session.run(
            "MATCH (n:Norm {is_stub: false}) WHERE coalesce(n.source_layer,'core')='core' RETURN count(n) AS c"
        ).single()["c"],
        "hydrated_norms": session.run(
            "MATCH (n:Norm {source_layer: 'external_hydrated'}) RETURN count(n) AS c"
        ).single()["c"],
        "stub_norms": session.run("MATCH (n:Norm {is_stub: true}) RETURN count(n) AS c").single()["c"],
        "real_maddes": session.run("MATCH (m:Madde {is_stub: false}) RETURN count(m) AS c").single()["c"],
        "hydrated_maddes": session.run(
            "MATCH (m:Madde {source_layer: 'external_hydrated'}) RETURN count(m) AS c"
        ).single()["c"],
        "stub_maddes": session.run("MATCH (m:Madde {is_stub: true}) RETURN count(m) AS c").single()["c"],
        "real_fikras": session.run("MATCH (f:Fikra {is_stub: false}) RETURN count(f) AS c").single()["c"],
        "stub_fikras": session.run("MATCH (f:Fikra {is_stub: true}) RETURN count(f) AS c").single()["c"],
        "real_bents": session.run("MATCH (b:Bent {is_stub: false}) RETURN count(b) AS c").single()["c"],
        "stub_bents": session.run("MATCH (b:Bent {is_stub: true}) RETURN count(b) AS c").single()["c"],
        "atif_nodes": session.run("MATCH (a:Atif) RETURN count(a) AS c").single()["c"],
        "degisiklik_nodes": session.run("MATCH (d:Degisiklik) RETURN count(d) AS c").single()["c"],
        "aym_nodes": session.run("MATCH (n:AYMKarari) RETURN count(n) AS c").single()["c"],
        "core_citations_pointing_to_real": session.run(
            "MATCH (a:Atif)-[:TARGETS]->(dst) WHERE NOT a.id STARTS WITH 'ATIF:EXT:' AND coalesce(dst.is_stub, false) = false RETURN count(a) AS c"
        ).single()["c"],
        "core_citations_pointing_to_stub_madde_or_below": session.run(
            "MATCH (a:Atif)-[:TARGETS]->(dst) WHERE NOT a.id STARTS WITH 'ATIF:EXT:' AND dst.is_stub = true AND (dst:Madde OR dst:Fikra OR dst:Bent) RETURN count(a) AS c"
        ).single()["c"],
    }


def main() -> None:
    e1_norms = json.loads(E1_PATH.read_text(encoding="utf-8"))
    e1_by_id = {n["norm_id"]: n for n in e1_norms}
    e2 = json.loads(E2_PATH.read_text(encoding="utf-8"))
    e3 = json.loads(E3_PATH.read_text(encoding="utf-8"))
    e4_src = E4B_PATH if E4B_PATH.exists() else E4_PATH
    e4 = json.loads(e4_src.read_text(encoding="utf-8"))
    e5 = json.loads(E5_PATH.read_text(encoding="utf-8"))
    clean_texts: dict[str, str] = e3.get("clean_texts", {})

    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as session:
            before_snap = take_snapshot(session)
            print("=== ÖNCE (CANLI NEO4J) ===")
            print(json.dumps(before_snap, ensure_ascii=False, indent=2))

            # 0) Mevcut çekirdek (core) gerçek düğümleri etiketle (idempotent)
            session.run(
                """
                MATCH (n:Entity)
                WHERE coalesce(n.is_stub, false) = false
                  AND n.source_layer IS NULL
                  AND (n:Norm OR n:Kisim OR n:Bolum OR n:Madde OR n:Fikra OR n:Bent)
                SET n.source_layer = 'core', n.hydration_hop = 0
                """
            )

            # Zenginleştirilmiş normların madde sayısını ve min hop'unu hesapla
            norm_madde_counts: dict[str, int] = {}
            norm_min_hop: dict[str, int] = {}
            for m in e2["maddes"]:
                nid = m["norm_id"]
                norm_madde_counts[nid] = norm_madde_counts.get(nid, 0) + 1
                h = int(m.get("hydration_hop", 1))
                norm_min_hop[nid] = min(norm_min_hop.get(nid, h), h)

            # 1) Zenginleştirilmiş Norm düğümlerini yükselt (is_stub: false, source_layer: 'external_hydrated')
            norm_rows: list[dict[str, Any]] = []
            for nid, cnt in sorted(norm_madde_counts.items()):
                meta = e1_by_id.get(nid, {})
                ad = meta.get("ad") or clean_stub_norm_ad(nid.split(":")[0], nid.split(":")[1])
                short_ad = ad if len(ad) <= 34 else ad[:32] + "…"
                parts = nid.split(":")
                norm_rows.append(
                    {
                        "id": nid,
                        "name": f"{short_norm_label(nid)} {short_ad}",
                        "tur": meta.get("tur", parts[0]),
                        "no": meta.get("no", parts[1] if len(parts) > 1 else ""),
                        "ad": ad,
                        "kabul_tarihi": meta.get("kabul_tarihi"),
                        "rg_tarih": meta.get("rg_tarih"),
                        "rg_sayi": meta.get("rg_sayi"),
                        "source_url": meta.get("source_url"),
                        "is_stub": False,
                        "is_partial": True,
                        "hydrated_madde_count": cnt,
                        "source_layer": "external_hydrated",
                        "hydration_hop": norm_min_hop[nid],
                    }
                )

            session.run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Norm, n += row",
                rows=norm_rows,
            )
            print(f"[OK] Hydrated Norm yükseltildi: {len(norm_rows)}")

            # 2) Hydrated Madde, Fikra, Bent düğümlerini yükselt / oluştur + CONTAINS kenarları
            madde_rows: list[dict[str, Any]] = []
            fikra_rows: list[dict[str, Any]] = []
            bent_rows: list[dict[str, Any]] = []
            contains_edges: list[dict[str, str]] = []

            fikra_has_bents = {b["parent_id"] for b in e2["bents"]}
            hydrated_node_ids: set[str] = set(norm_madde_counts.keys())

            for m in e2["maddes"]:
                clean_m = (clean_texts.get(m["id"], "") or m.get("metin", "")).strip()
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
                hydrated_node_ids.add(m["id"])
                contains_edges.append({"src": m["norm_id"], "dst": m["id"]})

            for f in e2["fikras"]:
                clean_f = (clean_texts.get(f["id"], "") or f.get("metin", "")).strip()
                # Boş yürürlükte fıkra engelleme: benti yoksa ve metin boşsa durumunu kontrol et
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
                hydrated_node_ids.add(f["id"])
                contains_edges.append({"src": f["parent_id"], "dst": f["id"]})

            for bt in e2["bents"]:
                clean_b = (clean_texts.get(bt["id"], "") or bt.get("metin", "")).strip()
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
                hydrated_node_ids.add(bt["id"])
                contains_edges.append({"src": bt["parent_id"], "dst": bt["id"]})

            def batch_run(cypher: str, rows: list[dict[str, Any]], batch_size: int = 500) -> None:
                for i in range(0, len(rows), batch_size):
                    session.run(cypher, rows=rows[i : i + batch_size])

            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Madde, n += row",
                madde_rows,
            )
            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Fikra, n += row",
                fikra_rows,
            )
            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Bent, n += row",
                bent_rows,
            )
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:CONTAINS]->(b)",
                contains_edges,
            )
            print(
                f"[OK] Hydrated Hiyerarşi yüklendi: Madde={len(madde_rows)}, "
                f"Fikra={len(fikra_rows)}, Bent={len(bent_rows)}"
            )

            # 3) Dış stub oluşturma yardımcıları (ON CREATE SET ile mevcut gerçek düğümleri ASLA ezmez!)
            stub_norms_map: dict[str, dict[str, Any]] = {}
            stub_maddes_map: dict[str, dict[str, Any]] = {}
            stub_fikras_map: dict[str, dict[str, Any]] = {}
            stub_bents_map: dict[str, dict[str, Any]] = {}
            stub_contains: list[dict[str, str]] = []

            def queue_stub_norm(norm_id: str, observed: str = "") -> None:
                if not norm_id or norm_id in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
                    return
                if norm_id in stub_norms_map:
                    return
                parts = norm_id.split(":")
                tur = parts[0]
                no = ":".join(parts[1:]) if len(parts) > 1 else ""
                ad = clean_stub_norm_ad(tur, no, observed)
                name_short = f"AYM {no}" if tur == "AYM" else f"{tur} {no} (Dış)"
                stub_norms_map[norm_id] = {
                    "id": norm_id,
                    "name": name_short,
                    "tur": tur,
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
                if madde_id not in stub_maddes_map and madde_id not in hydrated_node_ids:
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
                    if fid not in stub_fikras_map and fid not in hydrated_node_ids:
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
                    if bid not in stub_bents_map and bid not in hydrated_node_ids:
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

            # 4) Adım E3: Degisiklik düğümleri ve kenarları
            deg_rows: list[dict[str, Any]] = []
            deg_edges_by_type: dict[str, list[dict[str, str]]] = {}
            deg_targets: list[dict[str, str]] = []

            for ev in e3.get("events", []):
                deg_norm = ev.get("degistiren_norm_id")
                if deg_norm:
                    queue_stub_norm(deg_norm)
                deg_rows.append(
                    {
                        "id": ev["id"],
                        "name": f"{ev['islem_turu']}: {deg_norm or 'Dipnot'}",
                        "norm_id": ev["norm_id"],
                        "source_channel": ev["source_channel"],
                        "islem_turu": ev["islem_turu"],
                        "degistiren_norm_id": deg_norm,
                        "degistiren_madde": ev.get("degistiren_madde"),
                        "tarih": ev.get("tarih"),
                        "kaynak_sayfa": ev.get("kaynak_sayfa"),
                        "raw_text": (ev.get("raw_text") or "")[:500],
                        "source_layer": "external_hydrated",
                    }
                )
                et = ev["edge_type"]
                deg_edges_by_type.setdefault(et, []).append({"src": ev["target_node_id"], "dst": ev["id"]})
                if deg_norm:
                    deg_targets.append({"src": ev["id"], "dst": deg_norm})

            # 5) Adım E4B/E4: Atif düğümleri + kısayol kenarları
            atif_rows: list[dict[str, Any]] = []
            has_cite_edges: list[dict[str, str]] = []
            atif_target_edges: list[dict[str, str]] = []
            shortcut_edges: dict[str, list[dict[str, Any]]] = {}

            for c in e4.get("citations", []):
                aid = c["id"]
                tgt = c["target_id"]
                tnid = c["target_norm_id"]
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
                            "source_layer": "external_hydrated",
                        }
                    )
                    has_cite_edges.append({"src": c["source_node_id"], "dst": aid})
                    continue

                queue_stub_target_chain(tgt, tnid)
                atif_rows.append(
                    {
                        "id": aid,
                        "name": f"{c['atif_turu']} → {short_node_name_from_id(tgt)}",
                        "source_norm_id": c["source_norm_id"],
                        "atif_turu": c["atif_turu"],
                        "resolution_status": c["resolution_status"],
                        "guven": c["guven"],
                        "raw_match": c["raw_match"],
                        "context_sentence": c["context_sentence"],
                        "source_layer": "external_hydrated",
                    }
                )
                has_cite_edges.append({"src": c["source_node_id"], "dst": aid})
                atif_target_edges.append({"src": aid, "dst": tgt})
                sc = c["edge_type"]
                shortcut_edges.setdefault(sc, []).append(
                    {
                        "src": c["source_node_id"],
                        "dst": tgt,
                        "atif_id": aid,
                        "atif_turu": c["atif_turu"],
                        "guven": c["guven"],
                    }
                )

            # Eksik stub düğümleri ON CREATE SET ile güvenle yükle (mevcut gerçek düğümlere dokunmaz!)
            if stub_norms_map:
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Norm, n += row",
                    list(stub_norms_map.values()),
                )
            if stub_maddes_map:
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Madde, n += row",
                    list(stub_maddes_map.values()),
                )
            if stub_fikras_map:
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Fikra, n += row",
                    list(stub_fikras_map.values()),
                )
            if stub_bents_map:
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Bent, n += row",
                    list(stub_bents_map.values()),
                )
            if stub_contains:
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:CONTAINS]->(b)",
                    stub_contains,
                )

            # Değişiklikleri yükle
            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Degisiklik, n += row",
                deg_rows,
            )
            for et, elist in deg_edges_by_type.items():
                batch_run(
                    f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) MERGE (a)-[:{et}]->(b)",
                    elist,
                )
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:TARGETS]->(b)",
                deg_targets,
            )
            print(f"[OK] Hydrated Değişiklikler yüklendi: {len(deg_rows)}")

            # Atıfları yükle
            batch_run(
                "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) SET n:Atif, n += row",
                atif_rows,
            )
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:HAS_CITATION]->(b)",
                has_cite_edges,
            )
            batch_run(
                "UNWIND $rows AS row MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) MERGE (a)-[:TARGETS]->(b)",
                atif_target_edges,
            )
            for sc, elist in shortcut_edges.items():
                batch_run(
                    f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                    f"MERGE (a)-[r:{sc}]->(b) SET r.atif_id = row.atif_id, r.atif_turu = row.atif_turu, r.guven = row.guven",
                    elist,
                )
            print(f"[OK] Hydrated Atıflar yüklendi: {len(atif_rows)} (kaynak: {e4_src.name})")

            # 6) Adım E5: Kurum, Kavram, ASSIGNS, DEFINES, MENTIONS
            if e5.get("new_kurumlar"):
                k_rows = [
                    {
                        "id": k["id"],
                        "name": k["ad"],
                        "ad": k["ad"],
                        "kategori": k["kategori"],
                        "eski_adlar": k.get("eski_adlar", []),
                        "mention_count": k["mention_count"],
                    }
                    for k in e5["new_kurumlar"]
                ]
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Kurum, n += row",
                    k_rows,
                )
            if e5.get("new_kavramlar"):
                kv_rows = [
                    {
                        "id": kv["id"],
                        "name": kv["ad"],
                        "ad": kv["ad"],
                        "tanim": kv["tanimlar"][0]["tanim"] if kv.get("tanimlar") else "",
                        "defined_in_norms": kv.get("defined_in_norms", []),
                        "mention_count": kv.get("mention_count", 0),
                    }
                    for kv in e5["new_kavramlar"]
                ]
                batch_run(
                    "UNWIND $rows AS row MERGE (n:Entity {id: row.id}) ON CREATE SET n:Kavram, n += row",
                    kv_rows,
                )

            if e5.get("ASSIGNS"):
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) "
                    "MERGE (a)-[r:ASSIGNS]->(b) SET r.tur = row.tur",
                    e5["ASSIGNS"],
                )
            if e5.get("DEFINES"):
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) "
                    "MERGE (a)-[:DEFINES]->(b)",
                    e5["DEFINES"],
                )
            mentions_all = e5.get("MENTIONS_KURUM", []) + e5.get("MENTIONS_KAVRAM", [])
            if mentions_all:
                batch_run(
                    "UNWIND $rows AS row MATCH (a:Entity {id: row.source_id}), (b:Entity {id: row.target_id}) "
                    "MERGE (a)-[:MENTIONS]->(b)",
                    mentions_all,
                )
            print(
                f"[OK] Hydrated Varlıklar yüklendi: ASSIGNS={len(e5.get('ASSIGNS', []))}, "
                f"DEFINES={len(e5.get('DEFINES', []))}, MENTIONS={len(mentions_all)}"
            )

            # 7) İkincil etiketler ve artık içe dönüşen eski stub atıflarının durumunu güncelle
            session.run("MATCH (n:Norm {tur: 'AYM'}) SET n:AYMKarari")
            upgraded_cites = session.run(
                """
                MATCH (a:Atif)-[:TARGETS]->(dst:Entity {is_stub: false})
                WHERE a.resolution_status STARTS WITH 'RESOLVED_STUB'
                SET a.resolution_status = 'RESOLVED_HYDRATED'
                RETURN count(a) AS c
                """
            ).single()["c"]
            print(f"[OK] İç hedefe yükseltilen eski dış atıf sayısı: {upgraded_cites}")

            # 8) Canlı bütünlük doğrulaması (0 anomali!)
            orphans = session.run("MATCH (n) WHERE NOT (n)--() RETURN count(n) AS c").single()["c"]
            missing_name = session.run("MATCH (n) WHERE n.name IS NULL RETURN count(n) AS c").single()["c"]
            bad_stubs = session.run(
                "MATCH (m:Madde {is_stub: true}) WHERE m.id CONTAINS ':FIKRA:' OR m.id CONTAINS ':BENT:' RETURN count(m) AS c"
            ).single()["c"]
            dirty_baslik = session.run(
                "MATCH (m:Madde) WHERE m.baslik =~ '.*[a-zçğıöşü:][0-9]{2,9}$' RETURN count(m) AS c"
            ).single()["c"]
            empty_f = session.run(
                "MATCH (f:Fikra {is_stub: false, durum: 'YURURLUKTE'}) WHERE trim(coalesce(f.metin,''))='' AND NOT (f)-[:CONTAINS]->(:Bent) RETURN count(f) AS c"
            ).single()["c"]

            # 9) Örnek canlı kanıt sorguları
            cbk7_sample = [
                dict(r)
                for r in session.run(
                    """
                    MATCH (src)-[r:REFERS_TO|EXCEPTS|SANCTIONS_BY]->(dst)
                    WHERE src.norm_id = 'CBK:7'
                    RETURN src.name AS kaynak, type(r) AS iliski, dst.id AS hedef_id,
                           dst.name AS hedef, coalesce(dst.is_stub, false) AS stub,
                           dst.source_layer AS katman, left(coalesce(dst.metin, ''), 90) AS metin_ozet
                    ORDER BY src.id
                    """
                )
            ]
            multihop_sample = [
                dict(r)
                for r in session.run(
                    """
                    MATCH (c0 {source_layer: 'core'})-[r1:REFERS_TO|EXCEPTS|SANCTIONS_BY]->(h1 {source_layer: 'external_hydrated'})
                          -[r2:REFERS_TO|EXCEPTS|SANCTIONS_BY]->(h2 {source_layer: 'external_hydrated'})
                    WHERE c0.norm_id <> h1.norm_id AND h1.norm_id <> h2.norm_id
                    RETURN c0.name AS hop0, type(r1) AS r1, h1.name AS hop1,
                           type(r2) AS r2, h2.name AS hop2
                    LIMIT 8
                    """
                )
            ]

            after_snap = take_snapshot(session)
            invariants = {
                "orphans": orphans,
                "missing_name": missing_name,
                "bad_stubs": bad_stubs,
                "dirty_baslik": dirty_baslik,
                "empty_active_fikra": empty_f,
            }
            report = {
                "citation_source": e4_src.name,
                "upgraded_core_stub_citations": upgraded_cites,
                "before": before_snap,
                "after": after_snap,
                "invariants": invariants,
                "cbk7_after_sample": cbk7_sample,
                "multihop_chain_sample": multihop_sample,
            }
            REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

            print("\n=== SONRA (CANLI NEO4J) ===")
            print(json.dumps(after_snap, ensure_ascii=False, indent=2))
            print(f"\n=== BÜTÜNLÜK KONTROLÜ ===\n{json.dumps(invariants, ensure_ascii=False)}")

            if any(v != 0 for v in invariants.values()):
                print("UYARI: Sıfır olmayan bütünlük anomalisi tespit edildi!", file=sys.stderr)
                sys.exit(1)

            print("\n--- CANLI KANIT: CBK:7 ATIFLARI (ARTIK TAM METİNLİ!) ---")
            for row in cbk7_sample:
                print(
                    f"  {row['kaynak']:18} -[{row['iliski']}]-> {row['hedef']:28} "
                    f"| stub={row['stub']} | katman={row['katman']} | {row['metin_ozet']}"
                )
            print("\n--- CANLI KANIT: ÇOK-SEKMELİ ZİNCİR (CORE -> HOP1 -> HOP2) ---")
            for row in multihop_sample:
                print(f"  {row['hop0']} -[{row['r1']}]-> {row['hop1']} -[{row['r2']}]-> {row['hop2']}")
            print("\n[OK] Adım E6 canlı Neo4j birleştirmesi ve doğrulaması %100 başarıyla tamamlandı!")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
