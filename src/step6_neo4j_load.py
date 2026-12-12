"""Adım 6 – Neo4j Bilgi Grafı Yükleyici (`UNWIND + MERGE`) ve Çevrimdışı Bütünlük Doğrulayıcı.

Tüm çıkarım katmanlarını (Adım 0 tablolar, Adım 1 normlar, Adım 2 hiyerarşi,
Adım 3 değişiklikler, Adım 4B/4A atıflar + dış stub normlar, Adım 5A kurum/kavram/ASSIGNS)
tek bir tutarlı Bilgi Grafı paketinde birleştirir.

Kullanım:
  - Çevrimdışı bütünlük denetimi ve envanter raporu:
      python -m src.step6_neo4j_load --dry-run
  - Canlı Neo4j veritabanına yükleme (`.env` içinde NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD):
      python -m src.step6_neo4j_load --load
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

SCHEMA_PATH = ROOT_DIR / "cypher" / "schema.cypher"
STEP0_DIR = ROOT_DIR / "data" / "step0_parsed"
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP3_DIR = ROOT_DIR / "data" / "step3_amendments"
STEP4B_DIR = ROOT_DIR / "data" / "step4b_citations"
STEP4A_DIR = ROOT_DIR / "data" / "step4a_citations"
STUB4B_PATH = ROOT_DIR / "data" / "step4b_stub_norms.json"
STUB4A_PATH = ROOT_DIR / "data" / "step4a_stub_norms.json"
STEP5_DIR = ROOT_DIR / "data" / "step5_entities"
OUT_SUMMARY = ROOT_DIR / "data" / "step6_graph_inventory.json"


def build_graph_payload() -> dict[str, Any]:
    """Tüm ara JSON dosyalarından Neo4j'ye yüklenecek düğüm ve kenar listelerini hazırlar."""
    norms_real = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    use_4b = (STEP4B_DIR / "_summary.json").exists()
    cite_dir = STEP4B_DIR if use_4b else STEP4A_DIR
    stub_path = STUB4B_PATH if (use_4b and STUB4B_PATH.exists()) else STUB4A_PATH

    stubs = json.loads(stub_path.read_text(encoding="utf-8")) if stub_path.exists() else []

    nodes: dict[str, list[dict[str, Any]]] = {
        "Norm": [],
        "Kisim": [],
        "Bolum": [],
        "Madde": [],
        "Fikra": [],
        "Bent": [],
        "Tablo": [],
        "Degisiklik": [],
        "Atif": [],
        "Kurum": [],
        "Kavram": [],
    }
    edges: dict[str, list[dict[str, Any]]] = {
        "CONTAINS": [],
        "HAS_TABLE": [],
        "AMENDED_BY": [],
        "ADDED_BY": [],
        "REPEALED_BY": [],
        "ANNULLED_BY": [],
        "RATIFIED_BY": [],
        "HAS_FOOTNOTE": [],
        "HAS_CITATION": [],
        "TARGETS": [],
        "ENACTED_BY": [],
        "REFERS_TO": [],
        "EXCEPTS": [],
        "DELEGATES_TO": [],
        "DEFINES_BY": [],
        "SANCTIONS_BY": [],
        "TRANSITIONAL_FOR": [],
        "ASSIGNS": [],
        "DEFINES": [],
        "MENTIONS": [],
        "SUCCEEDED_BY": [],
    }

    all_norm_ids: set[str] = set()
    all_node_ids: set[str] = set()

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
        # Örn: KANUN:5202:MADDE:4:FIKRA:1:BENT:B -> "5202 Md.4 F.1 (b)"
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

    def is_sequential_fn_run(digits: str) -> bool:
        """'1213', '2425', '232425' gibi ardışık üst simge dizisi mi kontrol eder (yıllara dokunmaz)."""
        if not digits.isdigit() or len(digits) < 2:
            return False
        # Gerçek yıl (1920..2035) tek başına silinmesin (1920 hariç: 19+20 ardışık ama başlık sonunda harfe yapışık!)
        for start_len in range(1, min(4, len(digits))):
            n = int(digits[:start_len])
            if n == 0:
                continue
            cur = start_len
            parts_cnt = 1
            while cur < len(digits):
                nxt = str(n + 1)
                if digits.startswith(nxt, cur):
                    cur += len(nxt)
                    n += 1
                    parts_cnt += 1
                else:
                    break
            if cur == len(digits) and parts_cnt >= 2:
                return True
        return False

    def clean_heading(baslik: str | None) -> str | None:
        """Başlık sonuna yapışan üst simge dipnot rakamlarını (ör. 'ön ilan232425') temizler."""
        if not baslik:
            return baslik
        b = re.sub(r"\[FN:\d+\]", "", baslik).strip()
        m = re.search(r"([a-zçğıöşüA-ZÇĞİÖŞÜ:’'\"])(\d{2,9})$", b)
        if m and is_sequential_fn_run(m.group(2)):
            b = b[: m.start(2)].rstrip(": ").strip()
        return b or None

    def clean_stub_norm_ad(tur: str, no: str, observed_name: str) -> str:
        """Dış stub norm adından tarih önekini ve Türkçe çekim eklerini temizler."""
        if tur == "AYM":
            return f"Anayasa Mahkemesi Kararı ({no})"
        if tur == "ANAYASA":
            return "Türkiye Cumhuriyeti Anayasası"
        raw = re.sub(r"\s+", " ", (observed_name or "")).strip()
        # Tarih önekini soy: "20/11/2008 tarihli ve ..."
        raw = re.sub(r"^\d{1,2}[./]\d{1,2}[./]\d{4}\s+tarih(?:li)?\s+ve\s+", "", raw, flags=re.IGNORECASE).strip()
        # Sondaki çekim eklerini yalın hale getir
        raw = re.sub(r"\bKanun(?:unun|una|unda|undan|un|ları|larında|larına|lar)\b$", "Kanunu", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\bKararname(?:sinin|sine|sinde|sinden|nin|ye|de|den|yi)\b$", "Kararnamesi", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\bKHK(?:['’]?(?:nin|nın|ye|ya|de|da|den|dan|si|sı))?\b$", "KHK", raw, flags=re.IGNORECASE)
        if not raw or len(raw) < 4:
            tur_label = {
                "KANUN": "Kanun",
                "KHK": "Kanun Hükmünde Kararname",
                "CBK": "Cumhurbaşkanlığı Kararnamesi",
                "BKK": "Bakanlar Kurulu Kararı",
            }.get(tur, tur)
            return f"{no} sayılı {tur_label}"
        # "6111 sayılı KANUN" -> "6111 sayılı Kanun"
        raw = re.sub(r"\bsayılı\s+KANUN\b", "sayılı Kanun", raw)
        return raw

    def ensure_stub_norm(norm_id: str, observed_name: str = "") -> None:
        if norm_id in all_norm_ids or not norm_id or norm_id in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
            return
        parts = norm_id.split(":")
        tur = parts[0]
        no = ":".join(parts[1:]) if len(parts) > 1 else ""
        ad = clean_stub_norm_ad(tur, no, observed_name)
        name_short = f"AYM {no}" if tur == "AYM" else f"{tur} {no} (Dış)"
        nodes["Norm"].append(
            {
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
        )
        all_norm_ids.add(norm_id)
        all_node_ids.add(norm_id)

    def ensure_stub_target_node(target_id: str, target_norm_id: str) -> None:
        """Dış kanunun Madde -> Fıkra -> Bent hiyerarşisini gerçek kanunlarla birebir aynı etiketlerle açar."""
        if target_id in all_node_ids or target_id in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
            return
        ensure_stub_norm(target_norm_id)
        if target_id == target_norm_id:
            return

        # ID parçalarını yürüyerek eksik olan her katmanı (Madde -> Fikra -> Bent) doğru etiketle oluştur
        # Örn: KANUN:5510:MADDE:4:FIKRA:1:BENT:A
        parts = target_id.split(":")
        if len(parts) < 4:
            return

        # 1) Madde katmanı
        madde_tag = parts[2]
        madde_no = parts[3]
        madde_id = ":".join(parts[:4])
        if madde_id not in all_node_ids:
            turu_map = {
                "MADDE": "ANA",
                "EK_MADDE": "EK",
                "GECICI_MADDE": "GECICI",
                "EK_GECICI_MADDE": "EK_GECICI",
                "MUKERRER_MADDE": "MUKERRER",
            }
            nodes["Madde"].append(
                {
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
            )
            all_node_ids.add(madde_id)
            edges["CONTAINS"].append({"src": target_norm_id, "dst": madde_id})

        if len(parts) < 6:
            return

        # 2) Fıkra katmanı (varsa)
        parent_id = madde_id
        if parts[4] == "FIKRA":
            fikra_no = parts[5]
            fikra_id = ":".join(parts[:6])
            if fikra_id not in all_node_ids:
                nodes["Fikra"].append(
                    {
                        "id": fikra_id,
                        "name": f"{short_node_name_from_id(fikra_id)} (Dış)",
                        "norm_id": target_norm_id,
                        "no": fikra_no,
                        "sira": int(fikra_no) if fikra_no.isdigit() else 1,
                        "numarali": True,
                        "metin": "",
                        "durum": "STUB",
                        "kaynak_sayfa": None,
                        "is_stub": True,
                    }
                )
                all_node_ids.add(fikra_id)
                edges["CONTAINS"].append({"src": madde_id, "dst": fikra_id})
            parent_id = fikra_id

        # 3) Bent katmanı (varsa)
        if len(parts) >= 8 and parts[6] == "BENT":
            bent_no = parts[7]
            bent_id = ":".join(parts[:8])
            if bent_id not in all_node_ids:
                nodes["Bent"].append(
                    {
                        "id": bent_id,
                        "name": f"{short_node_name_from_id(bent_id)} (Dış)",
                        "norm_id": target_norm_id,
                        "no": bent_no.lower(),
                        "sira": 1,
                        "metin": "",
                        "durum": "STUB",
                        "kaynak_sayfa": None,
                        "is_stub": True,
                    }
                )
                all_node_ids.add(bent_id)
                edges["CONTAINS"].append({"src": parent_id, "dst": bent_id})

    # 1. Gerçek 16 Norm
    for n in norms_real:
        short_ad = n["ad"] if len(n["ad"]) <= 34 else n["ad"][:32] + "…"
        nodes["Norm"].append(
            {
                "id": n["norm_id"],
                "name": f"{short_norm_label(n['norm_id'])} {short_ad}",
                "tur": n["tur"],
                "no": n["no"],
                "ad": n["ad"],
                "kabul_tarihi": n["kabul_tarihi"],
                "rg_tarih": n["rg_tarih"],
                "rg_sayi": n["rg_sayi"],
                "is_stub": False,
            }
        )
        all_norm_ids.add(n["norm_id"])
        all_node_ids.add(n["norm_id"])

    # Dış stub normları (Adım 4)
    for s in stubs:
        ensure_stub_norm(s["norm_id"], s.get("ad_observed", ""))

    # 2. PASS 1: Tüm 16 gerçek normun hiyerarşi düğümlerini (Adım 2) ve tablolarını (Adım 0) yükle
    # (Böylece cbk_7 -> kanun_657 gibi çapraz atıflar işlenirken gerçek hedef düğümler zaten all_node_ids içinde olur!)
    step0_cache: dict[str, dict[str, Any]] = {}
    step2_cache: dict[str, dict[str, Any]] = {}
    step3_cache: dict[str, dict[str, Any]] = {}
    step4_cache: dict[str, dict[str, Any]] = {}

    for n in norms_real:
        fid = n["file_id"]
        nid = n["norm_id"]

        d0 = json.loads((STEP0_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d2 = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d3 = json.loads((STEP3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d4 = json.loads((cite_dir / f"{fid}.json").read_text(encoding="utf-8"))
        step0_cache[fid], step2_cache[fid], step3_cache[fid], step4_cache[fid] = d0, d2, d3, d4
        clean_texts = d3.get("clean_texts", {})

        # Tablolar
        for t in d0.get("tables", []):
            tid = f"{nid}:TABLO:{t['table_id']}"
            nodes["Tablo"].append(
                {
                    "id": tid,
                    "name": f"{short_norm_label(nid)} Tablo {t['table_id']}",
                    "norm_id": nid,
                    "table_id": t["table_id"],
                    "page": t["page"],
                    "row_count": t["row_count"],
                    "col_count": t["col_count"],
                    "is_amendment_table": bool(t.get("is_amendment_table")),
                    "markdown": t["markdown"][:12000],
                }
            )
            all_node_ids.add(tid)
            edges["HAS_TABLE"].append({"src": nid, "dst": tid})

        for k in d2["kisims"]:
            nodes["Kisim"].append(
                {
                    "id": k["id"],
                    "name": f"{short_norm_label(nid)} Kısım {k['no']}",
                    "norm_id": nid,
                    "no": k["no"],
                    "baslik": clean_heading(k.get("baslik")),
                    "sira": k["sira"],
                    "kaynak_sayfa": k["kaynak_sayfa"],
                }
            )
            all_node_ids.add(k["id"])
            edges["CONTAINS"].append({"src": k["parent_id"], "dst": k["id"]})

        for b in d2["bolums"]:
            nodes["Bolum"].append(
                {
                    "id": b["id"],
                    "name": f"{short_norm_label(nid)} Bölüm {b['no']}",
                    "norm_id": nid,
                    "no": b["no"],
                    "baslik": clean_heading(b.get("baslik")),
                    "sira": b["sira"],
                    "kaynak_sayfa": b["kaynak_sayfa"],
                }
            )
            all_node_ids.add(b["id"])
            edges["CONTAINS"].append({"src": b["parent_id"], "dst": b["id"]})

        for m in d2["maddes"]:
            clean_m = pick_clean_text(clean_texts, m)
            nodes["Madde"].append(
                {
                    "id": m["id"],
                    "name": short_madde_name(nid, m["madde_turu"], m["no"], m["durum"]),
                    "norm_id": nid,
                    "madde_turu": m["madde_turu"],
                    "no": m["no"],
                    "baslik": clean_heading(m.get("baslik")),
                    "metin": clean_m,
                    "durum": m["durum"],
                    "kaynak_sayfa": m["kaynak_sayfa"],
                    "bitis_sayfa": m["bitis_sayfa"],
                    "is_stub": False,
                }
            )
            all_node_ids.add(m["id"])
            edges["CONTAINS"].append({"src": m["parent_id"], "dst": m["id"]})

        for f in d2["fikras"]:
            clean_f = pick_clean_text(clean_texts, f)
            nodes["Fikra"].append(
                {
                    "id": f["id"],
                    "name": short_node_name_from_id(f["id"]),
                    "norm_id": nid,
                    "no": f["no"],
                    "sira": f["sira"],
                    "numarali": f["numarali"],
                    "metin": clean_f,
                    "durum": f["durum"],
                    "kaynak_sayfa": f["kaynak_sayfa"],
                    "is_stub": False,
                }
            )
            all_node_ids.add(f["id"])
            edges["CONTAINS"].append({"src": f["parent_id"], "dst": f["id"]})

        for bt in d2["bents"]:
            clean_b = pick_clean_text(clean_texts, bt)
            nodes["Bent"].append(
                {
                    "id": bt["id"],
                    "name": short_node_name_from_id(bt["id"]),
                    "norm_id": nid,
                    "no": bt["no"],
                    "sira": bt["sira"],
                    "metin": clean_b,
                    "durum": bt["durum"],
                    "kaynak_sayfa": bt["kaynak_sayfa"],
                    "is_stub": False,
                }
            )
            all_node_ids.add(bt["id"])
            edges["CONTAINS"].append({"src": bt["parent_id"], "dst": bt["id"]})

    # 2B. PASS 2: Değişiklikler (Adım 3) ve Atıflar (Adım 4)
    for n in norms_real:
        fid = n["file_id"]
        nid = n["norm_id"]
        d3 = step3_cache[fid]
        d4 = step4_cache[fid]

        # Adım 3: Degisiklik düğümleri ve kenarları
        for ev in d3.get("events", []):
            deg_id = ev["id"]
            deg_norm = ev.get("degistiren_norm_id")
            if deg_norm:
                ensure_stub_norm(deg_norm)
            nodes["Degisiklik"].append(
                {
                    "id": deg_id,
                    "name": f"{ev['islem_turu']}: {deg_norm or 'Dipnot'}",
                    "norm_id": nid,
                    "source_channel": ev["source_channel"],
                    "islem_turu": ev["islem_turu"],
                    "degistiren_norm_id": deg_norm,
                    "degistiren_madde": ev.get("degistiren_madde"),
                    "tarih": ev.get("tarih"),
                    "kaynak_sayfa": ev["kaynak_sayfa"],
                    "raw_text": ev["raw_text"],
                }
            )
            all_node_ids.add(deg_id)
            etype = ev["edge_type"]
            if etype in edges:
                edges[etype].append({"src": ev["target_node_id"], "dst": deg_id})
            if deg_norm:
                edges["ENACTED_BY"].append({"src": deg_id, "dst": deg_norm})

        # Adım 4: Atif düğümleri + kısayol kenarları
        for c in d4.get("citations", []):
            aid = c["id"]
            tgt = c["target_id"]
            tnid = c["target_norm_id"]
            if tgt in ("UNRESOLVED", "GENERAL_NON_SPECIFIC"):
                # Atif düğümü olarak saklanır ama hedef kenarı kurulmaz
                nodes["Atif"].append(
                    {
                        "id": aid,
                        "name": f"{c['atif_turu']} ({c['raw_match'][:24]})",
                        "source_norm_id": nid,
                        "atif_turu": c["atif_turu"],
                        "resolution_status": c["resolution_status"],
                        "guven": c["guven"],
                        "raw_match": c["raw_match"],
                        "context_sentence": c["context_sentence"],
                    }
                )
                all_node_ids.add(aid)
                edges["HAS_CITATION"].append({"src": c["source_node_id"], "dst": aid})
                continue

            if c.get("target_is_stub") or tgt not in all_node_ids:
                ensure_stub_target_node(tgt, tnid)

            nodes["Atif"].append(
                {
                    "id": aid,
                    "name": f"{c['atif_turu']} → {short_node_name_from_id(tgt)}",
                    "source_norm_id": nid,
                    "atif_turu": c["atif_turu"],
                    "resolution_status": c["resolution_status"],
                    "guven": c["guven"],
                    "raw_match": c["raw_match"],
                    "context_sentence": c["context_sentence"],
                }
            )
            all_node_ids.add(aid)
            edges["HAS_CITATION"].append({"src": c["source_node_id"], "dst": aid})
            edges["TARGETS"].append({"src": aid, "dst": tgt})

            shortcut = c["edge_type"]
            if shortcut in edges:
                edges[shortcut].append(
                    {
                        "src": c["source_node_id"],
                        "dst": tgt,
                        "atif_id": aid,
                        "atif_turu": c["atif_turu"],
                        "guven": c["guven"],
                    }
                )

    # 3. Adım 5A: Kurumlar, Kavramlar ve İlişkiler
    if (STEP5_DIR / "kurumlar.json").exists():
        for k in json.loads((STEP5_DIR / "kurumlar.json").read_text(encoding="utf-8")):
            nodes["Kurum"].append(
                {
                    "id": k["id"],
                    "name": k["ad"],
                    "ad": k["ad"],
                    "kategori": k["kategori"],
                    "eski_adlar": k.get("eski_adlar", []),
                    "mention_count": k["mention_count"],
                }
            )
            all_node_ids.add(k["id"])

        def_by_pair: dict[tuple[str, str], dict[str, str]] = {}
        for kv in json.loads((STEP5_DIR / "kavramlar.json").read_text(encoding="utf-8")):
            tanimlar = kv.get("tanimlar", [])
            for t in tanimlar:
                def_by_pair[(t["node_id"], kv["id"])] = {
                    "tanim": t.get("tanim", ""),
                    "norm_id": t.get("norm_id", ""),
                }
            first_def = tanimlar[0]["tanim"] if tanimlar else ""
            nodes["Kavram"].append(
                {
                    "id": kv["id"],
                    "name": kv["ad"],
                    "ad": kv["ad"],
                    "tanim": first_def,
                    "tanimlar_json": json.dumps(tanimlar, ensure_ascii=False),
                    "defined_in_norms": kv.get("defined_in_norms", []),
                    "mention_count": kv["mention_count"],
                }
            )
            all_node_ids.add(kv["id"])

        rels = json.loads((STEP5_DIR / "relations.json").read_text(encoding="utf-8"))
        for e in rels.get("ASSIGNS", []):
            edges["ASSIGNS"].append(
                {"src": e["source_id"], "dst": e["target_id"], "tur": e["tur"]}
            )
        for e in rels.get("DEFINES", []):
            dinfo = def_by_pair.get((e["source_id"], e["target_id"]), {})
            edges["DEFINES"].append(
                {
                    "src": e["source_id"],
                    "dst": e["target_id"],
                    "norm_id": e.get("norm_id") or dinfo.get("norm_id", ""),
                    "tanim": dinfo.get("tanim", ""),
                }
            )
        for e in rels.get("MENTIONS_KURUM", []) + rels.get("MENTIONS_KAVRAM", []):
            edges["MENTIONS"].append({"src": e["source_id"], "dst": e["target_id"]})
        for e in rels.get("SUCCEEDED_BY", []):
            edges["SUCCEEDED_BY"].append(
                {"src": e["source_id"], "dst": e["target_id"], "via": e.get("via_norm_id")}
            )

    # Çevrimdışı bütünlük kontrolü: her kenarın src ve dst ucu all_node_ids içinde olmalı!
    broken_edges: list[tuple[str, str, str]] = []
    for etype, elist in edges.items():
        for e in elist:
            if e["src"] not in all_node_ids or e["dst"] not in all_node_ids:
                broken_edges.append((etype, e["src"], e["dst"]))

    return {
        "citation_source": "step4b" if use_4b else "step4a",
        "nodes": nodes,
        "edges": edges,
        "broken_edges": broken_edges,
    }


def load_into_neo4j(payload: dict[str, Any], batch_size: int = 500) -> None:
    """Hazırlanan grafı UNWIND + MERGE ile idempotent olarak Neo4j'ye yükler."""
    try:
        from neo4j import GraphDatabase
    except ImportError:
        print("Hata: `neo4j` Python sürücüsü kurulu değil (`pip install neo4j`).", file=sys.stderr)
        sys.exit(1)

    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        print("Hata: NEO4J_PASSWORD .env içinde tanımlı değil.", file=sys.stderr)
        sys.exit(1)

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as session:
            # 1. schema.cypher çalıştır
            schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            for stmt in [s.strip() for s in schema_sql.split(";") if s.strip()]:
                clean_lines = [l for l in stmt.splitlines() if not l.strip().startswith("//")]
                q = "\n".join(clean_lines).strip()
                if q:
                    session.run(q)
            print("[OK] schema.cypher kısıt ve indeksleri uygulandı.")

            # 2. Düğümleri UNWIND + MERGE ile yükle (ortak :Entity etiketi O(1) indeks araması sağlar)
            for label, rows in payload["nodes"].items():
                if not rows:
                    continue
                cypher = f"UNWIND $rows AS row MERGE (n:Entity {{id: row.id}}) SET n:{label}, n += row"
                for i in range(0, len(rows), batch_size):
                    session.run(cypher, rows=rows[i : i + batch_size])
                print(f"[OK] Düğüm {label:12}: {len(rows):5} yüklendi")

            # AYM kararlarına ikincil :AYMKarari etiketi ekle (sorgu kolaylığı için)
            session.run("MATCH (n:Norm {tur: 'AYM'}) SET n:AYMKarari")
            print("[OK] AYM kararları :AYMKarari etiketiyle işaretlendi.")

            # 3. Kenarları UNWIND + MERGE ile yükle (:Entity indeksi ile saniyeler içinde biter)
            for etype, rows in payload["edges"].items():
                if not rows:
                    continue
                if etype in ("REFERS_TO", "EXCEPTS", "DELEGATES_TO", "DEFINES_BY", "SANCTIONS_BY", "TRANSITIONAL_FOR"):
                    cypher_plain = (
                        f"UNWIND $rows AS row "
                        f"MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                        f"MERGE (a)-[r:{etype} {{atif_id: row.atif_id}}]->(b) "
                        f"SET r.atif_turu = row.atif_turu, r.guven = row.guven"
                    )
                elif etype == "ASSIGNS":
                    cypher_plain = (
                        "UNWIND $rows AS row "
                        "MATCH (a:Entity {id: row.src}), (b:Entity {id: row.dst}) "
                        "MERGE (a)-[r:ASSIGNS {tur: row.tur}]->(b)"
                    )
                else:
                    cypher_plain = (
                        f"UNWIND $rows AS row "
                        f"MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                        f"MERGE (a)-[r:{etype}]->(b)"
                    )
                    if etype == "DEFINES":
                        cypher_plain += " SET r.tanim = row.tanim, r.norm_id = row.norm_id"
                    elif etype == "SUCCEEDED_BY":
                        cypher_plain += " SET r.via = row.via"

                created = 0
                for i in range(0, len(rows), batch_size):
                    res = session.run(cypher_plain, rows=rows[i : i + batch_size])
                    created += res.consume().counters.relationships_created
                print(f"[OK] Kenar {etype:18}: {len(rows):5} işlendi (yeni: {created})")
    finally:
        driver.close()



def pick_clean_text(clean_texts: dict[str, str], node: dict[str, Any]) -> str:
    """Adım 3'ün temiz metnini kullanır. Bilerek boş bırakılan MÜLGA/İPTAL düğümler boş kalır;
    yürürlükteki bir düğümün temiz metni boşsa (yalnızca '(Değişik: ...)' notu) [FN:n] işaretleri
    atılmış ham metne düşülür, böylece yürürlükte boş düğüm oluşmaz ve graf metnine işaretçi sızmaz."""
    txt = clean_texts.get(node["id"])
    if txt is not None and (txt.strip() or node.get("durum") != "YURURLUKTE"):
        return txt
    return re.sub(r"\[FN:\d+\]", "", node["metin"]).strip()

def main() -> None:
    parser = argparse.ArgumentParser(description="Neo4j Bilgi Grafı Yükleyici & Bütünlük Denetleyici")
    parser.add_argument("--dry-run", action="store_true", help="Neo4j bağlantısı olmadan tam bütünlük kontrolü")
    parser.add_argument("--load", action="store_true", help="Canlı Neo4j veritabanına yükle")
    args = parser.parse_args()

    payload = build_graph_payload()
    node_counts = {k: len(v) for k, v in payload["nodes"].items()}
    edge_counts = {k: len(v) for k, v in payload["edges"].items() if len(v) > 0}
    tot_nodes = sum(node_counts.values())
    tot_edges = sum(edge_counts.values())

    inventory = {
        "citation_source": payload["citation_source"],
        "total_nodes": tot_nodes,
        "total_edges": tot_edges,
        "nodes": node_counts,
        "edges": edge_counts,
        "broken_edges_count": len(payload["broken_edges"]),
    }
    OUT_SUMMARY.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"=== GRAF ENVANTERİ (kaynak: {payload['citation_source']}) ===")
    print(f"  Toplam Düğüm: {tot_nodes} -> {node_counts}")
    print(f"  Toplam Kenar: {tot_edges} -> {edge_counts}")
    print(f"  Kırık/eksik uçlu kenar: {len(payload['broken_edges'])}")
    if payload["broken_edges"]:
        print("  Örnek kırık kenarlar:", payload["broken_edges"][:5])
        sys.exit(1)

    if args.load:
        load_into_neo4j(payload)
    else:
        print("\n[OK] Çevrimdışı graf bütünlüğü %100 doğrulandı (0 kırık kenar).")


if __name__ == "__main__":
    main()
