"""Adım 0 – PDF Yapısal Ayrıştırma (16 Mevzuat PDF → Yapısal JSON).

Özellikler:
1. PDF başına dinamik baskın gövde puntosu tespiti (12pt kanunlar + 9pt 3238 desteği).
2. Vektörel ayırıcı çizgi (get_drawings), metinsel ayırıcı çizgi (–––––) ve
   küçük punto dipnot bloğu sinyallerini birleştirerek gövde/dipnot ayrımı.
3. Metne yapışan üst simge (superscript) dipnot numaralarını [FN:n] işaretçisine
   çevirerek bağlamı koruma (örn. KANUNU123 → KANUNU[FN:123], konulur.5 → konulur.[FN:5]).
4. PyMuPDF find_tables() ile vektörel tabloları tespit edip Markdown/satır-sütun
   yapısıyla ayrı saklama ve gövde metninde [TABLE:T{sayfa}_{idx}] yer tutucu bırakma.
5. Taranmış PDF'leri (metin yoğunluğu düşük) otomatik tespit edip yerel Windows
   WinRT Türkçe OCR ile metne dökme.
6. Her belge için kesintisiz body_text + sayfa karakter offset haritası (page_offsets)
   + yapısal dipnot listesi + tablo listesi üretme.
"""

from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path
from typing import Any

import pymupdf

from src.ocr_winrt import run_winrt_ocr_on_pdf

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT_DIR / "data" / "step0_parsed"

DASH_SEP_RE = re.compile(r"^[–—\-_]{5,}\s*")
FOOTNOTE_START_RE = re.compile(
    r"^\s*(?:\((\d+)\)|(\d{1,3})\s+(?:[a-zçğıöşü]\s*[-–]|(?:\d{1,2}/\d{1,2}/\d{4}|Bu\s|Anayasa|AYM|bkz|Söz|2/7/2018|10/3/2011|Ek\s|Mülga)))",
    re.IGNORECASE,
)
AMENDMENT_TABLE_KEYWORDS = (
    "değiştiren kanun",
    "iptal eden anayasa",
    "yürürlüğe giriş tarihi",
    "değişen veya iptal edilen maddeleri",
    "ek ve değişiklik getiren mevzuat",
)


def derive_norm_id(pdf_path: Path) -> str:
    """PDF dosya adından deterministik kısa norm kimliği üretir."""
    name = pdf_path.stem
    m = re.match(r"^(\d{3,4})\s+Sayılı", name, re.IGNORECASE)
    if m:
        return f"kanun_{m.group(1)}"
    if "cumhurbaşkanlığı kararnamesi" in name.lower():
        if "savunma sanayii" in name.lower():
            return "cbk_7"
        return "cbk_diger"
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug[:40]


def is_scanned_pdf(doc: pymupdf.Document) -> bool:
    """Sayfa başına ortalama karakter sayısı çok düşük ve görsel varsa taranmış kabul eder."""
    total_chars = sum(len(p.get_text().strip()) for p in doc)
    total_imgs = sum(len(p.get_images()) for p in doc)
    avg_chars = total_chars / max(1, len(doc))
    return avg_chars < 150 and total_imgs >= len(doc)


def detect_dominant_font_size(doc: pymupdf.Document) -> float:
    """Belgedeki karakter ağırlıklı en yaygın gövde font boyutunu bulur."""
    counter: collections.Counter[float] = collections.Counter()
    for page in doc:
        pdict = page.get_text("dict")
        for block in pdict["blocks"]:
            if block["type"] != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    txt = span["text"].strip()
                    if txt:
                        counter[round(span["size"], 1)] += len(txt)
    if not counter:
        return 12.0
    return counter.most_common(1)[0][0]


