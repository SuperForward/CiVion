"""VAR и байесовский VAR (BVAR, приор Миннесоты) для национального блока: ИПЦ, ключевая ставка, курс (+ Brent).

BVAR – в замкнутом виде на numpy. Каждое уравнение i: y_i,t = c + sum_l A_l y_t-l + e. Приор для коэффициентов
независимый нормальный:
  среднее – 0 (ряд с «шагом случайного блуждания» из rw: 1 при первом собственном лаге);
  стандартное отклонение при лаге l переменной j в уравнении i:
      lam * (s_i / s_j) / l**decay           для j = i (собственные лаги),
      lam * theta * (s_i / s_j) / l**decay   для j != i (чужие лаги сильнее стянуты к нулю, theta < 1);
  константа – почти неинформативная.
s_i – стандартное отклонение остатка AR(1) ряда i (в стандартизованных данных). Апостериорное среднее –
гребневая регрессия с этими весами: (X'X/s_i^2 + D^-1)^-1 (X'y/s_i^2 + D^-1 b0). Чем меньше lam, тем ближе
BVAR к набору одномерных моделей с постоянным средним (для приростов) или случайным блужданием (для rw).
"""

from __future__ import annotations

import numpy as np


def _lag_matrix(Y: np.ndarray, p: int) -> tuple[np.ndarray, np.ndarray]:
    T, n = Y.shape
    X = np.column_stack([np.ones(T - p)] + [Y[p - lg:T - lg] for lg in range(1, p + 1)])
    return X, Y[p:]


def bvar_fit(Y: np.ndarray, lags: int = 2, lam: float = 0.2, theta: float = 0.5, decay: float = 1.0,
             rw: list[bool] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Y: T x n (уже стандартизованные столбцы). Возвращает коэффициенты B ((1 + n*lags) x n), σ_i, и приор-σ."""
    T, n = Y.shape
    rw = rw or [False] * n
    sig = np.empty(n)
    for i in range(n):                                      # остаток AR(1) по каждому ряду
        y, x = Y[1:, i], np.column_stack([np.ones(T - 1), Y[:-1, i]])
        b = np.linalg.lstsq(x, y, rcond=None)[0]
        sig[i] = max(np.std(y - x @ b, ddof=2), 1e-6)
    X, Z = _lag_matrix(Y, lags)
    k = X.shape[1]
    B = np.zeros((k, n))
    for i in range(n):
        b0 = np.zeros(k)
        sd = np.empty(k)
        sd[0] = 1e3                                         # константа: почти неинформативный приор
        for lg in range(1, lags + 1):
            for j in range(n):
                idx = 1 + (lg - 1) * n + j
                sd[idx] = lam * (sig[i] / sig[j]) / lg ** decay * (1.0 if j == i else theta)
                if j == i and lg == 1 and rw[i]:
                    b0[idx] = 1.0
        D_inv = np.diag(1.0 / sd ** 2)
        A = X.T @ X / sig[i] ** 2 + D_inv
        rhs = X.T @ Z[:, i] / sig[i] ** 2 + D_inv @ b0
        B[:, i] = np.linalg.solve(A, rhs)
    return B, sig, Z - X @ B


def _iterate(B: np.ndarray, Y: np.ndarray, lags: int, horizon: int) -> np.ndarray:
    n = Y.shape[1]
    hist = [Y[-lg] for lg in range(1, lags + 1)]              # hist[0] – последнее наблюдение
    out = []
    for _ in range(horizon):
        x = np.concatenate([[1.0], *hist])
        y = x @ B
        out.append(y)
        hist = [y] + hist[:-1]
    return np.array(out).reshape(horizon, n)


def bvar_forecast(data: np.ndarray, horizon: int, lags: int = 2, lam: float = 0.2, theta: float = 0.5,
                  decay: float = 1.0, rw: list[bool] | None = None) -> np.ndarray:
    """Прогноз BVAR всех переменных: массив horizon x n в исходных единицах."""
    mu, sd = data.mean(axis=0), data.std(axis=0)
    sd = np.where(sd > 0, sd, 1.0)
    Y = (data - mu) / sd
    B, _, _ = bvar_fit(Y, lags, lam, theta, decay, rw)
    return _iterate(B, Y, lags, horizon) * sd + mu


def var_forecast(data: np.ndarray, horizon: int, max_lags: int = 3) -> np.ndarray:
    """Обычный VAR из statsmodels, порядок по AIC (1…max_lags); ключевая ставка и курс – в тех же единицах."""
    import warnings

    from statsmodels.tsa.api import VAR
    n = data.shape[1]
    max_lags = max(1, min(max_lags, (len(data) - 1) // (n + 2)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = VAR(data).fit(maxlags=max_lags, ic="aic", trend="c")
        k = max(res.k_ar, 1)
        return res.forecast(data[-k:], horizon)
