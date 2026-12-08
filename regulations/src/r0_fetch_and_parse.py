"""Adım R0 – 8 Savunma Sanayii Uygulama Yönetmeliğinin İndirilmesi ve Yapısal Ayrıştırılması.

Resmî `mevzuat.gov.tr` kaynaklarından 8 yönetmeliği (5 PDF + 3 Word-HTML)
indirir ve çekirdek boru hattıyla (`data/step0_parsed/*.json`) birebir aynı
JSON şemasına dönüştürür:
  - PDF dosyaları doğrudan `src.step0_extract.extract_pdf()` ile işlenir
    (dinamik font, vektör dipnot ayrımı, `[FN:n]`, `find_tables()`, paragraf kırılımı).
  - Resmî Word-HTML (`.htm`) dosyaları `html.parser` ile ayrıştırılarak paragraf
    bütünlüğü, satır içi değişiklik ibareleri ve `<table>` Markdown tabloları
    birebir aynı şemaya yazılır.

Çıktılar:
  - `regulations/raw/<file_id>.(pdf|htm)` (git dışı)
  - `regulations/data/step_r0_parsed/<file_id>.json`
  - `regulations/data/manifest.json`
"""

from __future__ import annotations

import html as html_lib
import json
import re
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from src.step0_extract import process_pdf

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
REG_DIR = ROOT_DIR / "regulations"
RAW_DIR = REG_DIR / "raw"
PARSED_DIR = REG_DIR / "data" / "step_r0_parsed"
MANIFEST_PATH = REG_DIR / "data" / "manifest.json"

REGULATIONS_CATALOG: list[dict[str, Any]] = [
    {
        "file_id": "yonetmelik_2007_11994",
        "norm_id": "YONETMELIK:2007_11994",
        "no": "2007/11994",
        "ad": "Harp Araç ve Gereçleri ile Silah, Mühimmat ve Patlayıcı Madde Üreten Sanayi Kuruluşlarının Denetimi Hakkında Yönetmelik",
        "format": "pdf",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/3.5.200711994.pdf",
        "dayanak_norms": ["KANUN:5201"],
        "aliases": [
            "2007/11994 sayılı Yönetmelik",
            "Harp Araç ve Gereçleri ile Silah, Mühimmat ve Patlayıcı Madde Üreten Sanayi Kuruluşlarının Denetimi Hakkında Yönetmelik",
        ],
    },
    {
        "file_id": "yonetmelik_27601",
        "norm_id": "YONETMELIK:27601",
        "no": "27601",
        "ad": "Savunma Sanayii Güvenliği Yönetmeliği",
        "format": "htm",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/yonetmelik/7.5.14009.htm",
        "dayanak_norms": ["KANUN:5202"],
        "rg_tarih_hint": "2010-06-04",
        "rg_sayi_hint": "27601",
        "aliases": [
            "Savunma Sanayii Güvenliği Yönetmeliği",
            "27601 sayılı Savunma Sanayii Güvenliği Yönetmeliği",
            "Mevzuat No 14009",
        ],
    },
    {
        "file_id": "yonetmelik_9014",
        "norm_id": "YONETMELIK:9014",
        "no": "9014",
        "ad": "Taşınır Mal Yönetmeliği",
        "format": "pdf",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/21.5.9014.pdf",
        "dayanak_norms": ["KANUN:5018"],
        "aliases": [
            "Taşınır Mal Yönetmeliği",
            "2006/11545 sayılı Taşınır Mal Yönetmeliği",
            "9014 sayılı Taşınır Mal Yönetmeliği",
        ],
    },
    {
        "file_id": "yonetmelik_91_1779",
        "norm_id": "YONETMELIK:91_1779",
        "no": "91/1779",
        "ad": "Ateşli Silahlar ve Bıçaklar ile Diğer Aletler Hakkında Yönetmelik",
        "format": "pdf",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/21.5.911779.pdf",
        "dayanak_norms": ["KANUN:6136"],
        "aliases": [
            "Ateşli Silahlar ve Bıçaklar ile Diğer Aletler Hakkında Yönetmelik",
            "91/1779 sayılı Yönetmelik",
        ],
    },
    {
        "file_id": "yonetmelik_9600",
        "norm_id": "YONETMELIK:9600",
        "no": "9600",
        "ad": "Ön Ödeme Usul ve Esasları Hakkında Yönetmelik",
        "format": "pdf",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/21.5.9600.pdf",
        "dayanak_norms": ["KANUN:5018"],
        "aliases": [
            "Ön Ödeme Usul ve Esasları Hakkında Yönetmelik",
            "2005/9913 sayılı Ön Ödeme Usul ve Esasları Hakkında Yönetmelik",
            "9600 sayılı Ön Ödeme Usul ve Esasları Hakkında Yönetmelik",
        ],
    },
    {
        "file_id": "yonetmelik_21549",
        "norm_id": "YONETMELIK:21549",
        "no": "21549",
        "ad": "Türk Silahlı Kuvvetleri Stratejik Hedef Planının Gerçekleştirilmesi Maksadıyla Yapılacak Harcamalar İçin Verilen Avans ve Kredi İşlemlerine İlişkin Yönetmelik",
        "format": "htm",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/yonetmelik/7.5.5914.htm",
        "dayanak_norms": ["KANUN:3833"],
        "rg_tarih_hint": "1993-04-11",
        "rg_sayi_hint": "21549",
        "aliases": [
            "21549 sayılı Yönetmelik",
            "Türk Silahlı Kuvvetleri Stratejik Hedef Planının Gerçekleştirilmesi Maksadıyla Yapılacak Harcamalar İçin Verilen Avans ve Kredi İşlemlerine İlişkin Yönetmelik",
            "Mevzuat No 5914",
        ],
    },
    {
        "file_id": "yonetmelik_26315",
        "norm_id": "YONETMELIK:26315",
        "no": "26315",
        "ad": "Kamu İdarelerine Ait Taşınmazların Tahsis ve Devri Hakkında Yönetmelik",
        "format": "htm",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/yonetmelik/7.5.10691.htm",
        "dayanak_norms": ["KANUN:5018"],
        "rg_tarih_hint": "2006-10-10",
        "rg_sayi_hint": "26315",
        "aliases": [
            "Kamu İdarelerine Ait Taşınmazların Tahsis ve Devri Hakkında Yönetmelik",
            "26315 sayılı Yönetmelik",
            "Mevzuat No 10691",
        ],
    },
    {
        "file_id": "yonetmelik_2008_14174",
        "norm_id": "YONETMELIK:2008_14174",
        "no": "2008/14174",
        "ad": "Sosyal Güvenlik Kurumu Prim ve İdari Para Cezası Borçlarının Hakedişlerden Mahsubu, Ödenmesi ve İlişiksizlik Belgesinin Aranması Hakkında Yönetmelik",
        "format": "pdf",
        "source_url": "https://www.mevzuat.gov.tr/MevzuatMetin/3.5.200814174.pdf",
        "dayanak_norms": ["KANUN:5510"],
        "aliases": [
            "2008/14174 sayılı Yönetmelik",
            "Sosyal Güvenlik Kurumu Prim ve İdari Para Cezası Borçlarının Hakedişlerden Mahsubu, Ödenmesi ve İlişiksizlik Belgesinin Aranması Hakkında Yönetmelik",
        ],
    },
]