def rect_overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float], margin: float = 2.0) -> bool:
    """İki dikdörtgenin (x0, y0, x1, y1) çakışıp çakışmadığını kontrol eder."""
    return not (
        a[2] <= b[0] - margin
        or a[0] >= b[2] + margin
        or a[3] <= b[1] - margin
        or a[1] >= b[3] + margin
    )


def line_in_tables(
    line_bbox: tuple[float, float, float, float],
    table_bboxes: list[list[float]],
    margin: float = 1.0,
) -> bool:
    """Satır merkez noktasının herhangi bir tablo dikdörtgeni içinde kalıp kalmadığını kontrol eder."""
    cx = (line_bbox[0] + line_bbox[2]) / 2.0
    cy = (line_bbox[1] + line_bbox[3]) / 2.0
    return any(
        tb[0] - margin <= cx <= tb[2] + margin
        and tb[1] - margin <= cy <= tb[3] + margin
        for tb in table_bboxes
    )


def _line_starts_with_fn_marker(line: dict[str, Any], body_font_size: float) -> bool:
    """Satırın başında üst simge/küçük punto dipnot numarası veya dipnot başlangıcı olup olmadığını kontrol eder."""
    for s in line["spans"]:
        t = s["text"].strip()
        if not t:
            continue
        sz = round(s["size"], 1)
        is_sup = bool(s["flags"] & 1)
        if re.fullmatch(r"(?:\(\d{1,3}\)|\d{1,3})", t) and (is_sup or sz <= body_font_size - 2.5):
            return True
        return bool(FOOTNOTE_START_RE.match(t))
    return False


def format_table_markdown(rows: list[list[str]]) -> str:
    """Satır-sütun matrisini temiz Markdown tablosuna çevirir."""
    if not rows:
        return ""
    max_cols = max(len(r) for r in rows)
    clean_rows: list[list[str]] = []
    for r in rows:
        padded = [
            re.sub(r"\s+", " ", (cell or "")).strip().replace("|", "\\|")
            for cell in r
        ]
        while len(padded) < max_cols:
            padded.append("")
        clean_rows.append(padded)

    header = "| " + " | ".join(clean_rows[0]) + " |"
    sep = "| " + " | ".join(["---"] * max_cols) + " |"
    body = ["| " + " | ".join(r) + " |" for r in clean_rows[1:]]
    return "\n".join([header, sep] + body)


def is_amendment_table(rows: list[list[str]]) -> bool:
    """Tablonun kanun sonundaki değişiklik/yürürlük listesi olup olmadığını belirler."""
    sample = " ".join(
        (cell or "") for r in rows[:3] for cell in r
    ).lower()
    # Türkçe uyumlu küçültme: "İ".lower() 'i̇' (noktalı birleşik) üretir ve anahtar kelimeyle eşleşmez
    sample = sample.replace("İ", "i").replace("I", "ı").lower()
    return any(kw in sample for kw in AMENDMENT_TABLE_KEYWORDS)


_CONT_DATE_RE = re.compile(r"\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4}")


def propagate_amendment_continuations(tables: list[dict[str, Any]]) -> int:
    """Başlıksız devam sayfası tablolarını (önceki sayfadaki değişiklik listesinin devamı) işaretler.

    Kural: aynı sütun sayısı, bir önceki sayfadaki son tablo değişiklik listesi ve her satırın son sütunu
    tarih ise devam tablosudur. 657'deki 'yürürlükten kaldırılan mevzuat' listeleri başka düzendedir
    (kendi maddelerine ait olay değildir), bu yüzden bilerek işaretlenmez."""
    n = 0
    prev: dict[str, Any] | None = None
    for t in tables:
        rows = t.get("rows") or []
        if (
            not t.get("is_amendment_table")
            and prev is not None
            and prev.get("is_amendment_table")
            and t.get("page") == prev.get("page", -9) + 1
            and t.get("col_count") == prev.get("col_count")
            and rows
            and all(len(r) >= 3 and _CONT_DATE_RE.search(r[-1] or "") for r in rows)
        ):
            t["is_amendment_table"] = True
            t["is_amendment_continuation"] = True
            n += 1
        prev = t
    return n


