"""Adım 2 – Hiyerarşi ve Kanonik ID Çıkarımı (16 Mevzuat).

Adım 0 (`data/step0_parsed/*.json`) ve Adım 1 (`data/step1_norms.json`)
çıktılarını okuyarak her mevzuatı:
    Norm → [Kısım] → [Bölüm] → Madde → Fıkra → [Bent]
ağacına böler, deterministik kanonik ID'ler, yürürlük durumu
(`YURURLUKTE` / `MULGA` / `IPTAL`), `kaynak_sayfa`, `fn_refs` ve
`table_refs` bilgilerini çıkarır.

Çıktı: `data/step2_hierarchy/<file_id>.json` + `data/step2_hierarchy/_summary.json`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP0_DIR = ROOT_DIR / "data" / "step0_parsed"
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
OUT_DIR = ROOT_DIR / "data" / "step2_hierarchy"

# Türkçe sıra sayıları ve Roma rakamları -> sayısal kimlik
TR_ORDINALS: dict[str, str] = {
    "BİRİNCİ": "1",
    "İKİNCİ": "2",
    "ÜÇÜNCÜ": "3",
    "DÖRDÜNCÜ": "4",
    "BEŞİNCİ": "5",
    "ALTINCI": "6",
    "YEDİNCİ": "7",
    "SEKİZİNCİ": "8",
    "DOKUZUNCU": "9",
    "ONUNCU": "10",
    "ONBİRİNCİ": "11",
    "ON BİRİNCİ": "11",
    "ONİKİNCİ": "12",
    "ON İKİNCİ": "12",
    "ONÜÇÜNCÜ": "13",
    "ON ÜÇÜNCÜ": "13",
    "ONDÖRDÜNCÜ": "14",
    "ON DÖRDÜNCÜ": "14",
    "ONBEŞİNCİ": "15",
    "ON BEŞİNCİ": "15",
}

ROMAN_NUMS: dict[str, str] = {
    "I": "1",
    "II": "2",
    "III": "3",
    "IV": "4",
    "V": "5",
    "VI": "6",
    "VII": "7",
    "VIII": "8",
    "IX": "9",
    "X": "10",
    "XI": "11",
    "XII": "12",
    "XIII": "13",
    "XIV": "14",
    "XV": "15",
}

TR_UPPER_MAP = str.maketrans("iıçğöşü", "İIÇĞÖŞÜ")
TR_LOWER_MAP = str.maketrans("IİÇĞÖŞÜ", "ıiçğöşü")


def tr_upper(s: str) -> str:
    return s.translate(TR_UPPER_MAP).upper()


def tr_lower(s: str) -> str:
    return s.translate(TR_LOWER_MAP).lower()


def parse_ordinal_or_num(token: str) -> str:
    t = re.sub(r"\s+", " ", tr_upper(token.strip()))
    if t.isdigit():
        return t
    if t in TR_ORDINALS:
        return TR_ORDINALS[t]
    if t in ROMAN_NUMS:
        return ROMAN_NUMS[t]
    return re.sub(r"[^A-Z0-9]+", "_", t)


# Bölüm / Kısım başlık kalıpları
_TR_ORDINAL_PAT = (
    r"BİRİNCİ|İKİNCİ|ÜÇÜNCÜ|DÖRDÜNCÜ|BEŞİNCİ|ALTINCI|YEDİNCİ|SEKİZİNCİ|"
    r"DOKUZUNCU|ONUNCU|ON\s*BİRİNCİ|ON\s*İKİNCİ|ON\s*ÜÇÜNCÜ|ON\s*DÖRDÜNCÜ|ON\s*BEŞİNCİ"
)
KISIM_RE = re.compile(
    rf"^(?:({_TR_ORDINAL_PAT})\s+KISIM"
    r"|KISIM\s*[-–:]?\s*([IVXLCDM]+|\d+))(?:\s*\[FN:\d+\])*\s*$",
    re.IGNORECASE,
)
BOLUM_RE = re.compile(
    rf"^(?:({_TR_ORDINAL_PAT})\s+BÖLÜM"
    r"|BÖLÜM\s*[-–:]?\s*([IVXLCDM]+|\d+))(?:\s*\[FN:\d+\])*\s*$",
    re.IGNORECASE,
)

# Madde numarası ile içerik arasındaki ayırıcı: opsiyonel [FN:n] + tire/iki nokta veya doğrudan "(Ek:/Değişik:/Mülga:...)"
_MADDE_SEP_PAT = (
    r"(?:\s*\[FN:\d+\])*\s*"
    r"(?:[–—\-:]\s*|(?=\(\s*(?:Ek|Değişik|Mülga|İptal|Iptal|Yeniden|Başlığı)\b))"
)

# 5 madde tipi (en özgül olandan en genele)
MADDE_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "EK_GECICI",
        "EK_GECICI_MADDE",
        re.compile(
            rf"^Ek\s+Geçici\s+Madde\s*(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)?{_MADDE_SEP_PAT}(.*)$",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "EK",
        "EK_MADDE",
        re.compile(
            rf"^Ek\s+Madde\s*(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)?{_MADDE_SEP_PAT}(.*)$",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "GECICI",
        "GECICI_MADDE",
        re.compile(
            rf"^Geçici\s+Madde\s*(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)?{_MADDE_SEP_PAT}(.*)$",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "MUKERRER",
        "MUKERRER_MADDE",
        re.compile(
            rf"^Mükerrer\s+Madde\s*(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)?{_MADDE_SEP_PAT}(.*)$",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "ANA",
        "MADDE",
        re.compile(
            rf"^Madde\s+(\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?){_MADDE_SEP_PAT}(.*)$",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
]

# Satır başı yeni madde tespiti (bir blok içinde birden fazla madde bitişik kalmışsa bölmek için)
LINE_STARTS_STRUCTURE_RE = re.compile(
    r"^(?:"
    rf"(?:Ek\s+Geçici|Ek|Geçici|Mükerrer)\s+Madde\s*(?:\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?)?{_MADDE_SEP_PAT}"
    rf"|Madde\s+\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?{_MADDE_SEP_PAT}"
    rf"|(?:{_TR_ORDINAL_PAT})\s+(?:KISIM|BÖLÜM)(?:\s*\[FN:\d+\])*\s*$"
    r"|(?:KISIM|BÖLÜM)\s*[-–:]?\s*(?:[IVXLCDM]+|\d+)(?:\s*\[FN:\d+\])*\s*$"
    r"|(?:(?:\d{1,2}|[IVX]+)[.)\-]\s*\d{1,2}[./]\d{1,2}[./]\d{4}\s+tarih)"
    r")",
    re.IGNORECASE,
)

# Arka bölüm ayırıcıları
AMENDMENT_LIST_RE = re.compile(
    r"(?:"
    r"\d{3,4}\s+SAYILI\s+KANUNA\s+EK\s+VE\s+DEĞİŞİKLİK\s+GETİREN"
    r"|YÜRÜRLÜĞE\s+GİRİŞ\s+TARİHİNİ\s+GÖSTERİR\s+LİSTE"
    r"|ÇEŞİTLİ\s+MADDELERİNDEKİ\s+ORAN\s+VE\s+MİKTARLARDA\s+KARARNAMELER"
    r")",
    re.IGNORECASE,
)
# Büyük harfli ek eşik değer / para cezası karşılaştırma tabloları (vücut metnindeki küçük harfli atıflarla çakışmaması için büyük-küçük harfe duyarlı)
ANNEX_TABLE_CUT_RE = re.compile(
    r"(?:"
    r"\d{3,4}\s+SAYILI\s+[\s\S]{0,80}?EŞİK\s+DEĞERLER\s+VE\s+[\s\S]{0,40}?PARASAL\s+LİMİTLER"
    r"|\d{3,4}\s+SAYILI\s+[\s\S]{0,80}?PARA\s+CEZASI\s+MİKTARLARI\s+İLE\s+İLGİLİ\s+TABLO"
    r")"
)
AMENDMENT_TABLE_HEADER_RE = re.compile(
    r"(?:YÜRÜRLÜKTEN\s+KALDIRDIĞI|DEĞİŞİKLİK\s+(?:GETİREN|YAPAN)\s+MEVZUAT|"
    r"YÜRÜRLÜĞE\s+GİRİŞ\s+TARİHİNİ\s+GÖSTERİR\s+LİSTE)",
    re.IGNORECASE,
)
CETVEL_START_RE = re.compile(
    r"^(?:\([IVX]+\)|[IVX]+)\s+SAYILI\s+(?:[A-ZÇĞİÖŞÜ\s]{0,50})?CETVELİ?(?:\s*\[FN:\d+\])*\s*:?\s*$"
)
SIGNATURE_BLOCK_RE = re.compile(
    r"\n\s*\n[^\n]{3,80}\n\s*\n\s*CUMHURBAŞKANI\s*$"
)
ISLENEMEYEN_RE = re.compile(
    r"(?:KANUNA|YÖNETMELİĞE)\s+İŞLENEM[EY]YEN",
    re.IGNORECASE,
)
ISLENEMEYEN_SUBHEADER_RE = re.compile(
    r"^(?:\d{1,2}|[IVX]+)[.)\-]\s*[^\n]{0,220}?"
    r"(\d{1,4}(?:/\d{3,6})?)\s+(?:sayılı\s+)?(?:Kanun|KHK|Kanun\s+Hükmünde|Yönetmeliğ)"
    r"[^\n]{0,160}:\s*$",
    re.IGNORECASE,
)

# Fıkra ve Bent kalıpları
NUMBERED_FIKRA_RE = re.compile(r"^\((\d{1,2})\)\s+(.*)$", re.DOTALL)
BENT_RE = re.compile(
    r"^(?:"
    r"([a-zçğıöşü]{1,2})\)\s+(.*)"          # a) ..., ç) ..., aa) ...
    r"|\(([a-zçğıöşü]{1,2})\)\s+(.*)"      # (a) ...
    r"|([A-ZÇĞİÖŞÜ])\)\s+(.*)"             # A) ..., B) ...
    r"|(\d{1,2})\)\s+(.*)"                 # 1) ..., 2) ...
    r")$",
    re.DOTALL,
)

# Durum ve değişiklik notu kalıpları
ONLY_MULGA_RE = re.compile(
    r"^(?:\[FN:\d+\]\s*)*\(\s*(?:Mülga|Yürürlükten\s+kaldırılmıştır)[^)]*\)\s*(?:\[FN:\d+\]\s*)*\.?$",
    re.IGNORECASE | re.DOTALL,
)
ONLY_IPTAL_RE = re.compile(
    r"^(?:\[FN:\d+\]\s*)*\(\s*İptal\s*:[^)]*\)\s*(?:\[FN:\d+\]\s*)*\.?$",
    re.IGNORECASE | re.DOTALL,
)
ONLY_ANNOTATION_RE = re.compile(
    r"^(?:\[FN:\d+\]\s*)*\(\s*(?:Değişik|Ek|Yeniden\s+düzenleme|Mülga|İptal)[^)]*\)\s*(?:\[FN:\d+\]\s*)*$",
    re.IGNORECASE | re.DOTALL,
)

FN_REF_RE = re.compile(r"\[FN:(\d+)\]")
TABLE_REF_RE = re.compile(r"\[TABLE:(T\d+_\d+)\]")


def char_to_page(char_idx: int, page_offsets: list[dict[str, int]]) -> int:
    """Karakter indeksini page_offsets üzerinden sayfa numarasına çevirir."""
    for po in page_offsets:
        if po["start_char"] <= char_idx <= po["end_char"]:
            return po["page"]
    if page_offsets and char_idx > page_offsets[-1]["end_char"]:
        return page_offsets[-1]["page"]
    return page_offsets[0]["page"] if page_offsets else 1


def extract_refs(text: str) -> tuple[list[str], list[str]]:
    fns = list(dict.fromkeys(FN_REF_RE.findall(text)))
    tbls = list(dict.fromkeys(TABLE_REF_RE.findall(text)))
    return fns, tbls


def normalize_inline_text(text: str) -> str:
    """Paragraf içi satır kırılımlarını (görsel wrap) tek boşluğa çevirir."""
    return re.sub(r"\s+", " ", text).strip()


def detect_status(text: str) -> str:
    """Metnin tamamı mülga veya iptal etiketinden oluşuyorsa durumunu döndürür."""
    t = normalize_inline_text(text)
    if not t:
        return "YURURLUKTE"
    if ONLY_MULGA_RE.match(t):
        return "MULGA"
    if ONLY_IPTAL_RE.match(t):
        return "IPTAL"
    # Çoklu parantezli mülga/iptal (örn. "(Ek: ...; İptal: AYM...)" veya "(Değişik: ...) (Mülga: ...)")
    stripped = re.sub(r"\[FN:\d+\]", "", t).strip()
    if re.fullmatch(r"(?:\([^)]*\)\s*\.?\s*)+", stripped):
        low = tr_lower(stripped)
        if "mülga" in low or "yürürlükten kaldırıl" in low:
            return "MULGA"
        if "iptal" in low:
            return "IPTAL"
    return "YURURLUKTE"


def _line_starts_inline_item(ln_stripped: str, prev_ln_stripped: str) -> bool:
    """Tek '\\n' ile bitişik kalmış bent / numaralı fıkra satırı başlangıcını güvenli biçimde sezer."""
    prev_clean = re.sub(r"\[FN:\d+\]", "", prev_ln_stripped).strip()
    if not prev_clean:
        return False
    # 1) Parantezsiz bent: a) ..., A) ..., 1) ...
    if prev_clean.endswith((";", ",", ":", ".", ")")) and re.match(
        r"^(?:[a-zçğıöşü]{1,2}|[A-ZÇĞİÖŞÜ]|\d{1,2})\)\s+\S", ln_stripped
    ):
        return True
    # 2) Parantezli bent: (a) ... ("(a) bendinde" gibi cümle içi sarılmaları hariç tut)
    bm_p = re.match(r"^\([a-zçğıöşü]{1,2}\)\s+(.*)$", ln_stripped)
    if (
        bm_p
        and prev_clean.endswith((";", ",", ":", ".", ")"))
        and not re.match(r"^(?:bend|fıkra|alt|ve\b|ile\b)", bm_p.group(1), re.IGNORECASE)
    ):
        return True
    # 3) Numaralı fıkra: (1) ...
    nf = NUMBERED_FIKRA_RE.match(ln_stripped)
    if (
        nf
        and prev_clean.endswith((".", ")", ":"))
        and not re.match(
            r"^(?:numaralı|fıkra|inci|nci|üncü|uncu|ıncı)\b", nf.group(2), re.IGNORECASE
        )
    ):
        return True
    # 4) Noktalı fıkra/bent: 2. Bu Kanun..., 3. (Mülga:...), 4. 12/3/1982...
    if prev_clean.endswith((".", ")")) and re.match(
        r"^\d{1,2}\.\s+(?:[A-ZÇĞİÖŞÜ(]|\d{1,2}[./]\d)", ln_stripped
    ):
        return True
    return False


def split_body_into_blocks(
    body: str, base_offset: int
) -> list[dict[str, Any]]:
    """Metni paragraf bloklarına ayırır; blok içi gizli madde başlarını ve bitişik başlıkları da böler."""
    raw_blocks: list[dict[str, Any]] = []
    pos = 0
    for part in re.split(r"(\n\s*\n+)", body):
        end = pos + len(part)
        if not part.strip():
            pos = end
            continue
        # Blok içinde birden fazla satır varsa ve ara bir satır doğrudan Madde/Kısım/Bölüm
        # veya tek '\n' ile ayrılmış bent/fıkra başlatıyorsa (örn. 3238 kompakt şablon) alt bloklara ayır
        lines = part.splitlines(keepends=True)
        sub_buf: list[str] = []
        sub_start = pos
        cur = pos
        for ln in lines:
            ln_stripped = ln.strip()
            prev_ln_stripped = sub_buf[-1].strip() if sub_buf else ""
            if sub_buf and (
                LINE_STARTS_STRUCTURE_RE.match(ln_stripped)
                or _line_starts_inline_item(ln_stripped, prev_ln_stripped)
            ):
                sub_text = "".join(sub_buf).strip()
                if sub_text:
                    raw_blocks.append(
                        {
                            "text": sub_text,
                            "start": base_offset + sub_start,
                            "end": base_offset + cur,
                        }
                    )
                sub_buf = [ln]
                sub_start = cur
            else:
                sub_buf.append(ln)
            cur += len(ln)

        sub_text = "".join(sub_buf).strip()
        if sub_text:
            raw_blocks.append(
                {
                    "text": sub_text,
                    "start": base_offset + sub_start,
                    "end": base_offset + end,
                }
            )
        pos = end

    # Son geçiş: kompakt şablonlarda (örn. 3238) bir bloğun son satırı sonraki Madde/Kısım/Bölüm'ün
    # başlığı olarak tek '\n' ile bitişik kalmışsa (örn. "...md.)\nTanımlar:"), son satırı ayır.
    final_blocks: list[dict[str, Any]] = []
    for idx, blk in enumerate(raw_blocks):
        if (
            idx + 1 < len(raw_blocks)
            and "\n" in blk["text"]
            and (
                match_madde(raw_blocks[idx + 1]["text"].strip()) is not None
                or KISIM_RE.match(normalize_inline_text(raw_blocks[idx + 1]["text"])) is not None
                or BOLUM_RE.match(normalize_inline_text(raw_blocks[idx + 1]["text"])) is not None
            )
        ):
            blk_lines = blk["text"].splitlines()
            if len(blk_lines) >= 2:
                last_ln = blk_lines[-1].strip()
                last_ln_clean = re.sub(r"\[FN:\d+\]", "", last_ln).strip()
                prev_ln_clean = re.sub(r"\[FN:\d+\]", "", blk_lines[-2].strip()).strip()
                if (
                    looks_like_heading(last_ln)
                    and last_ln_clean.endswith(":")
                    and prev_ln_clean.endswith((".", ")", ";"))
                ):
                    prefix_text = "\n".join(blk_lines[:-1]).strip()
                    if prefix_text:
                        mid_pos = max(blk["start"], blk["end"] - len(last_ln) - 1)
                        final_blocks.append(
                            {
                                "text": prefix_text,
                                "start": blk["start"],
                                "end": mid_pos,
                            }
                        )
                        final_blocks.append(
                            {
                                "text": last_ln,
                                "start": min(blk["end"], mid_pos + 1),
                                "end": blk["end"],
                            }
                        )
                        continue
        final_blocks.append(blk)
    return final_blocks


def match_madde(text: str) -> tuple[str, str, str, str] | None:
    """Blok bir madde başlangıcıysa (madde_turu, id_tag, no, rest) döndürür."""
    for madde_turu, id_tag, pat in MADDE_PATTERNS:
        m = pat.match(text)
        if m:
            raw_no = (m.group(1) or "").strip()
            no = re.sub(r"\s+", "", raw_no).upper() if raw_no else ""
            rest = m.group(2).strip()
            return madde_turu, id_tag, no, rest
    return None


def looks_like_heading(text: str) -> bool:
    """Madde/Kısım/Bölüm öncesi kısa başlık satırı olup olmadığını sezer."""
    t = normalize_inline_text(text)
    if not t or len(t) > 190:
        return False
    if t.startswith(("[TABLE:", "(", "-", "–")):
        return False
    if BENT_RE.match(t) or NUMBERED_FIKRA_RE.match(t):
        return False
    if match_madde(t) is not None or re.match(
        r"^(?:(?:Ek\s+Geçici|Ek|Geçici|Mükerrer)\s+)?Madde\s+\d+", t, re.IGNORECASE
    ):
        return False
    # Cümle sonu nokta/noktalı virgülle biten uzun yapılar başlık değildir
    cleaned = re.sub(r"\[FN:\d+\]", "", t).strip()
    if cleaned.endswith((".", ";", ",")):
        return False
    # Başlıkta birden fazla cümle olmaz
    if ". " in cleaned:
        return False
    return True


def find_amendment_table_cutoff(
    sliced: str, tables: list[dict[str, Any]]
) -> int | None:
    """Metindeki en erken değişiklik/yürürlükten kaldırma tablosunun konumunu döndürür."""
    earliest: int | None = None
    for tbl in tables:
        tid = tbl.get("table_id")
        if not tid:
            continue
        is_amend = bool(tbl.get("is_amendment_table"))
        if not is_amend:
            head_rows = tbl.get("rows") or []
            head_text = " ".join(
                str(cell or "") for row in head_rows[:2] for cell in (row or [])
            )
            if AMENDMENT_TABLE_HEADER_RE.search(head_text):
                is_amend = True
        if not is_amend:
            continue
        idx = sliced.find(f"[TABLE:{tid}]")
        if idx != -1 and (earliest is None or idx < earliest):
            earliest = idx
    return earliest


def parse_fikras_and_bents(
    madde_node: dict[str, Any],
    paragraphs: list[dict[str, Any]],
    page_offsets: list[dict[str, int]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bir maddeye ait paragrafları Fıkra ve Bent düğümlerine ayırır."""
    fikras: list[dict[str, Any]] = []
    bents: list[dict[str, Any]] = []

    if madde_node["durum"] in ("MULGA", "IPTAL"):
        return fikras, bents

    current_fikra: dict[str, Any] | None = None
    fikra_seq = 0
    seen_fikra_ids: dict[str, int] = {}
    seen_bent_ids: dict[str, int] = {}

    def open_fikra(
        no: str,
        numbered: bool,
        text: str,
        start: int,
        end: int,
    ) -> dict[str, Any]:
        nonlocal current_fikra
        base_id = f"{madde_node['id']}:FIKRA:{no}"
        cnt = seen_fikra_ids.get(base_id, 0) + 1
        seen_fikra_ids[base_id] = cnt
        fid = base_id if cnt == 1 else f"{base_id}_{cnt}"

        clean_t = normalize_inline_text(text)
        fns, tbls = extract_refs(clean_t)
        node = {
            "id": fid,
            "norm_id": madde_node["norm_id"],
            "parent_id": madde_node["id"],
            "tip": "FIKRA",
            "no": no,
            "numarali": numbered,
            "sira": len(fikras) + 1,
            "metin": clean_t,
            "durum": detect_status(clean_t),
            "kaynak_sayfa": char_to_page(start, page_offsets),
            "bitis_sayfa": char_to_page(end, page_offsets),
            "fn_refs": fns,
            "table_refs": tbls,
        }
        fikras.append(node)
        current_fikra = node
        return node

    for para in paragraphs:
        raw_t = para["text"].strip()
        if not raw_t:
            continue
        start, end = para["start"], para["end"]

        # 1) Numaralı fıkra: (1) ..., (2) ...
        nf = NUMBERED_FIKRA_RE.match(raw_t)
        if nf:
            fikra_seq += 1
            open_fikra(nf.group(1), True, nf.group(2), start, end)
            continue

        # 2) Bent kontrolü: a) ..., (a) ..., A) ..., 1) ...
        bm = BENT_RE.match(raw_t)
        if bm:
            # Hangi grup eşleşti?
            raw_label = bm.group(1) or bm.group(3) or bm.group(5) or bm.group(7)
            bent_text = bm.group(2) or bm.group(4) or bm.group(6) or bm.group(8) or ""
            # Eğer henüz hiç fıkra açılmadıysa (örn. madde doğrudan bent ile başlıyorsa), zımni Fıkra 1 aç
            if current_fikra is None:
                fikra_seq += 1
                open_fikra(str(fikra_seq), False, "", start, end)

            label_norm = tr_upper(raw_label)
            base_bid = f"{current_fikra['id']}:BENT:{label_norm}"
            cnt = seen_bent_ids.get(base_bid, 0) + 1
            seen_bent_ids[base_bid] = cnt
            bid = base_bid if cnt == 1 else f"{base_bid}_{cnt}"

            clean_bt = normalize_inline_text(bent_text)
            fns, tbls = extract_refs(clean_bt)
            bnode = {
                "id": bid,
                "norm_id": madde_node["norm_id"],
                "parent_id": current_fikra["id"],
                "tip": "BENT",
                "no": raw_label,
                "sira": len([b for b in bents if b["parent_id"] == current_fikra["id"]]) + 1,
                "metin": clean_bt,
                "durum": detect_status(clean_bt),
                "kaynak_sayfa": char_to_page(start, page_offsets),
                "bitis_sayfa": char_to_page(end, page_offsets),
                "fn_refs": fns,
                "table_refs": tbls,
            }
            bents.append(bnode)
            # Üst fıkranın bitiş sayfasını güncelle
            current_fikra["bitis_sayfa"] = max(
                current_fikra["bitis_sayfa"], bnode["bitis_sayfa"]
            )
            continue

        # 3) "ifade eder." / "uygulanır." gibi bent listesini kapatan kısa kapanış satırı
        # varsa bunu mevcut fıkraya ekle (ayrı fıkra yaratma)
        clean_t = normalize_inline_text(raw_t)
        if (
            current_fikra is not None
            and len(clean_t) <= 60
            and re.match(
                r"^(?:ifade\s+eder|anlamına\s+gelir|uygulanır|sayılır|kapsar)\.?$",
                clean_t,
                re.IGNORECASE,
            )
        ):
            current_fikra["metin"] = (current_fikra["metin"] + " " + clean_t).strip()
            current_fikra["bitis_sayfa"] = max(
                current_fikra["bitis_sayfa"], char_to_page(end, page_offsets)
            )
            continue

        # 4) Standart numarasız fıkra (veya tablo yer tutucusu)
        # Tablo yer tutucusu tek başına paragrafsa ve mevcut fıkra varsa ona bağla
        if re.fullmatch(r"\[TABLE:T\d+_\d+\]", clean_t) and current_fikra is not None:
            current_fikra["metin"] = (current_fikra["metin"] + " " + clean_t).strip()
            fns, tbls = extract_refs(current_fikra["metin"])
            current_fikra["table_refs"] = tbls
            current_fikra["bitis_sayfa"] = max(
                current_fikra["bitis_sayfa"], char_to_page(end, page_offsets)
            )
            continue

        fikra_seq += 1
        open_fikra(str(fikra_seq), False, raw_t, start, end)

    return fikras, bents


