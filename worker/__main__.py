"""Воркер: пересчёт по расписанию и вручную. Справка: python -m worker -h"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import store  # noqa: E402
from engine.config import ROOT  # noqa: E402
from worker import runner, snapshot  # noqa: E402


PANEL_SOURCE = "https://sberindex.ru/ru/dashboards/potrebitelskie-beznalicnye-rashody-na-urovne-munizipalnyh-obrazovanij"


def panel_age() -> str | None:
    """Свежесть панели расходов: последний месяц и сколько месяцев прошло.
    Новые месяцы СберИндекс выкладывает выгрузкой на странице набора
    (PANEL_SOURCE) – их надо скачать вручную в data/raw/. На 2026-10 там
    по-прежнему январь 2023 – декабрь 2024."""
    import pandas as pd
    f = ROOT / "data/processed/spending_mo.parquet"
    if not f.exists():
        return None
    last = pd.read_parquet(f, columns=["date"])["date"].max()
    now = pd.Timestamp.today()
    months = (now.year - last.year) * 12 + now.month - last.month
    return (f"панель расходов по {last:%Y-%m}, прошло {months} мес." +
            (f" – проверьте новую выгрузку: {PANEL_SOURCE}" if months > 3 else ""))


def _status() -> None:
    print(f"данные опубликованы: {store.published_at() or 'ещё нет'}")
    age = panel_age()
    if age:
        print(age)
    print(f"пересчёт идёт сейчас: {'да' if runner.is_busy() else 'нет'}")
    print("\nшаги:")
    for s in runner.plan(runner.load_pipeline()):
        print(f"  {s['name']:<18} {s['group']:<6} {s['action']:<4} {s['why']}")
    print("\nисточники данных (свежесть):")
    from engine.sources import status
    print(status.format_table(status.rows()))
    print("\nпоследние запуски:")
    for r in store.last_runs(5):
        print(f"  #{r['id']} {r['started']} {r['trigger']:<8} {r['status']:<8} {r['message'] or ''}")


def _install_task() -> None:
    """Задача Планировщика Windows: воркер стартует при входе в систему.
    Интервал проверок задаётся в configs/pipeline.yaml → schedule."""
    import subprocess
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    action = f'cmd /c cd /d "{ROOT}" && "{exe}" -m worker loop'
    subprocess.run(["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/TN", "CiVionWorker",
                    "/TR", action, "/RL", "LIMITED"], check=True)
    print("готово: воркер будет стартовать при входе в Windows (удалить: "
          "schtasks /Delete /TN CiVionWorker /F)")


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m worker", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="пересчитать устаревшее (ручной запуск)")
    r.add_argument("--force", action="store_true", help="пересчитать всё, даже актуальное")
    r.add_argument("--heavy", action="store_true", help="включить тяжёлые шаги (горизонты)")
    r.add_argument("--fetch", action="store_true", help="сначала скачать свежие данные из интернета")
    r.add_argument("--steps", default="", help="только эти шаги, через запятую")
    r.add_argument("--trigger", default="manual", help=argparse.SUPPRESS)
    jb = sub.add_parser("jobs", help="разбирать очередь задач бизнеса (разбор файлов, прогноз бизнеса, ночной пересчёт)")
    jb.add_argument("--once", action="store_true", help="выполнить готовые задачи и выйти")
    jb.add_argument("--poll", type=float, default=2.0, help="пауза между проверками очереди, с")
    tg = sub.add_parser("telegram", help="Telegram-бот: long-poll, привязка чатов по коду (нужен TELEGRAM_BOT_TOKEN)")
    tg.add_argument("--once", action="store_true", help="один запрос getUpdates и выход")
    sub.add_parser("notify", help="разослать уведомления (письма и Telegram) один раз")
    rp = sub.add_parser("report", help="собрать PDF-отчёт бизнеса за текущий месяц")
    rp.add_argument("business_id", type=int)
    sub.add_parser("loop", help="работать по расписанию (configs/pipeline.yaml → schedule)")
    sub.add_parser("status", help="состояние шагов и последние запуски")
    sub.add_parser("publish", help="только пересобрать базу для приложения")
    sub.add_parser("adopt", help="считать текущие результаты актуальными (не пересчитывать)")
    sn = sub.add_parser("snapshot", help="снимок данных для GitHub Release")
    sn.add_argument("action", choices=["pack", "fetch"])
    sn.add_argument("--raw", action="store_true", help="pack: ещё и архив исходников")
    sn.add_argument("--url", default=None, help="fetch: адрес архива")
    sub.add_parser("install-task", help="запускать воркер при входе в Windows")
    sub.add_parser("models", help="скачать веса моделей (прогноз и новости) в data/models (~3 ГБ)")
    rl = sub.add_parser("release", help="подготовить релиз в dist/ (без публикации)")
    rl.add_argument("--raw", action="store_true", help="добавить архив исходных выгрузок")
    a = ap.parse_args()
    from engine.logs import setup_logging
    setup_logging("worker")
    import logging
    logging.getLogger("worker").info("cli  %s", " ".join(sys.argv[1:]))

    if a.cmd == "run":
        only = [s for s in a.steps.split(",") if s] or None
        try:
            res = runner.run(trigger=a.trigger, force=a.force, heavy=a.heavy, fetch=a.fetch, only=only)
        except runner.Busy as e:
            raise SystemExit(str(e))
        raise SystemExit(0 if res["status"] in ("ok", "warning") else 1)
    if a.cmd == "jobs":
        from engine.business import jobs
        if a.once:
            print(f"выполнено задач: {jobs.run_pending()}")
        else:
            jobs.loop(poll=a.poll)
    elif a.cmd == "telegram":
        from db.session import SessionLocal
        from engine.notify import telegram as tgm
        if not tgm.enabled():
            raise SystemExit("Telegram-бот выключен: не задан TELEGRAM_BOT_TOKEN.")
        if a.once:
            db = SessionLocal()
            try:
                print(tgm.poll_once(db, timeout=0))
            finally:
                db.close()
        else:
            tgm.loop()
    elif a.cmd == "notify":
        from db.session import SessionLocal
        from engine.notify import dispatch
        db = SessionLocal()
        try:
            print(dispatch.run(db))
        finally:
            db.close()
    elif a.cmd == "report":
        from datetime import date

        from db.session import SessionLocal
        from engine.reports import service as rs
        db = SessionLocal()
        try:
            rep = rs.enqueue(db, a.business_id, date.today())
            rep = rs.generate(db, rep.id)
            print(f"отчёт #{rep.id}: {rep.pages} стр., {rep.size_bytes} байт, {rs.report_path(rep.business_id, rep.filename)}")
        finally:
            db.close()
    elif a.cmd == "loop":
        runner.loop()
    elif a.cmd == "status":
        _status()
    elif a.cmd == "publish":
        print(store.publish())
    elif a.cmd == "adopt":
        runner.adopt()
    elif a.cmd == "snapshot":
        if a.action == "pack":
            snapshot.pack(raw=a.raw)
        else:
            def fetch_and_adopt():
                snapshot.fetch(a.url)
                store.publish() if not store.DATA_DB.exists() else None
                runner.adopt()
            res = runner.task("snapshot", fetch_and_adopt)
            raise SystemExit(0 if res["status"] == "ok" else 1)
    elif a.cmd == "release":
        snapshot.prepare_release(raw=a.raw)
    elif a.cmd == "models":
        from engine.forecast import foundation
        foundation.download()
    elif a.cmd == "install-task":
        _install_task()


if __name__ == "__main__":
    main()
