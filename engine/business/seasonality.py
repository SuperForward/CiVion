"""Сезонный профиль ниши и города: множитель выручки по месяцам года (среднее = 1).

Этап 6: профиль считает engine.niches.season (поисковый интерес Google Trends, календарные приоры, погода города,
собственная история бизнеса); здесь – тонкая обёртка с прежним интерфейсом. Нет данных по нише – профиль плоский
с честной пометкой источника."""

from __future__ import annotations

import pandas as pd

from engine.niches.season import FLAT_SOURCE, SeasonalProfile
from engine.niches.season import profile as _profile

__all__ = ["FLAT_SOURCE", "SeasonalProfile", "seasonal_profile"]


def seasonal_profile(okved: str | None, city_id: str | None, own: pd.Series | None = None) -> SeasonalProfile:
    """Профиль сезонности для ОКВЭД и города; own – месячная выручка бизнеса (≥ 12 мес. усиливают профиль собственной сезонностью)."""
    return _profile(okved, city_id, own)