def extract_page_tables(page: pymupdf.Page, page_num: int) -> list[dict[str, Any]]:
    """PyMuPDF find_tables() ile gerçek vektörel tabloları (en az 1x2) çıkarır."""
    tables_out: list[dict[str, Any]] = []
    try:
        found = page.find_tables()
    except Exception:
        return tables_out

    for idx, tbl in enumerate(found.tables, start=1):
        rows = tbl.extract()
        if not rows:
            continue
        max_cols = max(len(r) for r in rows)
        if max_cols < 2:
            continue
        # Tek satırlı (1x2+) tablolar için en az 2, çok satırlı tablolar için en az 4 dolu hücre ara
        non_empty_cells = sum(
            1 for r in rows for c in r if c and c.strip()
        )
        min_cells = 2 if len(rows) == 1 else 4
        if non_empty_cells < min_cells:
            continue

        clean_rows = [
            [re.sub(r"\s+", " ", (c or "")).strip() for c in r]
            for r in rows
        ]
        # İlk sayfadaki künye kutusu (Kanun Numarası / Kabul Tarihi / Yayımlandığı ...) bir veri tablosu değil;
        # Adım 1 numarayı ve tarihleri gövde metninden okur, bu yüzden tablo yerine metin olarak kalmalı.
        if page_num == 1 and any(
            re.match(r"(?:Kanun(?:un)?|Kararname)\s+Numarası|Kabul\s+Tarihi", (r[0] if r else ""), re.IGNORECASE)
            for r in clean_rows
        ):
            continue
        bbox = [round(v, 2) for v in tbl.bbox]
        tables_out.append(
            {
                "table_id": f"T{page_num}_{idx}",
                "page": page_num,
                "bbox": bbox,
                "row_count": len(clean_rows),
                "col_count": max_cols,
                "is_amendment_table": is_amendment_table(clean_rows),
                "rows": clean_rows,
                "markdown": format_table_markdown(clean_rows),
            }
        )
    return tables_out


def find_footnote_hlines(
    page: pymupdf.Page, table_bboxes: list[list[float]]
) -> tuple[list[float], list[float]]:
    """Sayfadaki tablo dışı yatay vektör çizgilerini döndürür.

    Returns:
        (short_fn_lines, wide_divider_lines):
        - short_fn_lines: Standart mevzuat.gov.tr dipnot ayırıcı çizgileri (x0<150, width 40..300)
        - wide_divider_lines: 3238 gibi eski şablonlarda dipnot bloğunu kapatan tam genişlik çizgiler (width > 350)
    """
    short_lines: list[float] = []
    wide_lines: list[float] = []
    for d in page.get_drawings():
        r = d["rect"]
        if r.height > 3.5 or r.width < 40:
            continue
        # Tablo içi çizgileri hariç tut
        line_box = (r.x0, r.y0, r.x1, r.y1)
        if any(rect_overlaps(line_box, tuple(tb), margin=4.0) for tb in table_bboxes):
            continue
        if 90 <= r.width <= 220 and r.x0 <= 85:
            short_lines.append(r.y0)
        elif r.width > 350:
            wide_lines.append(r.y0)
    return sorted(set(round(y, 1) for y in short_lines)), sorted(
        set(round(y, 1) for y in wide_lines)
    )