def parse_norm_hierarchy(
    norm: dict[str, Any], step0_doc: dict[str, Any]
) -> dict[str, Any]:
    """Tek bir mevzuatın tüm hiyerarşi ağacını çıkarır."""
    norm_id = norm["norm_id"]
    full_body = step0_doc["body_text"]
    page_offsets = step0_doc["page_offsets"]

    body_start = norm["header_end_char"]
    # Arka değişiklik/yürürlük listesi başlangıcından kes
    sliced = full_body[body_start:]
    amend_m = AMENDMENT_LIST_RE.search(sliced)
    body_end_rel = amend_m.start() if amend_m else len(sliced)
    legislative_text = sliced[:body_end_rel]

    blocks = split_body_into_blocks(legislative_text, base_offset=body_start)

    kisims: list[dict[str, Any]] = []
    bolums: list[dict[str, Any]] = []
    maddes: list[dict[str, Any]] = []
    fikras: list[dict[str, Any]] = []
    bents: list[dict[str, Any]] = []

    current_kisim: dict[str, Any] | None = None
    current_bolum: dict[str, Any] | None = None
    in_islenemeyen = False
    current_isl_source: str | None = None
    isl_source_seq = 0
    isl_kind_tag = "KANUN"
    unnumbered_seq: dict[tuple[str, str], int] = {}

    pending_heading: str | None = None
    current_madde: dict[str, Any] | None = None
    current_madde_paras: list[dict[str, Any]] = []
    current_madde_end_char = body_start

    seen_ids: dict[str, int] = {}
    skipping_tail = False
    amend_table_ids: set[str] = set()
    for _tbl in step0_doc.get("tables") or []:
        _tid = _tbl.get("table_id")
        if not _tid:
            continue
        _head = " ".join(
            str(c or "") for row in (_tbl.get("rows") or [])[:2] for c in (row or [])
        )
        if _tbl.get("is_amendment_table") or AMENDMENT_TABLE_HEADER_RE.search(_head):
            amend_table_ids.add(_tid)
    collision_ids: list[str] = []

    def unique_id(base_id: str) -> str:
        cnt = seen_ids.get(base_id, 0) + 1
        seen_ids[base_id] = cnt
        if cnt == 1:
            return base_id
        collision_ids.append(f"{base_id}#{cnt}")
        return f"{base_id}_{cnt}"

    def flush_madde() -> None:
        nonlocal current_madde, current_madde_paras
        if current_madde is None:
            return
        full_m_text = "\n\n".join(
            normalize_inline_text(p["text"]) for p in current_madde_paras if p["text"].strip()
        )
        # Eğer madde sadece "(Mülga:...)" notundan ibaretse onu da metinde tut
        if not full_m_text and current_madde.get("degisiklik_notu"):
            full_m_text = current_madde["degisiklik_notu"]
        current_madde["metin"] = full_m_text
        current_madde["durum"] = detect_status(full_m_text)
        current_madde["bitis_sayfa"] = char_to_page(
            current_madde_end_char, page_offsets
        )
        fns, tbls = extract_refs(
            (current_madde.get("baslik") or "")
            + " "
            + (current_madde.get("degisiklik_notu") or "")
            + " "
            + full_m_text
        )
        current_madde["fn_refs"] = fns
        current_madde["table_refs"] = tbls

        m_fikras, m_bents = parse_fikras_and_bents(
            current_madde, current_madde_paras, page_offsets
        )
        fikras.extend(m_fikras)
        bents.extend(m_bents)
        maddes.append(current_madde)

        current_madde = None
        current_madde_paras = []

    i = 0
    while i < len(blocks):
        blk = blocks[i]
        text = blk["text"].strip()
        start, end = blk["start"], blk["end"]

        # 1) "ANA KANUNA İŞLENEMEYEN HÜKÜMLER" bölümü başlangıcı
        if ISLENEMEYEN_RE.search(text):
            flush_madde()
            in_islenemeyen = True
            current_kisim = None
            current_bolum = None
            current_isl_source = None
            isl_kind_tag = "KHK" if "KARARNAME" in tr_upper(text) else "KANUN"
            pending_heading = None
            i += 1
            # Hemen ardından gelen "KANUN HÜKÜMLERİ" / "KANUN HÜKMÜNDE KARARNAME HÜKÜMLERİ" satırını da tüket
            if i < len(blocks) and re.fullmatch(
                r"(?:KANUN(?:\s+HÜKMÜNDE\s+KARARNAME)?\s+HÜKÜMLERİ:?)",
                normalize_inline_text(blocks[i]["text"]),
                re.IGNORECASE,
            ):
                if "KARARNAME" in tr_upper(blocks[i]["text"]):
                    isl_kind_tag = "KHK"
                i += 1
            continue

        # İşlenemeyen hükümler alt başlığı: "1) 20/3/1991 tarih ve 3704 sayılı Kanunun Geçici Maddeleri:"
        if in_islenemeyen and not match_madde(text) and len(text) < 260:
            sub_m = ISLENEMEYEN_SUBHEADER_RE.match(text)
            if sub_m:
                flush_madde()
                is_khk = bool(re.search(r"KHK|Kanun\s+Hükmünde", text, re.IGNORECASE))
                is_yon = bool(re.search(r"Yönetmeliğ", text, re.IGNORECASE))
                prefix = "KHK_" if (is_khk or isl_kind_tag == "KHK") else ("YON_" if is_yon else "")
                current_isl_source = f"{prefix}{sub_m.group(1).replace('/', '_')}"
                pending_heading = None
                i += 1
                continue
            elif re.match(r"^\d+[.)\-]\s+.*?(?:KHK|Kanun|Kararname)", text, re.IGNORECASE) and len(text) < 260:
                flush_madde()
                isl_source_seq += 1
                num_m = re.search(r"\b(\d{1,4})\s+sayılı\b", text, re.IGNORECASE) or re.search(
                    r"\b(\d{1,4})\b", text[2:]
                )
                is_khk = bool(re.search(r"KHK|Kanun\s+Hükmünde", text, re.IGNORECASE))
                prefix = "KHK_" if (is_khk or isl_kind_tag == "KHK") else ""
                current_isl_source = f"{prefix}{num_m.group(1)}" if num_m else f"KAYNAK_{isl_source_seq}"
                pending_heading = None
                i += 1
                continue

        # 1b) Cetvel / değişiklik tablosu / imza bloğu kuyruğu: sonraki yapısal başlığa kadar atla
        norm_text = normalize_inline_text(text)
        is_struct = (
            KISIM_RE.match(norm_text) is not None
            or BOLUM_RE.match(norm_text) is not None
            or match_madde(text) is not None
        )
        if is_struct:
            skipping_tail = False
        elif skipping_tail:
            i += 1
            continue
        else:
            nxt_txt = normalize_inline_text(blocks[i + 1]["text"]) if i + 1 < len(blocks) else ""
            tbl_m = re.fullmatch(r"\[TABLE:(T\d+_\d+)\]", norm_text)
            if tbl_m is not None and tbl_m.group(1) in amend_table_ids:
                # Değişiklik tablosu yer tutucusu: yalnızca kendi bloğunu at, kuyruğu açma
                i += 1
                continue
            if not in_islenemeyen and (
                CETVEL_START_RE.match(norm_text)
                or (len(norm_text) < 300 and ANNEX_TABLE_CUT_RE.search(norm_text))
                or (
                    nxt_txt == "CUMHURBAŞKANI"
                    and len(norm_text) < 80
                    and current_madde is not None
                )
                or norm_text == "CUMHURBAŞKANI"
            ):
                skipping_tail = True
                i += 1
                continue

        # 2) KISIM başlığı
        km = KISIM_RE.match(normalize_inline_text(text))
        if km and not in_islenemeyen:
            flush_madde()
            pending_heading = None
            kno = parse_ordinal_or_num(km.group(1) or km.group(2))
            kid = unique_id(f"{norm_id}:KISIM:{kno}")
            k_title = None
            if i + 1 < len(blocks):
                nxt = blocks[i + 1]["text"].strip()
                if (
                    looks_like_heading(nxt)
                    and not BOLUM_RE.match(normalize_inline_text(nxt))
                    and not match_madde(nxt)
                ):
                    k_title = normalize_inline_text(nxt)
                    end = blocks[i + 1]["end"]
                    i += 1
            knode = {
                "id": kid,
                "norm_id": norm_id,
                "parent_id": norm_id,
                "tip": "KISIM",
                "no": kno,
                "baslik": k_title,
                "sira": len(kisims) + 1,
                "kaynak_sayfa": char_to_page(start, page_offsets),
            }
            kisims.append(knode)
            current_kisim = knode
            current_bolum = None
            i += 1
            continue

        # 3) BÖLÜM başlığı
        bm = BOLUM_RE.match(normalize_inline_text(text))
        if bm and not in_islenemeyen:
            flush_madde()
            pending_heading = None
            bno = parse_ordinal_or_num(bm.group(1) or bm.group(2))
            parent_id = current_kisim["id"] if current_kisim else norm_id
            bid = unique_id(f"{parent_id}:BOLUM:{bno}")
            b_title = None
            if i + 1 < len(blocks):
                nxt = blocks[i + 1]["text"].strip()
                if (
                    looks_like_heading(nxt)
                    and not KISIM_RE.match(normalize_inline_text(nxt))
                    and not match_madde(nxt)
                ):
                    b_title = normalize_inline_text(nxt)
                    end = blocks[i + 1]["end"]
                    i += 1
            bnode = {
                "id": bid,
                "norm_id": norm_id,
                "parent_id": parent_id,
                "tip": "BOLUM",
                "no": bno,
                "baslik": b_title,
                "sira": len(bolums) + 1,
                "kaynak_sayfa": char_to_page(start, page_offsets),
            }
            bolums.append(bnode)
            current_bolum = bnode
            i += 1
            continue

        # 4) MADDE başlangıcı
        mm = match_madde(text)
        if mm:
            flush_madde()
            madde_turu, id_tag, no, rest = mm
            scope_key = f"ISL:{current_isl_source or 'GENEL'}" if in_islenemeyen else "MAIN"
            if not no:
                u_key = (scope_key, id_tag)
                unnumbered_seq[u_key] = unnumbered_seq.get(u_key, 0) + 1
                no = f"NUMARASIZ_{unnumbered_seq[u_key]}"

            if in_islenemeyen:
                src_tag = current_isl_source or "GENEL"
                base_mid = f"{norm_id}:ISLENEMEYEN:{src_tag}:{id_tag}:{no}"
                madde_turu_final = f"ISLENEMEYEN_{madde_turu}"
                parent_id = norm_id
            else:
                base_mid = f"{norm_id}:{id_tag}:{no}"
                madde_turu_final = madde_turu
                if current_bolum is not None:
                    parent_id = current_bolum["id"]
                elif current_kisim is not None:
                    parent_id = current_kisim["id"]
                else:
                    parent_id = norm_id

            mid = unique_id(base_mid)

            # Madde başlığı: bir önceki blok başlık gibi duruyorsa onu al
            baslik = pending_heading
            pending_heading = None

            degisiklik_notu: str | None = None
            first_para_text = rest
            # Eğer Madde satırında sadece "(Değişik: ...)" notu varsa onu metadata'ya al,
            # boş fıkra açma (ancak "(Mülga:...)" veya "(İptal:...)" ise durum tespiti için sakla)
            if rest and ONLY_ANNOTATION_RE.match(normalize_inline_text(rest)):
                degisiklik_notu = normalize_inline_text(rest)
                if detect_status(rest) == "YURURLUKTE":
                    first_para_text = ""

            current_madde = {
                "id": mid,
                "norm_id": norm_id,
                "parent_id": parent_id,
                "tip": "MADDE",
                "madde_turu": madde_turu_final,
                "no": no,
                "baslik": baslik,
                "degisiklik_notu": degisiklik_notu,
                "sira": len(maddes) + 1,
                "metin": "",
                "durum": "YURURLUKTE",
                "kaynak_sayfa": char_to_page(start, page_offsets),
                "bitis_sayfa": char_to_page(end, page_offsets),
                "fn_refs": [],
                "table_refs": [],
            }
            current_madde_end_char = end
            if first_para_text:
                current_madde_paras = [
                    {"text": first_para_text, "start": start, "end": end}
                ]
            else:
                current_madde_paras = []
            i += 1
            continue

        # 5) Bir sonraki blok doğrudan yeni bir Madde başlatıyorsa ve bu blok kısa bir başlıksa -> pending_heading!
        if (
            i + 1 < len(blocks)
            and match_madde(blocks[i + 1]["text"].strip()) is not None
            and looks_like_heading(text)
        ):
            # Mevcut maddeyi kapat, bu bloğu bir sonraki maddenin başlığı yap
            flush_madde()
            pending_heading = normalize_inline_text(text).rstrip(":")
            i += 1
            continue

        # 6) Aksi halde mevcut maddenin devam paragrafı
        if current_madde is not None:
            current_madde_paras.append({"text": text, "start": start, "end": end})
            current_madde_end_char = end
        else:
            # Madde öncesi başlık adayı (ör. ilk maddenin başlığı "Amaç")
            if looks_like_heading(text):
                pending_heading = normalize_inline_text(text).rstrip(":")
        i += 1

    flush_madde()

    # Durum özetleri
    mulga_m = sum(1 for m in maddes if m["durum"] == "MULGA")
    iptal_m = sum(1 for m in maddes if m["durum"] == "IPTAL")

    return {
        "norm_id": norm_id,
        "file_id": norm["file_id"],
        "stats": {
            "kisim_count": len(kisims),
            "bolum_count": len(bolums),
            "madde_count": len(maddes),
            "madde_mulga": mulga_m,
            "madde_iptal": iptal_m,
            "fikra_count": len(fikras),
            "bent_count": len(bents),
            "id_collisions": len(collision_ids),
            "collision_samples": collision_ids[:5],
        },
        "kisims": kisims,
        "bolums": bolums,
        "maddes": maddes,
        "fikras": fikras,
        "bents": bents,
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    summary: list[dict[str, Any]] = []

    for norm in norms:
        step0_path = STEP0_DIR / f"{norm['file_id']}.json"
        step0_doc = json.loads(step0_path.read_text(encoding="utf-8"))
        res = parse_norm_hierarchy(norm, step0_doc)

        out_path = OUT_DIR / f"{norm['file_id']}.json"
        out_path.write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = res["stats"]
        summary.append({"norm_id": res["norm_id"], "file_id": res["file_id"], **st})
        print(
            f"[OK] {res['norm_id']:11} | K={st['kisim_count']:2} B={st['bolum_count']:2} "
            f"| M={st['madde_count']:3} (mulga={st['madde_mulga']:2}, iptal={st['madde_iptal']:2}) "
            f"| F={st['fikra_count']:4} | Bent={st['bent_count']:4} | coll={st['id_collisions']}"
        )

    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tot_m = sum(s["madde_count"] for s in summary)
    tot_f = sum(s["fikra_count"] for s in summary)
    tot_b = sum(s["bent_count"] for s in summary)
    tot_c = sum(s["id_collisions"] for s in summary)
    print(f"\nToplam 16 mevzuat -> Madde={tot_m}, Fıkra={tot_f}, Bent={tot_b}, ID çakışması={tot_c}")


if __name__ == "__main__":
    main()
