"""Хранение загруженных файлов: uploads/<business_id>/<sha256>.<ext>, шифрование Fernet.

Ключ – переменная окружения UPLOAD_KEY (urlsafe base64, 32 байта; сгенерировать:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())").
В разработке без ключа генерируется data/dev_upload.key (в git не попадает) и пишется предупреждение.
В проде (CIVION_ENV=prod) без ключа – ошибка запуска: файлы клиентов нельзя хранить с временным ключом.
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from engine.config import DATA_DIR, ROOT

log = logging.getLogger("business.storage")

MAX_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = (".xlsx", ".csv", ".txt")


class StorageError(RuntimeError):
    pass


def uploads_dir() -> Path:
    return Path(os.environ.get("CIVION_UPLOADS_DIR") or (ROOT / "uploads"))


def _dev_key_path() -> Path:
    return Path(os.environ.get("CIVION_DEV_KEY_FILE") or (DATA_DIR / "dev_upload.key"))


def get_fernet() -> Fernet:
    key = os.environ.get("UPLOAD_KEY", "").strip()
    if key and key != "change-me":
        try:
            return Fernet(key.encode())
        except ValueError as e:
            raise StorageError("UPLOAD_KEY задан неверно: нужен ключ Fernet (32 байта в base64)") from e
    if os.environ.get("CIVION_ENV", "dev").lower() == "prod":
        raise StorageError("В проде нужно задать UPLOAD_KEY (ключ шифрования загруженных файлов)")
    p = _dev_key_path()
    if p.exists():
        return Fernet(p.read_bytes().strip())
    p.parent.mkdir(parents=True, exist_ok=True)
    k = Fernet.generate_key()
    p.write_bytes(k)
    log.warning("upload_key_generated  UPLOAD_KEY не задан, ключ для разработки создан в %s (не коммитить)", p)
    return Fernet(k)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ext_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def file_path(business_id: int, sha: str, ext: str) -> Path:
    return uploads_dir() / str(int(business_id)) / f"{sha}{ext}"


def save(business_id: int, sha: str, ext: str, data: bytes) -> Path:
    p = file_path(business_id, sha, ext)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(get_fernet().encrypt(data))
    return p


def load(business_id: int, sha: str, ext: str) -> bytes:
    p = file_path(business_id, sha, ext)
    try:
        return get_fernet().decrypt(p.read_bytes())
    except FileNotFoundError as e:
        raise StorageError("файл не найден в хранилище") from e
    except InvalidToken as e:
        raise StorageError("файл не удалось расшифровать (изменился ключ UPLOAD_KEY?)") from e


def remove(business_id: int, sha: str, ext: str) -> None:
    p = file_path(business_id, sha, ext)
    try:
        p.unlink()
    except FileNotFoundError:
        pass


def rotate(old_key: str, new_key: str, root: Path | None = None) -> int:
    """Перешифровать все загруженные файлы новым ключом (ротация UPLOAD_KEY). Файл заменяется атомарно, только если старым
    ключом он расшифровался. -> число перешифрованных файлов."""
    old, new = Fernet(old_key.encode()), Fernet(new_key.encode())
    n = 0
    for p in (root or uploads_dir()).rglob("*"):
        if p.is_file() and p.suffix in ALLOWED_EXT:
            data = old.decrypt(p.read_bytes())          # InvalidToken – остановка: файл не тронут
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_bytes(new.encrypt(data))
            os.replace(tmp, p)
            n += 1
    return n


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Ротация ключа шифрования загрузок: python -m engine.business.storage rotate --old KEY --new KEY")
    ap.add_argument("cmd", choices=["rotate"])
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    a = ap.parse_args()
    print(f"перешифровано файлов: {rotate(a.old, a.new)}")
