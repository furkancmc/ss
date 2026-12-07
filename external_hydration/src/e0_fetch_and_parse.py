"""Adım E0 – Dış Mevzuat Resmi PDF İndirme (mevzuat.gov.tr) ve Yapısal Ayrıştırma.

16 ana mevzuattan (Adım 4B) belirli bir maddeye seken dış stub atıflarının
(Hop-1) listesini çıkarır; her dış mevzuat için `mevzuat.gov.tr` herkese açık
resmî PDF adresini dener, `external_hydration/pdfs/` altına indirir ve
mevcut `src/step0_extract.py` yapısal ayrıştırıcısından geçirir.

Bu modüldeki `fetch_and_parse_norm_ids(...)` fonksiyonu Hop-2 ve Hop-3
genişlemesinde de tekrar kullanılır.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pymupdf

from src.step0_extract import (
    assemble_document,
    detect_dominant_font_size,
    detect_left_margin,
    extract_page_tables,
    find_footnote_hlines,
    is_scanned_pdf,
    rect_overlaps,
    render_line_with_superscripts,
    DASH_SEP_RE,
)
from src.ocr_winrt import run_winrt_ocr_on_pdf

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
EXT_DIR = ROOT_DIR / "external_hydration"
PDF_DIR = EXT_DIR / "pdfs"
DATA_DIR = EXT_DIR / "data"
PARSED_DIR = DATA_DIR / "step_e0_parsed"
DOWNLOAD_INDEX_PATH = DATA_DIR / "download_index.json"
HOP1_TARGETS_PATH = DATA_DIR / "hop1_targets.json"
STEP4B_DIR = ROOT_DIR / "data" / "step4b_citations"

MADDE_TAGS = {"MADDE", "EK_MADDE", "GECICI_MADDE", "EK_GECICI_MADDE", "MUKERRER_MADDE"}


def norm_id_to_file_id(norm_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", norm_id.lower()).strip("_")


def candidate_urls_for_norm(norm_id: str) -> list[str]:
    """mevzuat.gov.tr statik resmî PDF adres adaylarını öncelik sırasıyla döndürür."""
    parts = norm_id.split(":")
    if len(parts) < 2:
        return []
    tur, no = parts[0].upper(), parts[1]
    base = "https://www.mevzuat.gov.tr/MevzuatMetin"
    if tur == "ANAYASA":
        return [f"{base}/1.5.2709.pdf"]
    if tur == "KANUN":
        # En güncel tertip önce: 5. Tertip (1961+) -> 4. Tertip (1960-61: 193, 211, 213) -> 3. Tertip (1920-60)
        return [f"{base}/1.5.{no}.pdf", f"{base}/1.4.{no}.pdf", f"{base}/1.3.{no}.pdf"]
    if tur == "KHK":
        return [f"{base}/4.5.{no}.pdf"]
    if tur == "CBK":
        return [f"{base}/19.5.{no}.pdf"]
    return []


def collect_hop1_targets() -> dict[str, list[str]]:
    """Adım 4B çıktılarından belirli bir dış maddeye seken tüm Hop-1 hedeflerini toplar.

    Returns:
        {external_norm_id: sorted([canonical_madde_id, ...])}
    """
    by_norm: dict[str, set[str]] = {}
    for p in sorted(STEP4B_DIR.glob("*.json")):
        if p.name.startswith("_"):
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for c in d.get("citations", []):
            if not c.get("target_is_stub"):
                continue
            tid = c.get("target_id", "")
            parts = tid.split(":")
            if len(parts) >= 4 and parts[2] in MADDE_TAGS:
                norm_id = f"{parts[0]}:{parts[1]}"
                madde_id = ":".join(parts[:4])
                by_norm.setdefault(norm_id, set()).add(madde_id)
    return {k: sorted(v) for k, v in sorted(by_norm.items())}


def download_norm_pdf(norm_id: str, delay_sec: float = 0.08) -> dict[str, Any]:
    """Tek bir dış normun resmî PDF'ini mevzuat.gov.tr'den indirir (HEAD kontrolü + GET)."""
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    fid = norm_id_to_file_id(norm_id)
    pdf_path = PDF_DIR / f"{fid}.pdf"

    if pdf_path.exists() and pdf_path.stat().st_size > 1000:
        return {
            "norm_id": norm_id,
            "file_id": fid,
            "status": "downloaded",
            "pdf_path": str(pdf_path),
            "size_bytes": pdf_path.stat().st_size,
            "source_url": None,
        }

    headers = {"User-Agent": "Mozilla/5.0"}
    for url in candidate_urls_for_norm(norm_id):
        try:
            head_req = urllib.request.Request(url, method="HEAD", headers=headers)
            with urllib.request.urlopen(head_req, timeout=8) as hresp:
                ctype = (hresp.headers.get("Content-Type") or "").lower()
                if hresp.status != 200 or "pdf" not in ctype:
                    time.sleep(delay_sec)
                    continue
            get_req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(get_req, timeout=20) as resp:
                data = resp.read()
                if data.startswith(b"%PDF") and len(data) > 1000:
                    pdf_path.write_bytes(data)
                    time.sleep(delay_sec)
                    return {
                        "norm_id": norm_id,
                        "file_id": fid,
                        "status": "downloaded",
                        "pdf_path": str(pdf_path),
                        "size_bytes": len(data),
                        "source_url": url,
                    }
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(delay_sec)

    return {
        "norm_id": norm_id,
        "file_id": fid,
        "status": "unavailable_online",
        "pdf_path": None,
        "size_bytes": 0,
        "source_url": None,
    }


def extract_digital_pdf_fast(
    doc: pymupdf.Document, body_font_size: float
) -> tuple[list[dict[str, Any]], int]:
    """step0_extract ile birebir aynı yapısal ayrıştırma; tablo taramasını sadece çizgili sayfalarda çalıştırır."""
    pages_out: list[dict[str, Any]] = []
    total_sups = 0
    is_compact_template = body_font_size <= 9.5
    left_margin = detect_left_margin(doc)
    indent_threshold = left_margin + 12.0
    carry_over_footnote = False

    for page_idx, page in enumerate(doc, start=1):
        # Hız optimizasyonu: sadece 4+ dikey/kutu vektör çizgisi olan sayfalarda find_tables() çağır
        drawings = page.get_drawings()
        v_or_box = sum(1 for dr in drawings if dr["rect"].height > 5.0)
        tables = extract_page_tables(page, page_idx) if v_or_box >= 4 else []
        table_bboxes = [t["bbox"] for t in tables]
        short_hlines, wide_hlines = find_footnote_hlines(page, table_bboxes)
        fn_line_y = short_hlines[-1] if (short_hlines and not is_compact_template) else None

        pdict = page.get_text("dict")
        body_lines: list[tuple[float, float, bool, str]] = []
        footnote_lines: list[str] = []
        page_sups = 0

        for tbl in tables:
            body_lines.append((tbl["bbox"][1], left_margin, True, f"[TABLE:{tbl['table_id']}]"))

        text_blocks = [b for b in pdict["blocks"] if b["type"] == 0]
        text_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        in_compact_fn = carry_over_footnote if is_compact_template else False

        for block in text_blocks:
            bb = block["bbox"]
            if any(rect_overlaps(bb, tuple(tb), margin=1.0) for tb in table_bboxes):
                continue
            block_sizes = [
                round(s["size"], 1)
                for l in block["lines"]
                for s in l["spans"]
                if s["text"].strip()
            ]
            if not block_sizes:
                continue
            block_max_sz = max(block_sizes)

            if not is_compact_template:
                is_fn_block = False
                if (
                    fn_line_y is not None
                    and bb[1] >= fn_line_y - 2.0
                    and block_max_sz <= body_font_size - 0.5
                ):
                    is_fn_block = True
                elif bb[1] > 380.0 and block_max_sz <= body_font_size - 0.8:
                    is_fn_block = True

                block_fn_lines: list[str] = []
                for line in block["lines"]:
                    txt, sc = render_line_with_superscripts(
                        line, body_font_size, in_footnote=is_fn_block
                    )
                    page_sups += sc
                    if not txt:
                        continue
                    if is_fn_block:
                        block_fn_lines.append(txt)
                    else:
                        lx0 = line["bbox"][0]
                        ly0 = line["bbox"][1]
                        body_lines.append((ly0, lx0, lx0 >= indent_threshold, txt))
                if is_fn_block and block_fn_lines:
                    footnote_lines.append("\n".join(block_fn_lines))
            else:
                for line in block["lines"]:
                    ly0 = line["bbox"][1]
                    lx0 = line["bbox"][0]
                    raw_line_text = "".join(s["text"] for s in line["spans"]).strip()
                    if not raw_line_text:
                        continue
                    if in_compact_fn and re.match(
                        r"^(?:Madde\s+\d|Ek\s+Madde|Geçici\s+Madde|[a-zçğıöşü]\)\s)",
                        raw_line_text,
                        re.IGNORECASE,
                    ):
                        in_compact_fn = False
                    if DASH_SEP_RE.match(raw_line_text):
                        in_compact_fn = True
                        after = DASH_SEP_RE.sub("", raw_line_text).strip()
                        if after:
                            footnote_lines.append(after)
                        continue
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
                        body_lines.append((ly0, lx0, lx0 >= indent_threshold, txt))

        carry_over_footnote = in_compact_fn if is_compact_template else False

        body_lines.sort(key=lambda x: (x[0], x[1]))
        starts_new_para = bool(body_lines and body_lines[0][2])
        reconstructed: list[str] = []
        prev_y0: float | None = None
        for ly0, lx0, is_new_para, txt in body_lines:
            if not reconstructed:
                reconstructed.append(txt)
            else:
                same_visual = prev_y0 is not None and abs(ly0 - prev_y0) <= 2.5
                if same_visual:
                    reconstructed.append(" " + txt)
                elif is_new_para or (prev_y0 is not None and (ly0 - prev_y0) >= body_font_size * 2.3):
                    reconstructed.append("\n\n" + txt)
                else:
                    reconstructed.append("\n" + txt)
            prev_y0 = ly0

        total_sups += page_sups
        pages_out.append(
            {
                "page": page_idx,
                "body_text": "".join(reconstructed),
                "starts_new_paragraph": starts_new_para,
                "footnote_blocks": footnote_lines,
                "tables": [t["table_id"] for t in tables],
                "table_objects": tables,
                "superscript_count": page_sups,
            }
        )
    return pages_out, total_sups


def parse_external_pdf(pdf_path: Path, file_id: str, norm_id: str, source_url: str | None) -> dict[str, Any]:
    """Tek bir indirilen dış mevzuat PDF'ini Step 0 biçiminde yapısal ayrıştırır."""
    doc = pymupdf.open(str(pdf_path))
    try:
        if is_scanned_pdf(doc):
            if len(doc) > 10:
                raise RuntimeError(f"Taranmış dış PDF çok büyük ({len(doc)} sayfa), OCR atlandı")
            doc.close()
            pages = run_winrt_ocr_on_pdf(pdf_path, dpi=300, lang="tr")
            out = assemble_document(pdf_path, file_id, "winrt_ocr_tr", None, pages, 0)
        else:
            body_sz = detect_dominant_font_size(doc)
            pages, sups = extract_digital_pdf_fast(doc, body_sz)
            out = assemble_document(pdf_path, file_id, "pymupdf_structural", body_sz, pages, sups)
        out["canonical_norm_id"] = norm_id
        out["source_url"] = source_url
        return out
    finally:
        if not doc.is_closed:
            doc.close()