class MevzuatHTMLParser(HTMLParser):
    """mevzuat.gov.tr Word-HTML yönetmeliklerinden temiz paragraf ve tabloları çıkarır."""

    def __init__(self) -> None:
        super().__init__()
        self.skip_depth = 0
        self.in_table = 0
        self.in_row = False
        self.in_cell = False
        self.in_p = False
        self.in_sup = False

        self.paragraphs: list[str] = []
        self.cur_p: list[str] = []

        self.tables: list[list[list[str]]] = []
        self.cur_table: list[list[str]] = []
        self.cur_row: list[str] = []
        self.cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("style", "script", "head"):
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t == "table":
            self.in_table += 1
            if self.in_table == 1:
                self.cur_table = []
        elif t == "tr" and self.in_table == 1:
            self.in_row = True
            self.cur_row = []
        elif t in ("td", "th") and self.in_row:
            self.in_cell = True
            self.cur_cell = []
        elif t in ("p", "h1", "h2", "h3", "h4") and self.in_table == 0:
            self.in_p = True
            self.cur_p = []
        elif t == "br":
            if self.in_cell:
                self.cur_cell.append(" ")
            elif self.in_p:
                self.cur_p.append("__BR__")
        elif t == "sup":
            self.in_sup = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("style", "script", "head"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return
        if t == "sup":
            self.in_sup = False
        elif t in ("td", "th") and self.in_cell:
            self.in_cell = False
            txt = re.sub(r"\s+", " ", html_lib.unescape("".join(self.cur_cell))).strip()
            self.cur_row.append(txt)
        elif t == "tr" and self.in_row:
            self.in_row = False
            if any(c for c in self.cur_row):
                self.cur_table.append(self.cur_row)
        elif t == "table":
            if self.in_table == 1 and self.cur_table:
                self.tables.append(self.cur_table)
            if self.in_table > 0:
                self.in_table -= 1
        elif t in ("p", "h1", "h2", "h3", "h4") and self.in_p:
            self.in_p = False
            raw = html_lib.unescape("".join(self.cur_p)).replace("\xa0", " ")
            # Word HTML kaynak dosyasında 80 karakterde bir yapay \r\n satır kırılımı olur;
            # gerçek <br> etiketleri __BR__ işaretiyle korunur, yapay satır kırılımları boşluğa indirilir.
            raw = raw.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.split("__BR__")]
            txt = "\n".join(ln for ln in lines if ln).strip()
            if txt:
                self.paragraphs.append(txt)

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_cell:
            self.cur_cell.append(data)
        elif self.in_p:
            d = data.strip()
            if self.in_sup and d.isdigit() and 1 <= int(d) <= 99:
                self.cur_p.append(f"[FN:{d}]")
            else:
                self.cur_p.append(data)


