"""Админка (только роль admin): свежесть источников, запуски воркера, дрейф точности макромоделей, очередь задач, пользователи.

GET   /api/admin/overview            всё одним ответом; сбой раздела не ломает остальные (в разделе поле error)
POST  /api/admin/jobs/{id}/retry     вернуть упавшую задачу в очередь
PATCH /api/admin/users/{id}          {is_active}: отключить или включить аккаунт (сессии отключённого закрываются)
Очередь налоговых изменений – в api/taxes.py (/api/admin/tax-reviews). О пользователях – только почта, роль, даты."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from api.auth import _audit, client_ip, get_db
from api.businesses import csrf_unsafe
from api.taxes import require_admin
from db.models import Business, Job, User, UserSession

log = logging.getLogger("api.admin")
router = APIRouter(prefix="/api/admin", tags=["админка"], dependencies=[Depends(csrf_unsafe)])
DRIFT_WARN = 0.25           # рост MAE больше 25% к прошлому запуску – тревога (порог из этапа 3)
SERVICE_EMAILS = ("guest@civion.invalid", "demo@civion.invalid")


def _iso(v) -> str | None:
    if v is None or str(v) == "NaT":
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _section(fn):
    try:
        return fn()
    except Exception as e:      # noqa: BLE001
        log.warning("admin_section_failed  %s: %s", getattr(fn, "__name__", "?"), e)
        return {"error": f"{type(e).__name__}: {e}"[:300]}


def sources() -> list[dict]:
    from engine.sources import status
    return [{"source": r["source"], "status": r["status"], "last_success": _iso(r["last_success"]), "next_expected": _iso(r["next_expected"]),
             "rows": r["rows"], "series": r["series"], "error": (r["error"] or "")[:300]} for r in status.rows()]


def runs() -> dict:
    from engine import store
    rs = store.last_runs(10)
    items = [{"id": r["id"], "trigger": r["trigger"], "status": r["status"], "started": r["started"], "finished": r["finished"],
              "message": r["message"], "failed_steps": [s["step"] for s in r["steps"] if s["status"] not in ("ok", "skipped", "warning")]}
             for r in rs]
    return {"items": items, "failed": [i for i in items if i["status"] not in ("ok", "warning")]}


def macro_drift() -> dict:
    """MAE лучшей модели каждой цели на горизонте 1: последний запуск и предыдущий."""
    from engine.macro import panel as P
    con = P.connect(retries=4)
    try:
        df = con.execute("select target_id, model, horizon, mae, run_id from model_metrics where horizon = 1 and mae is not null").fetchdf()
    finally:
        con.close()
    if df.empty:
        return {"items": [], "latest_run": None, "previous_run": None, "warn_share": DRIFT_WARN}
    run_ids = sorted(df["run_id"].unique(), reverse=True)
    latest, prev = run_ids[0], (run_ids[1] if len(run_ids) > 1 else None)
    out = []
    for tid, g in df[df["run_id"] == latest].groupby("target_id"):
        best = g.sort_values("mae").iloc[0]
        row = {"target": tid, "model": best["model"], "mae": float(best["mae"]), "prev_mae": None, "drift": None, "alert": False}
        if prev is not None:
            p = df[(df["run_id"] == prev) & (df["target_id"] == tid) & (df["model"] == best["model"])]
            if len(p) and float(p["mae"].iloc[0]) > 0:
                row["prev_mae"] = float(p["mae"].iloc[0])
                row["drift"] = row["mae"] / row["prev_mae"] - 1
                row["alert"] = row["drift"] > DRIFT_WARN
        out.append(row)
    out.sort(key=lambda r: -(r["drift"] if r["drift"] is not None else -9))
    return {"items": out, "latest_run": latest, "previous_run": prev, "warn_share": DRIFT_WARN}


def jobs_info(db: Session) -> dict:
    counts = {s: n for s, n in db.execute(select(Job.status, func.count()).group_by(Job.status)).all()}
    failed = db.scalars(select(Job).where(Job.status == "failed").order_by(Job.id.desc()).limit(20)).all()
    return {"counts": {s: int(counts.get(s, 0)) for s in ("queued", "running", "done", "failed")},
            "failed": [{"id": j.id, "kind": j.kind, "payload": j.payload, "attempts": j.attempts, "error": (j.error or "")[:500],
                        "finished_at": _iso(j.finished_at)} for j in failed]}


def users_info(db: Session) -> dict:
    real = ~User.email.in_(SERVICE_EMAILS)
    total = db.scalar(select(func.count()).select_from(User).where(real)) or 0
    since = datetime.now(UTC) - timedelta(days=30)
    by_day: dict[str, int] = {}
    for created in db.scalars(select(User.created_at).where(real, User.created_at >= since)):
        k = created.date().isoformat()
        by_day[k] = by_day.get(k, 0) + 1
    rows = db.scalars(select(User).where(real).order_by(User.id.desc()).limit(100)).all()
    return {"total": total, "active": sum(1 for u in rows if u.is_active), "registrations_per_day": [
        {"day": d, "count": c} for d, c in sorted(by_day.items())],
        "items": [{"id": u.id, "email": u.email, "role": u.role, "is_active": bool(u.is_active), "created_at": _iso(u.created_at)} for u in rows],
        "businesses": db.scalar(select(func.count()).select_from(Business).where(Business.is_demo.is_(False))) or 0}


@router.get("/overview", summary="Сводка админки")
def overview(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return {"sources": _section(sources), "runs": _section(runs), "macro_drift": _section(macro_drift),
            "jobs": _section(lambda: jobs_info(db)), "users": _section(lambda: users_info(db)),
            "generated_at": datetime.now(UTC).isoformat()}


@router.post("/jobs/{job_id}/retry", summary="Повторить упавшую задачу")
def retry_job(job_id: int, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    j = db.get(Job, job_id)
    if j is None or j.status != "failed":
        raise HTTPException(404, "Упавшая задача не найдена.")
    j.status, j.attempts, j.error, j.run_after, j.finished_at, j.started_at = "queued", 0, None, datetime.now(UTC), None, None
    _audit(db, "admin_job_retry", client_ip(request), user.id, str(job_id))
    db.commit()
    return {"ok": True, "jobs": jobs_info(db)}


class UserPatch(BaseModel):
    is_active: bool


@router.patch("/users/{user_id}", summary="Отключить или включить аккаунт")
def patch_user(user_id: int, body: UserPatch, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if u is None or u.email in SERVICE_EMAILS:
        raise HTTPException(404, "Пользователь не найден.")
    if u.id == user.id:
        raise HTTPException(409, "Нельзя отключить собственный аккаунт.")
    u.is_active = body.is_active
    if not body.is_active:
        db.execute(delete(UserSession).where(UserSession.user_id == u.id))
    _audit(db, "admin_user_activate" if body.is_active else "admin_user_deactivate", client_ip(request), user.id, str(u.id))
    db.commit()
    return {"ok": True, "id": u.id, "is_active": bool(u.is_active)}

