"""Мосбиржа ISS (открытый API, ключ не нужен).

Ряды:
  moex.zcyc.<срок>y        кривая бескупонной доходности ОФЗ (срок 0,25–10 лет), % годовых, по дням
  moex.brent_front         Brent, ближайший фьючерс (непрерывный ряд): расчётная цена, USD/барр.
  moex.fx.<пара>           курсы валютных пар на бирже (средневзвешенная цена торгов TOM)
  moex.cbrf.<вал>          официальные курсы ЦБ в данных биржи (снимок за день, накапливается нашими запусками)

Кривая ОФЗ: ISS отдаёт за один запрос только один день (history-версия тяжёлая – 3 МБ за день), поэтому
raw/zcyc.csv накапливается: первый запуск добирает zcyc_backfill_days дней, дальше – по одному дню. В
выходные и праздники ответ пустой – день пропускается. Текущий (неполный) день не берётся.
Brent: у фьючерса BR-<мес>.<год> своя история, непрерывный ряд собирается из контрактов: на каждую дату
берётся действующий контракт с ближайшей экспирацией.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd

from engine.sources.base import Context, FetchResult, Source, SourceUnavailable

BASE = "https://iss.moex.com/iss"
LICENSE = "открытые данные Московской биржи (ISS), использование по условиям биржи: iss.moex.com"
MONTH_CODES = "FGHJKMNQUVXZ"
TENORS = (0.25, 0.5, 0.75, 1, 2, 3, 5, 7, 10)
FX_PAIRS = {"USD000UTSTOM": "usdrub_tom", "CNYRUB_TOM": "cnyrub_tom"}


def _tenor_id(t: float) -> str:
    return f"{t:g}".replace(".", "_") + "y"


def _block(js: dict, name: str) -> list[dict]:
    b = js.get(name) or {}
    cols = b.get("columns", [])
    return [dict(zip(cols, r, strict=False)) for r in b.get("data", [])]


class MoexSource(Source):
    name = "moex"

    # ------------------------------------------------------------ скачивание
    def _json(self, ctx: Context, path: str, **params) -> dict:
        try:
            return ctx.http.get(f"{BASE}/{path}", params={"iss.meta": "off", **params}).json()
        except ValueError as e:
            raise SourceUnavailable(f"{path}: ответ не JSON ({e})") from e

    def _history(self, ctx: Context, path: str, **params) -> list[dict]:
        """Постраничная история ISS (history.cursor: страница 100 строк)."""
        out, start = [], 0
        while True:
            js = self._json(ctx, path, start=start, **params)
            rows = _block(js, "history")
            out += rows
            cur = _block(js, "history.cursor")
            start += len(rows)
            if not rows or not cur or start >= cur[0]["TOTAL"]:
                return out

    def fetch(self, ctx: Context) -> FetchResult:
        res = FetchResult()
        for step in (self._fetch_zcyc, self._fetch_brent, self._fetch_fx, self._fetch_cbrf):
            try:
                step(ctx, res)
            except SourceUnavailable as e:
                res.notes.append(f"{step.__name__}: {e}")
        return res.require_some("Мосбиржа")

    def _fetch_zcyc(self, ctx: Context, res: FetchResult) -> None:
        f = ctx.raw_dir / "zcyc.csv"
        have = pd.read_csv(f, dtype={"tradedate": str}) if f.exists() else pd.DataFrame(columns=["tradedate", "period", "value"])
        backfill = int(ctx.params.get("zcyc_backfill_days", 120))
        last = date.fromisoformat(have["tradedate"].max()) if len(have) else ctx.today - timedelta(days=backfill)
        rows, d = [], last + timedelta(days=1)
        asked = 0
        while d < ctx.today:                     # сегодняшний день неполный – берём только завершённые
            if d.weekday() < 5:
                asked += 1
                js = self._json(ctx, "engines/stock/zcyc.json", **{"iss.only": "yearyields", "date": d.isoformat()})
                rows += [(r["tradedate"], r["period"], r["value"]) for r in _block(js, "yearyields")]
            d += timedelta(days=1)
        new = pd.DataFrame(rows, columns=["tradedate", "period", "value"])
        allr = pd.concat([have, new]).drop_duplicates(["tradedate", "period"], keep="last").sort_values(["tradedate", "period"])
        if len(allr):
            ctx.save("zcyc.csv", allr.to_csv(index=False).encode(), res)
        elif asked:
            res.notes.append("zcyc: за запрошенные дни кривой нет")

    def _fetch_brent(self, ctx: Context, res: FetchResult) -> None:
        asset = ctx.params.get("brent_assetcode", "BR")
        start = date.fromisoformat(str(ctx.params.get("history_from", "2021-01-01")))
        d = date(start.year, start.month, 1)
        end = ctx.today + timedelta(days=240)
        while d <= end:
            secid = f"{asset}{MONTH_CODES[d.month - 1]}{d.year % 10}"
            f = ctx.raw_dir / f"brent_{secid}_{d:%Y%m}.json"
            old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
            expired = old and old["rows"] and old["rows"][-1]["TRADEDATE"] < (ctx.today - timedelta(days=7)).isoformat()
            if not expired:
                rows = self._history(ctx, f"history/engines/futures/markets/forts/securities/{secid}.json",
                                     **{"from": start.isoformat(), "till": ctx.today.isoformat()})
                want = f"{asset}-{d.month}.{d:%y}"
                rows = [r for r in rows if r.get("SHORTNAME") == want]      # то же число года, но другой десяток лет – не наш контракт
                keep = [{k: r.get(k) for k in ("TRADEDATE", "SECID", "SETTLEPRICE", "CLOSE", "SHORTNAME")} for r in rows]
                if keep or old is not None:
                    ctx.save(f.name, json.dumps({"secid": secid, "rows": keep}, ensure_ascii=False).encode(), res)
            else:
                res.unchanged.append(f.name)
            d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)

    def _fetch_fx(self, ctx: Context, res: FetchResult) -> None:
        start = str(ctx.params.get("history_from", "2021-01-01"))
        for secid in FX_PAIRS:
            rows = self._history(ctx, f"history/engines/currency/markets/selt/boards/CETS/securities/{secid}.json",
                                 **{"from": start, "till": ctx.today.isoformat()})
            keep = [{"TRADEDATE": r["TRADEDATE"], "CLOSE": r["CLOSE"], "WAPRICE": r["WAPRICE"]} for r in rows]
            if keep:
                ctx.save(f"fx_{secid}.json", json.dumps({"secid": secid, "rows": keep}).encode(), res)

    def _fetch_cbrf(self, ctx: Context, res: FetchResult) -> None:
        js = self._json(ctx, "statistics/engines/currency/markets/selt/rates.json", **{"iss.only": "cbrf"})
        snap = _block(js, "cbrf")
        if not snap:
            return
        s = snap[0]
        f = ctx.raw_dir / "cbrf_rates.csv"
        have = pd.read_csv(f, dtype={"tradedate": str}) if f.exists() else pd.DataFrame(columns=["tradedate", "ccy", "value"])
        new = pd.DataFrame([(s["CBRF_USD_TRADEDATE"], "usd", s["CBRF_USD_LAST"]),
                            (s["CBRF_EUR_TRADEDATE"], "eur", s["CBRF_EUR_LAST"])], columns=["tradedate", "ccy", "value"])
        allr = pd.concat([have, new]).drop_duplicates(["tradedate", "ccy"], keep="last").sort_values(["tradedate", "ccy"])
        ctx.save("cbrf_rates.csv", allr.to_csv(index=False).encode(), res)

    # ------------------------------------------------------------ разбор
    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        d = ctx.raw_dir
        if (d / "zcyc.csv").exists():
            z = pd.read_csv(d / "zcyc.csv", dtype={"tradedate": str})
            tenors = [float(t) for t in ctx.params.get("tenors", TENORS)]
            for t, g in z[z["period"].isin(tenors)].groupby("period"):
                sid = f"moex.zcyc.{_tenor_id(t)}"
                rows += [(sid, p, v) for p, v in zip(g["tradedate"], g["value"], strict=False)]
                self.add_meta(sid, name=f"Кривая бескупонной доходности ОФЗ, срок {t:g}".replace(".", ",") + " г.",
                              unit="% годовых", freq="D", geo_level="country", geo_code="RU",
                              source_url=f"{BASE}/engines/stock/zcyc.json", license=LICENSE)
        files = sorted(d.glob("brent_*.json"))
        if files:
            parts = []
            for f in files:
                js = json.loads(f.read_text(encoding="utf-8"))
                if js["rows"]:
                    df = pd.DataFrame(js["rows"])
                    df["expiry"] = df["TRADEDATE"].max()
                    parts.append(df)
            if parts:
                allc = pd.concat(parts)
                allc["price"] = allc["SETTLEPRICE"].fillna(allc["CLOSE"])
                allc = allc.dropna(subset=["price"])
                front = allc.sort_values(["TRADEDATE", "expiry"]).drop_duplicates("TRADEDATE", keep="first")
                rows += [("moex.brent_front", p, v) for p, v in zip(front["TRADEDATE"], front["price"], strict=False)]
                self.add_meta("moex.brent_front", name="Нефть Brent, ближайший фьючерс Мосбиржи (расчётная цена)",
                              unit="USD за барр.", freq="D", geo_level="country", geo_code="RU",
                              source_url=f"{BASE}/history/engines/futures/markets/forts/securities/", license=LICENSE)
        for secid, short in FX_PAIRS.items():
            f = d / f"fx_{secid}.json"
            if f.exists():
                df = pd.DataFrame(json.loads(f.read_text(encoding="utf-8"))["rows"])
                df["v"] = df["WAPRICE"].fillna(df["CLOSE"])
                df = df.dropna(subset=["v"])
                df = df[df["v"] > 0]
                sid = f"moex.fx.{short}"
                rows += [(sid, p, v) for p, v in zip(df["TRADEDATE"], df["v"], strict=False)]
                self.add_meta(sid, name=f"Курс {short[:3].upper()}/RUB на Мосбирже (TOM), средневзвешенный", unit="руб.",
                              freq="D", geo_level="country", geo_code="RU",
                              source_url=f"{BASE}/history/engines/currency/markets/selt/", license=LICENSE)
        if (d / "cbrf_rates.csv").exists():
            c = pd.read_csv(d / "cbrf_rates.csv", dtype={"tradedate": str})
            for ccy, g in c.groupby("ccy"):
                sid = f"moex.cbrf.{ccy}"
                rows += [(sid, p, v) for p, v in zip(g["tradedate"], g["value"], strict=False)]
                self.add_meta(sid, name=f"Официальный курс ЦБ {ccy.upper()} (по данным Мосбиржи)", unit="руб.", freq="D",
                              geo_level="country", geo_code="RU", source_url=f"{BASE}/statistics/engines/currency/markets/selt/rates.json",
                              license=LICENSE)
        return self.frame(rows)

