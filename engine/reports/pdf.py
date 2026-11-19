"""Печать HTML в PDF headless-браузером (Edge или Chrome/Chromium): `--headless --print-to-pdf`.

Браузер ищется так: переменная CIVION_BROWSER, затем стандартные пути Windows (Edge, Chrome), затем chromium / google-chrome
в PATH (Docker-образ ставит chromium). Для каждого запуска создаётся временный профиль, чтобы не мешать открытому браузеру."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger("reports.pdf")
WIN_CANDIDATES = [
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
]
LINUX_NAMES = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "microsoft-edge", "chrome"]


class PdfError(RuntimeError):
    pass


def find_browser() -> str | None:
    env = os.environ.get("CIVION_BROWSER", "").strip()
    if env and Path(env).exists():
        return env
    if sys.platform == "win32":
        for c in WIN_CANDIDATES:
            p = os.path.expandvars(c)
            if "%" not in p and Path(p).exists():
                return p
    for n in LINUX_NAMES:
        p = shutil.which(n)
        if p:
            return p
    return None


def count_pages(pdf: Path) -> int:
    """Число страниц: объекты /Type /Page в файле (генератор Skia не прячет их в сжатых потоках)."""
    data = pdf.read_bytes()
    n = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))
    if n:
        return n
    m = re.findall(rb"/Count\s+(\d+)", data)
    return max((int(x) for x in m), default=0)


def html_to_pdf(html_path: Path, pdf_path: Path, timeout: int = 120) -> int:
    """Сохранить PDF. -> число страниц."""
    exe = find_browser()
    if exe is None:
        raise PdfError("Не найден браузер для печати PDF (Edge, Chrome или Chromium). Задайте путь в CIVION_BROWSER.")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="civion-pdf-", ignore_cleanup_errors=True) as profile:
        args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                f"--user-data-dir={profile}", "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_path}"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args.append("--no-sandbox")            # в Docker процесс идёт от root; контейнер сам изолирует браузер
        args.append(html_path.resolve().as_uri())
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        # новый headless-режим Edge/Chrome может вернуть управление раньше, чем запишет файл: ждём файл и его стабильный размер
        deadline = time.monotonic() + timeout
        last = -1
        while time.monotonic() < deadline:
            time.sleep(0.5)
            size = pdf_path.stat().st_size if pdf_path.exists() else -1
            if size > 1000 and size == last and proc.poll() is not None:
                break
            if size > 1000 and size == last and time.monotonic() > deadline - timeout + 5:
                break
            last = size
        if proc.poll() is None:
            proc.kill()          # Edge иногда не выходит после печати
            time.sleep(0.5)
    if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
        raise PdfError("Браузер не создал PDF.")
    return count_pages(pdf_path)
