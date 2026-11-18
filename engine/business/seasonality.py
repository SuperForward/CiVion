"""Сезонный профиль ниши и города: множитель выручки по месяцам года (среднее = 1).

Этап 5: данных по нишам ещё нет, поэтому профиль плоский с честной пометкой источника.
Этап 6 заполнит его по ОКВЭД и городу (Сбериндекс, Росстат), интерфейс при этом не изменится."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FLAT_SOURCE = "нет данных по нише"


@dataclass(frozen=True)
class SeasonalProfile:
    factors: np.ndarray        # длина 12, индекс 0 – январь; среднее 1
    source: str

    def factor(self, month: int) -> float:
        return float(self.factors[month - 1])

    @property
    def is_flat(self) -> bool:
        return bool(np.allclose(self.factors, 1.0))


def seasonal_profile(okved: str | None, city_id: str | None) -> SeasonalProfile:
    """Профиль сезонности для ОКВЭД и города. Пока плоский (source = «нет данных по нише»)."""
    return SeasonalProfile(np.ones(12), FLAT_SOURCE)