def split_increasing_numbers(digits: str) -> list[int] | None:
    """Bitişik yazılmış dipnot numaralarını (örn. '212223', '111314', '8910') artan 1-3 haneli sayılara böler.

    En az boşluklu (ardışığa en yakın) bölme seçilir; belirsizlikte bölme yapılmaz (None)."""
    n = len(digits)
    best: dict[int, tuple[int, list[int]]] = {}

    def solve(i: int, prev: int) -> tuple[int, list[int]] | None:
        if i == n:
            return (0, [])
        key = i * 1000 + prev
        if key in best:
            return best[key]
        res: tuple[int, list[int]] | None = None
        for ln in (1, 2, 3):
            if i + ln > n or (ln > 1 and digits[i] == "0"):
                continue
            val = int(digits[i : i + ln])
            if val <= prev or val > 400:
                continue
            sub = solve(i + ln, val)
            if sub is None:
                continue
            gap = (val - prev - 1) if prev else 0
            cand = (sub[0] + gap, [val] + sub[1])
            if res is None or cand[0] < res[0]:
                res = cand
        best[key] = res  # type: ignore[assignment]
        return res

    out = solve(0, 0)
    if out is None or len(out[1]) < 2 or out[0] > 3:
        return None
    return out[1]


def render_line_with_superscripts(
    line: dict[str, Any], body_font_size: float, in_footnote: bool
) -> tuple[str, int]:
    """Bir satırdaki span'ları birleştirirken üst simge dipnot numaralarını [FN:x] yapar."""
    parts: list[str] = []
    sup_count = 0
    sup_threshold = body_font_size - 2.0  # 12pt -> <=10pt (actual 8pt), 9pt -> <=7pt (actual 6-6.5pt)

    for span in line["spans"]:
        raw = span["text"]
        if not raw:
            continue
        sz = round(span["size"], 1)
        flags = span["flags"]
        stripped = raw.strip()

        is_sup_flag = bool(flags & 1)
        is_small = sz <= sup_threshold
        is_fn_token = bool(re.fullmatch(r"(?:\(\d{1,3}\)|\d{1,3})", stripped))

        if (
            not in_footnote
            and stripped
            and is_fn_token
            and (is_sup_flag or is_small)
        ):
            # Örneğin 657 sayfa 1'de '123' tek span olarak gelirse olduğu gibi koru,
            # parantezli '(1)' ise parantezleri soy
            fn_label = stripped.strip("()")
            parts.append(f"[FN:{fn_label}]")
            sup_count += 1
        elif (
            not in_footnote
            and re.fullmatch(r"\d{4,9}", stripped)
            and (is_sup_flag or is_small)
            and split_increasing_numbers(stripped)
        ):
            # '798081' gibi bitişik üst simge dipnot numaraları tek tek [FN:n] olur
            for num in split_increasing_numbers(stripped) or []:
                parts.append(f"[FN:{num}]")
                sup_count += 1
        elif in_footnote and stripped and is_fn_token and (is_sup_flag or sz <= body_font_size - 2.5):
            # Dipnot içindeki baştaki dipnot numarası (ör. 6.5pt '1') -> okunaklı '[1] '
            fn_label = stripped.strip("()")
            parts.append(f"[{fn_label}] ")
        else:
            parts.append(raw)

    text = "".join(parts)
    # Çoklu boşlukları normalize et ama satır içi düzeni bozma
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text, sup_count


def detect_left_margin(doc: pymupdf.Document) -> float:
    """Belgedeki gövde satırlarının baskın sol marj (x0) koordinatını bulur."""
    xs: collections.Counter[float] = collections.Counter()
    for page in doc[: min(20, len(doc))]:
        for block in page.get_text("dict")["blocks"]:
            if block["type"] != 0:
                continue
            for line in block["lines"]:
                txt = "".join(s["text"] for s in line["spans"]).strip()
                if txt:
                    x0 = round(line["bbox"][0], 0)
                    if 40.0 <= x0 <= 95.0:
                        xs[x0] += 1
    if not xs:
        return 71.0
    return xs.most_common(1)[0][0]


