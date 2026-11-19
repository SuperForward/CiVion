"""python -m api [--host 127.0.0.1] [--port 8000] [--allow-write]"""

import argparse
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m api")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 – доступ из сети (например, в Docker)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--allow-write", action="store_true", help="разрешить пересчёт через API (только локально)")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("CIVION_API_WORKERS", "1")),
                    help="число процессов API (прод: 2-4 на ядро-пару; кэши и ограничитель попыток – в каждом процессе свои)")
    a = ap.parse_args()
    if a.allow_write:
        os.environ["CIVION_ALLOW_WRITE"] = "1"
    from engine.config import APP_NAME
    from engine.logs import setup_logging
    setup_logging("api", console_level=logging.INFO)
    import uvicorn
    print(f"{APP_NAME}: http://{a.host}:{a.port}   API: http://{a.host}:{a.port}/docs"
          f"   {'запись разрешена' if a.allow_write else 'только чтение'}")
    uvicorn.run("api.app:app", host=a.host, port=a.port, log_level="warning", workers=max(1, a.workers))


if __name__ == "__main__":
    main()
