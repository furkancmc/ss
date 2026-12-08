"""İP1 Manuel Örneklem Doğrulama Şablonu Üretici.

Canlı Neo4j bilgi grafından tabakalı (stratified) rastgele örneklem çeker:
  - 30 Madde (Çekirdek Kanunlar + CBK:7 + 8 Yönetmelik + Dış Zenginleştirilmiş Maddeler)
  - 50 Atıf (6 hukuki atıf türü + deterministik/LLM/yönetmelik/dış hedefler)

Tezdeki "Ayrıştırma ve atıf doğruluğu örneklem üzerinden elle kontrol edilecektir"
gereksinimini karşılamak üzere doldurulabilir Markdown + CSV kontrol tabloları üretir.

Çıktılar:
  - `docs/IP1_ELLE_DOGRULAMA_ORNEKLEMI.md`
  - `data/ip1_manual_audit_maddes.csv`
  - `data/ip1_manual_audit_citations.csv`
"""

from __future__ import annotations

import csv
import os
import random
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

OUT_MD = ROOT_DIR / "docs" / "IP1_ELLE_DOGRULAMA_ORNEKLEMI.md"
OUT_CSV_M = ROOT_DIR / "data" / "ip1_manual_audit_maddes.csv"
OUT_CSV_C = ROOT_DIR / "data" / "ip1_manual_audit_citations.csv"


def pick_stratified(rows: list[dict[str, Any]], key: str, quotas: dict[str, int], seed: int = 42) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    by_k: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_k.setdefault(str(r.get(key) or "other"), []).append(r)
    chosen: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for k, q in quotas.items():
        pool = list(by_k.get(k, []))
        rng.shuffle(pool)
        for item in pool[:q]:
            chosen.append(item)
            used_ids.add(item["id"])
    return chosen


def main() -> None:
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ["NEO4J_PASSWORD"]

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session() as s:
            maddes = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (m:Madde {is_stub: false, durum: 'YURURLUKTE'})
                    OPTIONAL MATCH (m)-[:CONTAINS]->(f:Fikra)
                    OPTIONAL MATCH (f)-[:CONTAINS]->(b:Bent)
                    RETURN m.id AS id, m.name AS name, m.norm_id AS norm_id,
                           coalesce(m.source_layer, 'core') AS layer,
                           coalesce(m.baslik, '-') AS baslik,
                           count(DISTINCT f) AS fikra_sayisi,
                           count(DISTINCT b) AS bent_sayisi,
                           left(replace(replace(coalesce(m.metin,''), '\n', ' '), '|', '/'), 140) AS metin_ozet
                    """
                )
            ]
            cites = [
                dict(r)
                for r in s.run(
                    """
                    MATCH (src)-[:HAS_CITATION]->(a:Atif)
                    OPTIONAL MATCH (a)-[:TARGETS]->(dst)
                    RETURN a.id AS id,
                           coalesce(src.name, src.id) AS kaynak,
                           coalesce(a.source_layer, 'core') AS layer,
                           a.atif_turu AS tur,
                           a.resolution_status AS durum,
                           a.raw_match AS eslesen_ifade,
                           coalesce(dst.name, a.resolution_status) AS hedef,
                           left(replace(replace(coalesce(a.context_sentence,''), '\n', ' '), '|', '/'), 150) AS cumle
                    """
                )
            ]
    finally:
        driver.close()

    sample_m = pick_stratified(
        maddes,
        "layer",
        {"core": 14, "regulation": 10, "external_hydrated": 6},
        seed=2026,
    )
    sample_c = pick_stratified(
        cites,
        "layer",
        {"core": 22, "regulation": 16, "external_hydrated": 12},
        seed=2026,
    )

    with OUT_CSV_M.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["no", "id", "name", "layer", "baslik", "fikra_sayisi", "bent_sayisi", "metin_ozet", "insan_karari", "not"],
        )
        w.writeheader()
        for i, m in enumerate(sample_m, 1):
            w.writerow({"no": i, **{k: m[k] for k in ["id", "name", "layer", "baslik", "fikra_sayisi", "bent_sayisi", "metin_ozet"]}, "insan_karari": "", "not": ""})

    with OUT_CSV_C.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["no", "id", "kaynak", "layer", "tur", "durum", "eslesen_ifade", "hedef", "cumle", "hedef_dogru_mu", "tur_dogru_mu", "not"],
        )
        w.writeheader()
        for i, c in enumerate(sample_c, 1):
            w.writerow({"no": i, **{k: c[k] for k in ["id", "kaynak", "layer", "tur", "durum", "eslesen_ifade", "hedef", "cumle"]}, "hedef_dogru_mu": "", "tur_dogru_mu": "", "not": ""})

    lines = [
        "# İP1 Elle Doğrulama Örneklemi (30 Madde + 50 Atıf)",
        "",
        "Bu tablo, tez önerisindeki **İP1** (*\"Ayrıştırma ve atıf doğruluğu örneklem üzerinden elle kontrol edilecektir\"*) gereksinimi için canlı Neo4j bilgi grafından tabakalı rastgele örneklem (`seed=2026`) ile üretilmiştir.",
        "",
        "- **CSV sürümü (Excel'de işaretlemek için):** `data/ip1_manual_audit_maddes.csv` ve `data/ip1_manual_audit_citations.csv`",
        "- **İşaretleme kodu:** `D` = Doğru, `K` = Kısmen Doğru, `Y` = Yanlış",
        "",
        "## 1. Madde Hiyerarşi Ayrıştırma Örneklemi (30 Madde: 14 Çekirdek + 10 Yönetmelik + 6 Dış Madde)",
        "",
        "| # | Düğüm | Katman | Başlık | Fıkra / Bent | Metin Özeti | Karar (`D/K/Y`) | Not |",
        "|---:|---|---|---|---:|---|---|---|",
    ]
    for i, m in enumerate(sample_m, 1):
        lines.append(
            f"| {i} | `{m['name']}` | {m['layer']} | {m['baslik']} | {m['fikra_sayisi']} / {m['bent_sayisi']} | {m['metin_ozet']} | | |"
        )

    lines += [
        "",
        "## 2. Atıf Çıkarım ve Sınıflandırma Örneklemi (50 Atıf: 22 Çekirdek + 16 Yönetmelik + 12 Dış Madde)",
        "",
        "| # | Kaynak | Katman | Tür | Eşleşen İfade | Hedef | Bağlam Cümlesi | Hedef (`D/Y`) | Tür (`D/Y`) |",
        "|---:|---|---|---|---|---|---|---|---|",
    ]
    for i, c in enumerate(sample_c, 1):
        lines.append(
            f"| {i} | `{c['kaynak']}` | {c['layer']} | `{c['tur']}` | `{c['eslesen_ifade']}` | `{c['hedef']}` | {c['cumle']} | | |"
        )

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[OK] İP1 Manuel Doğrulama Örneklemi oluşturuldu: {len(sample_m)} madde, {len(sample_c)} atıf -> {OUT_MD}")


if __name__ == "__main__":
    main()