def extract_digital_pdf(
    doc: pymupdf.Document, body_font_size: float
) -> tuple[list[dict[str, Any]], int]:
    """Metin tabanlı mevzuat PDF'lerini sayfa sayfa gövde, dipnot ve tablolara ayırır."""
    pages_out: list[dict[str, Any]] = []
    total_sups = 0
    is_compact_template = body_font_size <= 9.5  # 3238 tarzı 9pt şablon
    left_margin = detect_left_margin(doc)
    indent_threshold = left_margin + 12.0  # 71 -> 83 (3238: 85/99, diğer 14 kanun: 106)

    # 3238'de dipnot bir sayfanın sonunda açık kalıp sonraki sayfanın başında devam edebiliyor
    carry_over_footnote = False
    prev_page_had_fn = False

    for page_idx, page in enumerate(doc, start=1):
        tables = extract_page_tables(page, page_idx)
        table_bboxes = [t["bbox"] for t in tables]
        short_hlines, wide_hlines = find_footnote_hlines(page, table_bboxes)

        pdict = page.get_text("dict")

        # Standart 12pt şablonda sayfadaki dipnot ayırıcı Y eşiği:
        # Öncelik sol-hizalı kısa çizgi; yoksa altında yalnızca dipnot puntosunda satır bulunan wide_hline
        fn_line_y: float | None = None
        if not is_compact_template:
            if short_hlines:
                fn_line_y = short_hlines[-1]
            elif wide_hlines:
                non_table_lines = [
                    line
                    for b in pdict["blocks"]
                    if b["type"] == 0
                    for line in b["lines"]
                    if not line_in_tables(line["bbox"], table_bboxes)
                ]
                for wy in wide_hlines:
                    below_sizes = [
                        round(s["size"], 1)
                        for line in non_table_lines
                        if line["bbox"][1] >= wy - 2.0
                        for s in line["spans"]
                        if s["text"].strip()
                    ]
                    if below_sizes and max(below_sizes) <= body_font_size - 0.5:
                        fn_line_y = wy
                        break

        # Gövde satırlarını (y0, x0, is_new_para, text) olarak topla
        body_lines: list[tuple[float, float, bool, str]] = []
        footnote_lines: list[str] = []
        page_sups = 0

        for tbl in tables:
            body_lines.append((tbl["bbox"][1], left_margin, True, f"[TABLE:{tbl['table_id']}]"))

        # Metin bloklarını Y koordinatına göre sırala
        text_blocks = [b for b in pdict["blocks"] if b["type"] == 0]
        text_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))

        in_compact_fn = carry_over_footnote if is_compact_template else False
        in_fallback_fn = False

        for block in text_blocks:
            # Blok satırlarını tek tek işle (tablo çakışması ve dipnot ayrımı satır düzeyinde)
            if not is_compact_template:
                block_fn_lines: list[str] = []
                for line in block["lines"]:
                    if line_in_tables(line["bbox"], table_bboxes):
                        continue
                    line_sizes = [
                        round(s["size"], 1)
                        for s in line["spans"]
                        if s["text"].strip()
                    ]
                    if not line_sizes:
                        continue
                    line_max_sz = max(line_sizes)
                    ly0 = line["bbox"][1]

                    # 14 standart 12pt kanun:
                    # 1) Vektörel dipnot çizgisinin altındaysa ve gövde puntosunda değilse (<= body - 0.5) kesin dipnot
                    # 2) Çizgi yoksa bile sayfanın alt kısmında (y0 > 380), tablo üstünde değil ve dipnot bağlamındaysa (<= body - 0.8) dipnot
                    is_fn_line = False
                    if (
                        fn_line_y is not None
                        and ly0 >= fn_line_y - 2.0
                        and line_max_sz <= body_font_size - 0.5
                    ):
                        is_fn_line = True
                    elif (
                        fn_line_y is None
                        and ly0 > 380.0
                        and line_max_sz <= body_font_size - 0.8
                        and not any(tb[1] > ly0 for tb in table_bboxes)
                        and (
                            in_fallback_fn
                            or prev_page_had_fn
                            or _line_starts_with_fn_marker(line, body_font_size)
                        )
                    ):
                        is_fn_line = True

                    in_fallback_fn = is_fn_line

                    txt, sc = render_line_with_superscripts(
                        line, body_font_size, in_footnote=is_fn_line
                    )
                    page_sups += sc
                    if not txt:
                        continue
                    if is_fn_line:
                        block_fn_lines.append(txt)
                    else:
                        lx0 = line["bbox"][0]
                        is_indented = lx0 >= indent_threshold
                        body_lines.append((ly0, lx0, is_indented, txt))

                if block_fn_lines:
                    footnote_lines.append("\n".join(block_fn_lines))
            else:
                # 3238 kompakt 9pt şablon: satır bazlı dipnot durum makinesi
                for line in block["lines"]:
                    if line_in_tables(line["bbox"], table_bboxes):
                        continue
                    ly0 = line["bbox"][1]
                    lx0 = line["bbox"][0]
                    raw_line_text = "".join(s["text"] for s in line["spans"]).strip()
                    if not raw_line_text:
                        continue

                    if in_compact_fn:
                        if re.match(
                            r"^(?:Madde\s+\d|Ek\s+Madde|Geçici\s+Madde|Savunma\s+Sanayii\s+İcra|[a-zçğıöşü]\)\s)",
                            raw_line_text,
                            re.IGNORECASE,
                        ):
                            in_compact_fn = False

                    if DASH_SEP_RE.match(raw_line_text):
                        cleaned_after_dash = DASH_SEP_RE.sub("", raw_line_text).strip()
                        # Sütunlu tablo alt çizgilerini (ör. "____   ____") dipnot ayırıcı sanma
                        is_multi_col_rule = bool(
                            cleaned_after_dash
                            and re.fullmatch(r"[–—\-_\s]+", cleaned_after_dash)
                        )
                        if not is_multi_col_rule:
                            in_compact_fn = True
                            if cleaned_after_dash:
                                footnote_lines.append(cleaned_after_dash)
                            continue

                    line_sizes = [
                        round(s["size"], 1) for s in line["spans"] if s["text"].strip()
                    ]
                    if (
                        not in_compact_fn
                        and line_sizes
                        and max(line_sizes) <= 8.0
                        and re.match(r"^\(\d+\)\s+\d{1,2}/\d{1,2}/\d{4}", raw_line_text)
                    ):
                        in_compact_fn = True

                    txt, sc = render_line_with_superscripts(
                        line, body_font_size, in_footnote=in_compact_fn
                    )
                    page_sups += sc
                    if not txt:
                        continue

                    if in_compact_fn:
                        footnote_lines.append(txt)
                        if any(0 <= (wy - line["bbox"][3]) <= 22.0 for wy in wide_hlines):
                            in_compact_fn = False
                    else:
                        is_indented = lx0 >= indent_threshold
                        body_lines.append((ly0, lx0, is_indented, txt))

        carry_over_footnote = in_compact_fn if is_compact_template else False
        prev_page_had_fn = bool(footnote_lines)

        # Gövde satırlarını dikey sıraya koy ve x0 girintisine göre paragrafları (\n\n) koru
        body_lines.sort(key=lambda x: (x[0], x[1]))
        starts_new_para = bool(body_lines and body_lines[0][2])
        reconstructed: list[str] = []
        prev_y0: float | None = None
        for ly0, lx0, is_new_para, txt in body_lines:
            if not reconstructed:
                reconstructed.append(txt)
            else:
                # Girintili satır veya büyük dikey boşluk (>= body*2.1) yeni paragraf başlatır
                # Künye bloklarında ':' aynı y0'daysa boşlukla birleştir
                same_visual_line = prev_y0 is not None and abs(ly0 - prev_y0) <= 2.5
                if same_visual_line:
                    reconstructed.append(" " + txt)
                elif is_new_para or (prev_y0 is not None and (ly0 - prev_y0) >= body_font_size * 2.3):
                    reconstructed.append("\n\n" + txt)
                else:
                    reconstructed.append("\n" + txt)
            prev_y0 = ly0

        page_body = "".join(reconstructed)

        total_sups += page_sups
        pages_out.append(
            {
                "page": page_idx,
                "body_text": page_body,
                "starts_new_paragraph": starts_new_para,
                "footnote_blocks": footnote_lines,
                "tables": [t["table_id"] for t in tables],
                "table_objects": tables,
                "superscript_count": page_sups,
            }
        )

    return pages_out, total_sups