def table_rows_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    ncols = max(len(r) for r in rows)
    norm = [r + [""] * (ncols - len(r)) for r in rows]
    header = "| " + " | ".join(c.replace("|", "\\|") for c in norm[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(ncols)) + " |"
    body = ["| " + " | ".join(c.replace("|", "\\|") for c in r) + " |" for r in norm[1:]]
    return "\n".join([header, sep, *body])


def parse_htm_to_step0(htm_path: Path, item: dict[str, Any]) -> dict[str, Any]:
    raw = htm_path.read_bytes()
    head_snip = raw[:1200].lower()
    enc = "cp1254" if (b"1254" in head_snip or b"iso-8859-9" in head_snip) else "utf-8"
    text_html = raw.decode(enc, errors="replace")

    parser = MevzuatHTMLParser()
    parser.feed(text_html)

    # Başlık + gövde paragrafları (tablo dışındaki metin)
    full_text = "\n\n".join(parser.paragraphs)
    # Tabloları Step 0 şemasına dönüştür
    tables_out: list[dict[str, Any]] = []
    for idx, trows in enumerate(parser.tables, start=1):
        md = table_rows_to_markdown(trows)
        flat_lower = " ".join(" ".join(r) for r in trows).lower()
        is_amend = (
            "değişiklik yapan" in flat_lower
            or "yayımlandığı resmî gazete" in flat_lower
            or "yayımlandığı resmi gazete" in flat_lower
        )
        tables_out.append(
            {
                "table_id": f"T{idx}",
                "page": 1,
                "row_count": len(trows),
                "col_count": max(len(r) for r in trows) if trows else 0,
                "is_amendment_table": is_amend,
                "markdown": md,
                "rows": trows,
            }
        )

    return {
        "norm_id": item["file_id"],
        "source_file": htm_path.name,
        "extraction_method": "html_word_parser",
        "stats": {
            "page_count": 1,
            "body_font_size": 12.0,
            "total_body_chars": len(full_text),
            "footnote_count": 0,
            "table_count": len(tables_out),
            "amendment_table_count": sum(1 for t in tables_out if t["is_amendment_table"]),
            "superscript_count": len(re.findall(r"\[FN:\d+\]", full_text)),
        },
        "body_text": full_text,
        "page_offsets": [{"page": 1, "start_char": 0, "end_char": len(full_text)}],
        "footnotes": [],
        "tables": tables_out,
        "pages": [
            {
                "page": 1,
                "body_text": full_text,
                "footnote_blocks": [],
                "tables": [t["table_id"] for t in tables_out],
                "superscript_count": len(re.findall(r"\[FN:\d+\]", full_text)),
            }
        ],
    }


def download_file(url: str, dest: Path) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = r.read()
    dest.write_bytes(data)
    return len(data)


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    PARSED_DIR.mkdir(parents=True, exist_ok=True)

    manifest: list[dict[str, Any]] = []
    for item in REGULATIONS_CATALOG:
        fid = item["file_id"]
        ext = item["format"]
        raw_path = RAW_DIR / f"{fid}.{ext}"
        if not raw_path.exists():
            nbytes = download_file(item["source_url"], raw_path)
        else:
            nbytes = raw_path.stat().st_size

        if ext == "pdf":
            parsed = process_pdf(raw_path)
            parsed["norm_id"] = fid
        else:
            parsed = parse_htm_to_step0(raw_path, item)

        out_path = PARSED_DIR / f"{fid}.json"
        out_path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")

        st = parsed["stats"]
        first_line = " ".join(parsed["body_text"].splitlines()[:4])[:120]
        entry = {
            **item,
            "raw_bytes": nbytes,
            **st,
            "first_lines": first_line,
        }
        manifest.append(entry)
        print(
            f"[OK] {fid:24} | {ext.upper():3} | p={st['page_count']:3} | "
            f"chars={st['total_body_chars']:7} | fn={st['footnote_count']:2} | "
            f"tbl={st['table_count']:2} | {first_line[:68]}",
            flush=True,
        )

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[R0 TAMAMLANDI] Toplam {len(manifest)} yönetmelik indirildi ve ayrıştırıldı.")


if __name__ == "__main__":
    main()
