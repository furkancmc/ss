"""Duraklat / Devam / Durdur kontrolü.

`ops/control.json` dosyasındaki `{"cmd": "run" | "pause" | "stop"}` değeri okunur.
LLM istemcilerinin `chat_json` çağrıları başında `check_control()` çağrılır:
  - run   -> hiçbir şey olmaz
  - pause -> `run` olana kadar bekler (çağrı gönderilmez, yazılmış satırlar kaybolmaz)
  - stop  -> StopRequested fırlatır; orkestratör temiz çıkar, `--resume` ile devam edilir
Dosya yoksa ya da bozuksa `run` kabul edilir.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CONTROL_PATH = ROOT_DIR / "ops" / "control.json"


class StopRequested(Exception):
    """Kullanıcı panelden ya da dosyadan durdurma istedi."""


def read_cmd() -> str:
    try:
        cmd = json.loads(CONTROL_PATH.read_text(encoding="utf-8")).get("cmd", "run")
    except (OSError, ValueError):
        return "run"
    return cmd if cmd in ("run", "pause", "stop") else "run"


def write_cmd(cmd: str, path: Path | None = None) -> None:
    if cmd not in ("run", "pause", "stop"):
        raise ValueError(f"Geçersiz komut: {cmd}")
    path = path if path is not None else CONTROL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"cmd": cmd, "ts": time.time()}), encoding="utf-8")
    tmp.replace(path)


def check_control(poll_seconds: float = 2.0) -> None:
    """`pause` iken bekler, `stop` iken StopRequested fırlatır."""
    cmd = read_cmd()
    while cmd == "pause":
        time.sleep(poll_seconds)
        cmd = read_cmd()
    if cmd == "stop":
        raise StopRequested("Durdurma istendi (ops/control.json)")