def parse_structured_footnotes(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sayfalardaki ham dipnot satırlarını numaralı yapısal dipnot listesine dönüştürür."""
    footnotes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    last_page = 0

    fn_entry_re = re.compile(r"^(?:\[(\d{1,3})\]|\((\d{1,3})\))\s*(.*)$")
    bare_fn_re = re.compile(r"^(\d{1,3})\s+((?:\d{1,2}/\d{1,2}/\d{4}|Bu\s|Anayasa|AYM).*)$")

    for p in pages:
        pnum = p["page"]
        for block in p.get("footnote_blocks", []):
            for raw_line in block.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                # Aynı satırda birden fazla dipnot başlamış olabilir mi? (örn. 3238: '... (2) 15/8/2017...')
                # Önce satır başı kontrolü
                m = fn_entry_re.match(line)
                if m is None and current is not None and str(current.get("label", "")).isdigit():
                    # Köşeli/parantezsiz düz rakamla başlayan dipnot (örn. 657 s.28: '104 2/7/2018 tarihli...'):
                    # yalnızca bir önceki etiketin hemen devamı ise ve tarih/atıf ile başlıyorsa yeni dipnot say
                    mb = bare_fn_re.match(line)
                    if mb and int(mb.group(1)) == int(current["label"]) + 1:
                        m = mb
                if m:
                    label = m.group(1) or (m.group(2) if m.re is fn_entry_re else None)
                    rest = m.group(3).strip() if m.re is fn_entry_re else m.group(2).strip()
                    if current is not None:
                        footnotes.append(current)
                    current = {
                        "id": f"FN_{len(footnotes) + 1}",
                        "label": label,
                        "page": pnum,
                        "text": rest,
                    }
                    last_page = pnum
                else:
                    # Ardışık olmayan sayfalardaki etiketsiz satırları önceki dipnota yapıştırma
                    if current is None or pnum > last_page + 1:
                        if current is not None:
                            footnotes.append(current)
                        current = {
                            "id": f"FN_{len(footnotes) + 1}",
                            "label": "?",
                            "page": pnum,
                            "text": line,
                        }
                        last_page = pnum
                    else:
                        current["text"] = (current["text"] + " " + line).strip()
                        last_page = pnum

    if current is not None:
        footnotes.append(current)
    return footnotes


def assemble_document(
    pdf_path: Path,
    norm_id: str,
    extraction_method: str,
    body_font_size: float | None,
    pages: list[dict[str, Any]],
    total_sups: int,
) -> dict[str, Any]:
    """Sayfa çıktılarını kesintisiz body_text + page_offsets + footnotes + tables olarak toplar."""
    body_parts: list[str] = []
    page_offsets: list[dict[str, int]] = []
    all_tables: list[dict[str, Any]] = []
    cursor = 0

    clean_pages: list[dict[str, Any]] = []
    for p in pages:
        text = p["body_text"].strip()
        if body_parts and text:
            # Yeni sayfa girintili (yeni paragraf) veya tablo/madde başıyla başlıyorsa \n\n;
            # aksi halde cümlenin/paragrafın devamıdır (\n veya boşluk).
            prev_text = body_parts[-1]
            starts_para = bool(p.get("starts_new_paragraph", False))
            if starts_para or text.startswith(
                ("[TABLE:", "Madde ", "MADDE ", "Ek ", "Geçici ", "BÖLÜM", "KISIM")
            ):
                sep = "\n\n"
            elif prev_text and prev_text[-1] not in ".!?:;)]":
                sep = " "
            else:
                sep = "\n"
            body_parts.append(sep)
            cursor += len(sep)

        start = cursor
        body_parts.append(text)
        cursor += len(text)
        end = cursor

        page_offsets.append(
            {"page": p["page"], "start_char": start, "end_char": end}
        )

        tbl_objs = p.get("table_objects", [])
        all_tables.extend(tbl_objs)

        clean_pages.append(
            {
                "page": p["page"],
                "body_text": text,
                "footnote_blocks": p.get("footnote_blocks", []),
                "tables": p.get("tables", []),
                "superscript_count": p.get("superscript_count", 0),
            }
        )

    full_body = "".join(body_parts)
    footnotes = parse_structured_footnotes(clean_pages)
    propagate_amendment_continuations(all_tables)
    amendment_table_count = sum(1 for t in all_tables if t.get("is_amendment_table"))

    return {
        "norm_id": norm_id,
        "source_file": pdf_path.name,
        "extraction_method": extraction_method,
        "stats": {
            "page_count": len(clean_pages),
            "body_font_size": body_font_size,
            "total_body_chars": len(full_body),
            "footnote_count": len(footnotes),
            "table_count": len(all_tables),
            "amendment_table_count": amendment_table_count,
            "superscript_count": total_sups,
        },
        "body_text": full_body,
        "page_offsets": page_offsets,
        "footnotes": footnotes,
        "tables": all_tables,
        "pages": clean_pages,
    }


def process_pdf(pdf_path: Path) -> dict[str, Any]:
    """Tek bir PDF dosyasını yapısal olarak ayrıştırır."""
    norm_id = derive_norm_id(pdf_path)
    doc = pymupdf.open(str(pdf_path))
    try:
        if is_scanned_pdf(doc):
            doc.close()
            pages = run_winrt_ocr_on_pdf(pdf_path, dpi=350, lang="tr")
            return assemble_document(
                pdf_path=pdf_path,
                norm_id=norm_id,
                extraction_method="winrt_ocr_tr",
                body_font_size=None,
                pages=pages,
                total_sups=0,
            )

        body_font_size = detect_dominant_font_size(doc)
        pages, total_sups = extract_digital_pdf(doc, body_font_size)
        return assemble_document(
            pdf_path=pdf_path,
            norm_id=norm_id,
            extraction_method="pymupdf_structural",
            body_font_size=body_font_size,
            pages=pages,
            total_sups=total_sups,
        )
    finally:
        if not doc.is_closed:
            doc.close()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pdf_files = sorted(ROOT_DIR.glob("*.pdf"))
    if not pdf_files:
        print("Hata: Kök dizinde PDF bulunamadı.", file=sys.stderr)
        sys.exit(1)

    summary: list[dict[str, Any]] = []
    for pdf_path in pdf_files:
        result = process_pdf(pdf_path)
        out_path = OUT_DIR / f"{result['norm_id']}.json"
        out_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = result["stats"]
        summary.append(
            {
                "norm_id": result["norm_id"],
                "source_file": result["source_file"],
                "extraction_method": result["extraction_method"],
                **st,
            }
        )
        print(
            f"[OK] {result['norm_id']:12} | method={result['extraction_method']:18} "
            f"| pages={st['page_count']:3} | body_chars={st['total_body_chars']:7} "
            f"| fn={st['footnote_count']:4} | sup={st['superscript_count']:4} "
            f"| tbl={st['table_count']:2} (amend={st['amendment_table_count']:2})"
        )

    summary_path = OUT_DIR / "_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nToplam {len(summary)} PDF işlendi -> {OUT_DIR}")


if __name__ == "__main__":
    main()
