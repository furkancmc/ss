"""Windows yerleşik WinRT OCR (tr) tabanlı yerel PDF OCR modülü.

Taranmış PDF sayfalarını yüksek DPI ile geçici PNG'ye dönüştürür,
Windows.Media.Ocr Türkçe tanıyıcısı ile kelime koordinatlarını (X, Y)
çıkarır, satırları doğru okuma sırasına göre birleştirir ve bilinen
Türkçe OCR birleşik harf hatalarını (ligatür) temizler.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pymupdf

PS_OCR_SCRIPT = r"""
param(
    [Parameter(Mandatory=$true)][string]$ImageDir,
    [Parameter(Mandatory=$true)][string]$LangTag
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$lang = New-Object Windows.Globalization.Language($LangTag)
$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $ocr) {
    throw "WinRT OCR engine could not be initialized for language: $LangTag"
}

$files = Get-ChildItem -Path $ImageDir -Filter "page_*.png" | Sort-Object Name
$results = @()

foreach ($f in $files) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

    $words = @()
    foreach ($line in $res.Lines) {
        foreach ($w in $line.Words) {
            $words += [PSCustomObject]@{
                Text = $w.Text
                X = [double]$w.BoundingRect.X
                Y = [double]$w.BoundingRect.Y
                H = [double]$w.BoundingRect.Height
            }
        }
    }

    $sorted = $words | Sort-Object Y, X
    $rows = @()
    foreach ($w in $sorted) {
        $placed = $false
        if ($rows.Count -gt 0) {
            $lastRow = $rows[$rows.Count - 1]
            $avgY = ($lastRow | Measure-Object -Property Y -Average).Average
            $avgH = ($lastRow | Measure-Object -Property H -Average).Average
            if ([Math]::Abs($w.Y - $avgY) -lt [Math]::Max(18.0, $avgH * 0.6)) {
                $rows[$rows.Count - 1] += $w
                $placed = $true
            }
        }
        if (-not $placed) {
            $rows += ,@($w)
        }
    }

    $outLines = @()
    $minX = ($rows | ForEach-Object { ($_ | Sort-Object X)[0].X } | Measure-Object -Minimum).Minimum
    foreach ($r in $rows) {
        $sortedRow = $r | Sort-Object X
        $firstX = [double]$sortedRow[0].X
        $ordered = ($sortedRow | ForEach-Object { $_.Text }) -join ' '
        $outLines += [PSCustomObject]@{
            text = $ordered
            x0 = [Math]::Round($firstX, 1)
            indented = ($firstX -ge ($minX + 45.0))
        }
    }

    $results += [PSCustomObject]@{
        file = $f.Name
        lines = $outLines
    }
    $stream.Dispose()
}

$outJson = Join-Path $ImageDir "ocr_result.json"
$jsonText = $results | ConvertTo-Json -Depth 5
[System.IO.File]::WriteAllText($outJson, $jsonText, [System.Text.Encoding]::UTF8)
"""

# Türk hukuk metinlerinde WinRT OCR'ın ürettiği deterministik ligatür/karakter hataları
OCR_REGEX_FIXES: list[tuple[str, str]] = [
    (r"\ufeff", ""),
    (r"\bMADDE\s+ı\b\s*(?:-\s*)?", "MADDE 1 - "),
    (r"\bMADDE\s+II\b", "MADDE 11"),
    (r"\(\s*[Il]\s*\)", "(1)"),
    (r"\bMADDE\s+(\d+)\s*[—–-]\s*", r"MADDE \1 - "),
]

OCR_WORD_FIXES: list[tuple[str, str]] = [
    ("Savurma ", "Savunma "),
    ("icra Komitesini", "İcra Komitesini"),
    ("Cumhurbaşkamna", "Cumhurbaşkanına"),
    ("Cumhurbaşkanımn", "Cumhurbaşkanının"),
    ("Bakanlığımn", "Bakanlığının"),
    ("içişleri ve Milli Savunma", "İçişleri ve Milli Savunma"),
    ("Genelkurmay Başkam ", "Genelkurmay Başkanı "),
    ("Savunma Sanayii Başkamna", "Savunma Sanayii Başkanına"),
    ("Başkamna", "Başkanına"),  # satır başına düşen artık (önceki satırdaki ön ek eşleşmez)
    ("Savunma Sanayübaşkan", "Savunma Sanayii başkan"),
    ("modem silah", "modern silah"),
    ("Modem silah", "Modern silah"),
    ("imkânlarım ", "imkânlarını "),
    ("imkanlarmı ", "imkanlarını "),
    ("kullamm ", "kullanım "),
    ("kararlan ", "kararları "),
    ("programlarım ", "programlarını "),
    ("katılımım ", "katılımını "),
    ("kaynaklarım ", "kaynaklarını "),
    ("tespit emek.", "tespit etmek."),
    ("eünek.", "etmek."),
    ("uymadığım,", "uymadığını,"),
    ("getinnek.", "getirmek."),
    ("Karamamenin", "Kararnamenin"),
    ("Karamamesi", "Kararnamesi"),
    ("Uzmam ", "Uzmanı "),
    ("sınırlarım ", "sınırlarını "),
]


def clean_ocr_line(line: str) -> str:
    """Bilinen OCR ligatür ve rakam/harf karışıklıklarını temizler."""
    text = line.strip()
    for pattern, repl in OCR_REGEX_FIXES:
        text = re.sub(pattern, repl, text)
    for src, dst in OCR_WORD_FIXES:
        text = text.replace(src, dst)
    # Çoklu boşlukları tek boşluğa indir
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text


def run_winrt_ocr_on_pdf(
    pdf_path: Path, dpi: int = 350, lang: str = "tr"
) -> list[dict[str, Any]]:
    """PDF sayfalarını yüksek DPI PNG olarak render edip Windows WinRT OCR çalıştırır."""
    doc = pymupdf.open(str(pdf_path))
    with tempfile.TemporaryDirectory(prefix="mevzuat_ocr_") as tmpdir:
        tmp = Path(tmpdir)
        for idx, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=dpi)
            pix.save(str(tmp / f"page_{idx:03d}.png"))

        ps_path = tmp / "run_ocr.ps1"
        ps_path.write_text(PS_OCR_SCRIPT, encoding="utf-8")

        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_path),
                "-ImageDir",
                str(tmp),
                "-LangTag",
                lang,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"WinRT OCR failed ({proc.returncode}): {proc.stderr or proc.stdout}"
            )

        out_json = tmp / "ocr_result.json"
        raw = json.loads(out_json.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            raw = [raw]

        pages_out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw, start=1):
            raw_lines = item.get("lines") or []
            if isinstance(raw_lines, dict):
                raw_lines = [raw_lines]
            parts: list[str] = []
            first_indented = False
            for li, entry in enumerate(raw_lines):
                if isinstance(entry, dict):
                    raw_t = entry.get("text", "")
                    indented = bool(entry.get("indented", False))
                else:
                    raw_t = str(entry)
                    indented = False
                cleaned = clean_ocr_line(raw_t)
                if not cleaned:
                    continue
                if not parts:
                    first_indented = indented
                    parts.append(cleaned)
                else:
                    parts.append(("\n\n" if indented else "\n") + cleaned)
            pages_out.append(
                {
                    "page": idx,
                    "body_text": "".join(parts),
                    "starts_new_paragraph": first_indented,
                    "footnote_blocks": [],
                    "tables": [],
                    "superscript_count": 0,
                }
            )
    doc.close()
    return pages_out