def fetch_and_parse_norm_ids(norm_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Verilen dış norm ID listesini (önbelleği kullanarak) indirir ve Step E0 olarak ayrıştırır."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PARSED_DIR.mkdir(parents=True, exist_ok=True)

    index: dict[str, dict[str, Any]] = (
        json.loads(DOWNLOAD_INDEX_PATH.read_text(encoding="utf-8"))
        if DOWNLOAD_INDEX_PATH.exists()
        else {}
    )

    ok_cnt = 0
    unavail_cnt = 0
    err_cnt = 0

    for i, nid in enumerate(sorted(set(norm_ids)), start=1):
        fid = norm_id_to_file_id(nid)
        parsed_path = PARSED_DIR / f"{fid}.json"

        # Daha önce ayrıştırıldıysa atla
        if nid in index and index[nid].get("parsed") and parsed_path.exists():
            ok_cnt += 1
            continue
        # Daha önce erişilemez olarak işaretlendiyse tekrar sorma
        if nid in index and index[nid].get("status") == "unavailable_online":
            unavail_cnt += 1
            continue

        dl = download_norm_pdf(nid)
        if dl["status"] != "downloaded" or not dl["pdf_path"]:
            index[nid] = {**dl, "parsed": False}
            unavail_cnt += 1
            print(f"  [{i:3}/{len(norm_ids)}] [YOK] {nid:14} (mevzuat.gov.tr'de PDF bulunamadı)", flush=True)
        else:
            try:
                parsed = parse_external_pdf(Path(dl["pdf_path"]), fid, nid, dl.get("source_url"))
                parsed_path.write_text(
                    json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                st = parsed["stats"]
                index[nid] = {
                    **dl,
                    "parsed": True,
                    "page_count": st["page_count"],
                    "body_chars": st["total_body_chars"],
                    "footnote_count": st["footnote_count"],
                }
                ok_cnt += 1
                print(
                    f"  [{i:3}/{len(norm_ids)}] [OK ] {nid:14} | p={st['page_count']:3} "
                    f"| chars={st['total_body_chars']:7} | fn={st['footnote_count']:3}",
                    flush=True,
                )
            except Exception as exc:
                index[nid] = {**dl, "parsed": False, "error": str(exc)[:200]}
                err_cnt += 1
                print(f"  [{i:3}/{len(norm_ids)}] [ERR] {nid:14} | {exc}", flush=True)

        # Her 10 belgede bir indeksi kaydet (kesintiye dayanıklı)
        if i % 10 == 0:
            DOWNLOAD_INDEX_PATH.write_text(
                json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    DOWNLOAD_INDEX_PATH.write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n[E0 ÖZET] İstenen={len(norm_ids)} | İndirildi+Ayrıştırıldı={ok_cnt} | Sitede Yok={unavail_cnt} | Hata={err_cnt}")
    return index


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    hop1_targets = collect_hop1_targets()
    total_m = sum(len(v) for v in hop1_targets.values())
    HOP1_TARGETS_PATH.write_text(
        json.dumps(hop1_targets, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Hop-1 hedef listesi: {len(hop1_targets)} dış mevzuat, {total_m} spesifik madde.")
    fetch_and_parse_norm_ids(list(hop1_targets.keys()))


if __name__ == "__main__":
    main()
