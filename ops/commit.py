"""Her aşama sonunda commit+push isteği: yalnızca Hydrogen (agy) çalıştırır, Claude eki yoktur.

Akış: `request_commit()` ops/next_commit.json + mesaj dosyasını yazar, agy'ye (gemini-4-hydrogen-low)
`ops/commit_stage.ps1` komutunu birebir izinle çalıştırtır, sonra `git log` ile sonucu doğrular.
Başarısızlıkta RuntimeError fırlatır: akış sessizce devam etmez, panelde hata olarak görünür.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
OPS = ROOT_DIR / "ops"
SETTINGS = OPS / "settings_commit.json"
SCRIPT = OPS / "commit_stage.ps1"
MODEL = "gemini-4-hydrogen-low"


def _git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT_DIR, capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip()


def has_changes(paths: list[str]) -> bool:
    return bool(_git("status", "--porcelain", "--", *paths))


def request_commit(subject: str, body: str, paths: list[str], attempts: int = 2) -> str:
    """Değişiklik varsa commit+push ister. Döner: yeni commit kısa kimliği ya da 'NOTHING'."""
    if not has_changes(paths):
        return "NOTHING"
    OPS.mkdir(exist_ok=True)
    msg_file = OPS / "next_commit_message.txt"
    msg_file.write_text(f"{subject}\n\n{body}\n", encoding="utf-8")
    (OPS / "next_commit.json").write_text(
        json.dumps({"paths": paths, "message_file": str(msg_file)}, ensure_ascii=False), encoding="utf-8"
    )
    before = _git("rev-parse", "HEAD")
    prompt = (
        "Tam olarak su komutu calistir, hicbir parametre ekleme veya degistirme, baska komut calistirma: "
        f"powershell -NoProfile -ExecutionPolicy Bypass -File {SCRIPT}   Sonra komutun ciktisini aynen yaz."
    )
    for i in range(1, attempts + 1):
        subprocess.run(
            ["agy", "--model", MODEL, "--mode", "accept-edits", "--settings", str(SETTINGS), "-p", prompt,
             "--print-timeout", "240s"],
            cwd=ROOT_DIR, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
        after = _git("rev-parse", "HEAD")
        if after != before and _git("log", "-1", "--format=%s") == subject:
            # push doğrula
            _git("fetch", "-q", "origin")
            if _git("rev-parse", "HEAD") == _git("rev-parse", "origin/main"):
                return _git("rev-parse", "--short", "HEAD")
        time.sleep(5)
    raise RuntimeError(f"Hydrogen commit/push başarısız: {subject}")
