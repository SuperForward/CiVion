"""Командная строка этапа 8: python -m engine.events.cli build | eval | score [business_id] | feed <business_id>"""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="engine.events.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="собрать ленту событий")
    sub.add_parser("eval", help="метрики классификатора на отложенной разметке")
    sc = sub.add_parser("score", help="посчитать значимость для бизнеса (или для всех)")
    sc.add_argument("business_id", nargs="?", type=int)
    fd = sub.add_parser("feed", help="показать ленту бизнеса")
    fd.add_argument("business_id", type=int)
    fd.add_argument("--top", type=int, default=10)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        from engine.events import build
        r = build.build()
        print(json.dumps({k: v for k, v in r.items() if k != "dedup_examples"}, ensure_ascii=False, indent=1, default=str))
    elif a.cmd == "eval":
        from engine.events import evaluate
        r = evaluate.evaluate()
        print(f"точность по виду {r['accuracy'] * 100:.1f}% (n={r['n_test']}); macro-F1 {r['macro_f1']:.2f}; "
              f"регионы: precision {r['regions']['precision'] * 100:.1f}%, recall {r['regions']['recall'] * 100:.1f}%")
    elif a.cmd in ("score", "feed"):
        from db.session import SessionLocal
        from engine.events import service
        db = SessionLocal()
        try:
            if a.cmd == "score":
                from sqlalchemy import select

                from db.models import Business
                ids = [a.business_id] if a.business_id else list(db.scalars(select(Business.id)))
                for bid in ids:
                    print(bid, service.score_business(db, bid))
            else:
                feed = service.feed(db, a.business_id, limit=a.top, sort="relevance")
                for it in feed["items"]:
                    print(f"{it['relevance']:.2f}  [{it['kind_name']}] {it['title']}\n      → {it['impact']['text']}")
        finally:
            db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
