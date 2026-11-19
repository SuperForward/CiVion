"""Графики отчёта: встроенный SVG (светлая печатная тема CiVion), без JavaScript и внешних файлов."""

from __future__ import annotations

from html import escape

INK, MUTED, GRID = "#1b2233", "#6a7488", "#e3e7ee"
ACCENT, BAND, LOSS, GAIN = "#2f6fb0", "#2f6fb02e", "#c0463a", "#2b8a57"
MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]


def _num(v):
    """Число или None (пустое, неопределённое значение шаблона и нечисловое – None)."""
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError, Exception):      # noqa: BLE001  jinja2.Undefined бросает собственное исключение
        return None


def rub(v) -> str:
    """1 579 950 ₽"""
    v = _num(v)
    if v is None:
        return "н/д"
    return f"{round(float(v)):,}".replace(",", " ").replace("-", "−") + " ₽"


def mln(v) -> str:
    """1,58 млн ₽ (для крупных сумм) или тыс. ₽"""
    v = _num(v)
    if v is None:
        return "н/д"
    x = float(v)
    if abs(x) >= 1_000_000:
        return f"{x / 1_000_000:.2f}".replace(".", ",").replace("-", "−") + " млн ₽"
    return f"{x / 1000:.0f}".replace("-", "−") + " тыс. ₽"


def pct(v, digits: int = 0) -> str:
    v = _num(v)
    return "н/д" if v is None else f"{v * 100:.{digits}f}%".replace(".", ",")


def month_label(iso, short: bool = True) -> str:
    """«ноя 26» / «ноя 2026»; для пустого или непонятного значения – «—»."""
    try:
        y, m = int(str(iso)[:4]), int(str(iso)[5:7])
        if not 1 <= m <= 12:
            return "—"
    except (TypeError, ValueError):
        return "—"
    return f"{MONTHS[m - 1]} {str(y)[2:]}" if short else f"{MONTHS[m - 1]} {y}"


def _short_money(v: float) -> str:
    a = abs(v)
    s = f"{v / 1_000_000:.1f} млн" if a >= 1_000_000 else f"{v / 1000:.0f} тыс."
    return s.replace(".", ",").replace("-", "−")


def fan_chart(history: list[tuple[str, float]], forecast: list[dict], width: int = 720, height: int = 250,
              zero_line: bool = False) -> str:
    """Линия истории и веер прогноза P10–P90 с линией P50. history – [(YYYY-MM-DD, значение)], forecast – [{period,p10,p50,p90}]."""
    if not history and not forecast:
        return ""
    ml, mr, mt, mb = 64, 14, 12, 28
    pw, ph = width - ml - mr, height - mt - mb
    n = len(history) + len(forecast)
    vals = [v for _, v in history] + [p[k] for p in forecast for k in ("p10", "p50", "p90") if p.get(k) is not None]
    lo, hi = min(vals + ([0] if zero_line else [])), max(vals + ([0] if zero_line else []))
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    pad = (hi - lo) * 0.08
    lo, hi = lo - pad, hi + pad

    def X(i: int) -> float:
        return ml + (pw * i / max(n - 1, 1))

    def Y(v: float) -> float:
        return mt + ph * (1 - (v - lo) / (hi - lo))

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" role="img" '
           f'font-family="Segoe UI, Arial, sans-serif" font-size="10.5">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        y = Y(v)
        out.append(f'<line x1="{ml}" x2="{width - mr}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>'
                   f'<text x="{ml - 6}" y="{y + 3.5:.1f}" text-anchor="end" fill="{MUTED}">{_short_money(v)}</text>')
    if zero_line and lo < 0 < hi:
        out.append(f'<line x1="{ml}" x2="{width - mr}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" stroke="{LOSS}" stroke-dasharray="4 3"/>')
    labels = [p for p, _ in history] + [p["period"] for p in forecast]
    step = max(1, n // 9)
    for i in range(0, n, step):
        out.append(f'<text x="{X(i):.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">{month_label(labels[i])}</text>')
    h = len(history)
    if forecast:
        pts_hi = [(X(h + j), Y(p["p90"])) for j, p in enumerate(forecast) if p.get("p90") is not None]
        pts_lo = [(X(h + j), Y(p["p10"])) for j, p in enumerate(forecast) if p.get("p10") is not None]
        start = [(X(h - 1), Y(history[-1][1]))] if history else []
        poly = start + pts_hi + list(reversed(pts_lo)) + start
        out.append(f'<polygon points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in poly)}" fill="{BAND}"/>')
        line = start + [(X(h + j), Y(p["p50"])) for j, p in enumerate(forecast) if p.get("p50") is not None]
        out.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in line)}" fill="none" stroke="{ACCENT}" '
                   f'stroke-width="2" stroke-dasharray="6 3"/>')
    if history:
        out.append(f'<polyline points="{" ".join(f"{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(history))}" '
                   f'fill="none" stroke="{INK}" stroke-width="1.8"/>')
    out.append("</svg>")
    return "".join(out)


def season_bars(factors: list[float], peaks: list[int], troughs: list[int], current_month: int, width: int = 720,
                height: int = 170) -> str:
    """Столбцы сезонных коэффициентов по месяцам (1.0 = обычный месяц); пики и провалы выделены цветом."""
    if not factors or len(factors) != 12:
        return ""
    ml, mr, mt, mb = 30, 10, 14, 24
    pw, ph = width - ml - mr, height - mt - mb
    top = max(max(factors), 1.2)
    bw = pw / 12
    y1 = mt + ph * (1 - 1 / top)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" role="img" '
           f'font-family="Segoe UI, Arial, sans-serif" font-size="10.5">',
           f'<line x1="{ml}" x2="{width - mr}" y1="{y1:.1f}" y2="{y1:.1f}" stroke="{MUTED}" stroke-dasharray="3 3"/>'
           f'<text x="{ml - 4}" y="{y1 + 3.5:.1f}" text-anchor="end" fill="{MUTED}">1,0</text>']
    for i, f in enumerate(factors):
        m = i + 1
        h = ph * f / top
        color = GAIN if m in peaks else LOSS if m in troughs else ACCENT
        x = ml + i * bw + bw * 0.14
        stroke = f' stroke="{INK}" stroke-width="1.6"' if m == current_month else ""
        out.append(f'<rect x="{x:.1f}" y="{mt + ph - h:.1f}" width="{bw * 0.72:.1f}" height="{h:.1f}" rx="2" fill="{color}"{stroke}/>')
        out.append(f'<text x="{x + bw * 0.36:.1f}" y="{mt + ph - h - 3:.1f}" text-anchor="middle" fill="{INK}">'
                   f'{f"{f:.2f}".replace(".", ",")}</text>')
        out.append(f'<text x="{x + bw * 0.36:.1f}" y="{height - 8}" text-anchor="middle" fill="{MUTED}">{MONTHS[i]}</text>')
    out.append("</svg>")
    return "".join(out)


def esc(s) -> str:
    return escape(str(s))
