"""Модели операционных таблиц (IMPLEMENTATION_PLAN.md, раздел 3). SQLAlchemy 2.0, портативные типы:
JSON вместо ARRAY, Numeric для денег, DateTime(timezone=True) для времени."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MONEY = Numeric(18, 2)


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))          # argon2
    role: Mapped[str] = mapped_column(String(16), default="user")    # user / admin
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")   # админ может отключить аккаунт
    tour_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))        # тур по приложению пройден или закрыт

    businesses: Mapped[list[Business]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    okved_main: Mapped[str | None] = mapped_column(String(16))
    okved_extra: Mapped[list] = mapped_column(JSON, default=list)
    city_id: Mapped[str | None] = mapped_column(String(32))
    legal_form: Mapped[str | None] = mapped_column(String(8))        # ИП / ООО
    tax_regime: Mapped[str | None] = mapped_column(String(16))
    employees: Mapped[int | None] = mapped_column(Integer)
    region_code: Mapped[str | None] = mapped_column(String(8))       # ОКАТО региона из configs/cities.yaml
    onboarding: Mapped[dict] = mapped_column(JSON, default=dict)     # {"step": n, "skipped": [..], "done": bool}
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)    # демо-бизнес: читают все, менять нельзя
    opened_at: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="businesses")
    profile: Mapped[BusinessProfile | None] = relationship(back_populates="business", cascade="all, delete-orphan",
                                                           uselist=False)
    uploads: Mapped[list[Upload]] = relationship(back_populates="business", cascade="all, delete-orphan")


class BusinessProfile(Base):
    __tablename__ = "business_profile"

    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    purchase_ccy: Mapped[dict] = mapped_column(JSON, default=dict)   # доли USD/CNY/EUR/RUB
    import_share: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    cost_shares: Mapped[dict] = mapped_column(JSON, default=dict)    # закупка, логистика, аренда, ФОТ, энергия
    credit: Mapped[dict] = mapped_column(JSON, default=dict)         # сумма, ставка, плавающая?
    competitors_import_share: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    cash_balance: Mapped[Decimal | None] = mapped_column(MONEY)      # остаток денег на счёте, ₽
    cash_balance_at: Mapped[date | None] = mapped_column(Date)       # на какую дату остаток
    avg_check: Mapped[Decimal | None] = mapped_column(MONEY)         # средний чек, ₽ (необязательно)

    business: Mapped[Business] = relationship(back_populates="profile")


class Upload(Base):
    __tablename__ = "uploads"
    __table_args__ = (UniqueConstraint("business_id", "sha256", name="uq_upload_business_sha"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))     # sales, purchases, expenses, bank_statement, ofd
    filename: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="new")
    rows: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)            # период данных, счёт, замечания парсера
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    business: Mapped[Business] = relationship(back_populates="uploads")


class BusinessSeries(Base):
    __tablename__ = "business_series"
    __table_args__ = (UniqueConstraint("business_id", "metric", "period", name="uq_business_series"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    metric: Mapped[str] = mapped_column(String(64))   # выручка, чеки, средний чек, себестоимость…
    period: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(MONEY)
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("uploads.id", ondelete="SET NULL"))


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16), default="info")
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str | None] = mapped_column(Text)
    amount_rub: Mapped[Decimal | None] = mapped_column(MONEY)
    action: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Action(Base):
    __tablename__ = "actions"
    __table_args__ = (Index("ix_actions_business_status", "business_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    effect_rub: Mapped[Decimal | None] = mapped_column(MONEY)
    due: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="open")     # open / done / snoozed / dismissed / obsolete
    # этап 9 (рекомендации): поля заполняет engine/advice; у записей налогового модуля они пустые, пока их не дополнит движок
    category: Mapped[str | None] = mapped_column(String(32))
    urgency: Mapped[str | None] = mapped_column(String(16))             # сейчас / в этом месяце / в квартале
    text: Mapped[str | None] = mapped_column(Text)                     # «что случится → сколько ₽ → что сделать»
    effect_low: Mapped[Decimal | None] = mapped_column(MONEY)
    effect_high: Mapped[Decimal | None] = mapped_column(MONEY)
    priority: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    explanation: Mapped[dict | None] = mapped_column(JSON)             # факты с источниками, использованные правилом
    snoozed_until: Mapped[date | None] = mapped_column(Date)
    status_reason: Mapped[str | None] = mapped_column(Text)            # причина «Не актуально»
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=_now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Job(Base):
    """Очередь задач в базе (без Redis на старте)."""
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_run_after", "status", "run_after"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(64))
    object: Mapped[str | None] = mapped_column(String(255))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    ip: Mapped[str | None] = mapped_column(String(64))


class UserSession(Base):
    """Серверная сессия входа: в базе только хэш токена, сам токен лежит в cookie у пользователя."""
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))


class PasswordReset(Base):
    """Одноразовый токен сброса пароля (хэш токена, срок – 1 час)."""
    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaxRuleReview(Base):
    """Очередь изменений налогового законодательства: закон или законопроект, который меняет Налоговый кодекс.
    Правила (configs/tax_rules) правит человек; здесь он отмечает, что с пунктом сделано."""
    __tablename__ = "tax_rule_reviews"
    __table_args__ = (UniqueConstraint("kind", "ref", name="uq_tax_review_ref"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))                     # law (pravo.gov.ru) / bill (СОЗД)
    ref: Mapped[str] = mapped_column(String(64))                     # номер опубликования или номер законопроекта
    number: Mapped[str | None] = mapped_column(String(64))           # 425-ФЗ / 37773-9
    title: Mapped[str] = mapped_column(Text)
    published_on: Mapped[date | None] = mapped_column(Date, index=True)
    url: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)   # new / reviewed / applied / ignored
    reviewer: Mapped[str | None] = mapped_column(String(320))
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class NotificationPref(Base):
    """Настройки уведомлений пользователя: каналы, частота, тихие часы, виды сообщений, привязка Telegram."""
    __tablename__ = "notification_prefs"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    channels: Mapped[dict] = mapped_column(JSON, default=dict)            # {"in_app": true, "email": false, "telegram": false}
    frequency: Mapped[str] = mapped_column(String(16), default="daily")   # instant / daily / weekly
    quiet_from: Mapped[str | None] = mapped_column(String(5))             # «22:00»; пусто – тихих часов нет
    quiet_to: Mapped[str | None] = mapped_column(String(5))               # «08:00»
    tz_offset_min: Mapped[int] = mapped_column(Integer, default=180, server_default="180")   # смещение от UTC, мин (Москва)
    kinds: Mapped[list] = mapped_column(JSON, default=list)               # включённые виды: advice, event, tax
    telegram_chat_id: Mapped[str | None] = mapped_column(String(32))
    telegram_code_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    telegram_code_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_digest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class NotificationDelivery(Base):
    """Что и куда уже отправлено: защита от повторов (alert_id + channel) и счётчик для ограничения частоты."""
    __tablename__ = "notification_deliveries"
    __table_args__ = (Index("ix_deliv_user_channel_at", "user_id", "channel", "at"),
                      UniqueConstraint("alert_id", "user_id", "channel", name="uq_deliv_alert_channel"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(16))                      # email / telegram
    status: Mapped[str] = mapped_column(String(16), default="sent")       # sent / dup / failed
    mode: Mapped[str] = mapped_column(String(16), default="instant")      # instant / digest
    dedupe_key: Mapped[str | None] = mapped_column(String(64), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Report(Base):
    """Ежемесячный PDF-отчёт по бизнесу. Файл лежит в reports/business/<business_id>/."""
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    period: Mapped[date] = mapped_column(Date)                            # первый день месяца, за который отчёт
    status: Mapped[str] = mapped_column(String(16), default="queued")     # queued / ready / failed
    filename: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    pages: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = ["Action", "Alert", "AuditLog", "Base", "Business", "BusinessProfile", "BusinessSeries", "Job",
           "NotificationDelivery", "NotificationPref", "PasswordReset", "Report", "TaxRuleReview", "Upload", "User",
           "UserSession"]
