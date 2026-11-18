"""ЕМИСС (fedstat.ru): региональные показатели из configs/extra_sources.yaml (разделы emiss и emiss_stage2).

Скачивание – прежний загрузчик engine.jobs.download_extra.download_emiss (форма «Скачать» страницы показателя,
файлы data/raw/emiss/<id>_<name>.xml.gz). Автоматически сайт отдаёт только срез по умолчанию, поэтому длинные
региональные ряды кладутся вручную как data/raw/emiss/<id>_<name>.xml (.xls): ручной файл важнее автоматического,
и его автоскачивание не перезаписывает.

Разбор – те же срезы keep/split/year_from, что и в прежней сборке (engine/jobs/build_extra.py), но результат –
длинные ряды: emiss.<показатель>[_<срез>].<код региона | ru>. Период: месяц, квартал или год (самый частый, что
есть в выгрузке); квартальные и годовые значения стоят на первом дне периода.
"""

from __future__ import annotations

import gzip
import logging
import re
from pathlib import Path

import pandas as pd

from engine.config import load_config
from engine.data import emiss as emiss_io
from engine.sources.base import Context, FetchResult, Source, SourceUnavailable
from engine.sources.regions import region_code, region_names

log = logging.getLogger("sources")
LICENSE = "ЕМИСС (fedstat.ru): открытые данные Росстата, материалы доступны по лицензии, указанной на сайте"
MONTHS = {m: i for i, m in enumerate(["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
                                     "сентябрь", "октябрь", "ноябрь", "декабрь"], start=1)}
QUARTERS = {"I квартал": 1, "II квартал": 2, "III квартал": 3, "IV квартал": 4}


def specs() -> list[dict]:
    cfg = load_config("extra_sources")
    return list(cfg.get("emiss", [])) + list(cfg.get("emiss_stage2", []))


def _files(raw_dir: Path, spec: dict) -> list[Path]:
    """Ручная выгрузка важнее автоматической; .xls частями по годам склеиваются."""
    base = raw_dir / f"{spec['id']}_{spec['name']}"
    for f in (base.with_suffix(".xml"), base.with_suffix(".xls")):
        if f.exists():
            return [f]
    parts = sorted(base.parent.glob(f"{base.name}_*.xls"))
    if parts:
        return parts
    gz = Path(f"{base}.xml.gz")
    return [gz] if gz.exists() else []


def _read(f: Path) -> pd.DataFrame:
    if f.suffix == ".xls":
        return emiss_io.parse_xls(f)
    return emiss_io.parse_sdmx(gzip.open(f).read() if f.suffix == ".gz" else f.read_bytes())


def _territory_col(d: pd.DataFrame) -> str | None:
    for c in d.columns:
        if c.endswith("_name") and d[c].astype(str).str.contains("Российская Федерация", regex=False).any():
            return c
    return None


def _period_start(period: str, year: int) -> tuple[pd.Timestamp | None, str | None]:
    p = str(period).strip()
    if p in MONTHS:
        return pd.Timestamp(year, MONTHS[p], 1), "M"
    if p in QUARTERS:
        return pd.Timestamp(year, 3 * QUARTERS[p] - 2, 1), "Q"
    if "год" in p and "-" not in p and "с начала" not in p:
        return pd.Timestamp(year, 1, 1), "Y"
    return None, None


def _ytd_to_month(d: pd.DataFrame, terr: str, until: int) -> pd.DataFrame:
    """Годы до until – нарастающим итогом с начала года: месяц = итог минус итог прошлого месяца."""
    d = d.copy()
    old = (d["time"].astype(int) <= until) & d["PERIOD"].isin(MONTHS)
    if not old.any():
        return d
    x = d[old].assign(m=d.loc[old, "PERIOD"].map(MONTHS).astype(int))
    prev = x.assign(m=x["m"] + 1)[[terr, "time", "m", "value"]]
    x = x.reset_index().merge(prev, on=[terr, "time", "m"], how="left", suffixes=("", "_prev")).set_index("index")
    d.loc[x.index, "value"] = x["value"].where(x["m"] == 1, x["value"] - x["value_prev"])
    return d


class EmissSource(Source):
    name = "emiss"

    def fetch(self, ctx: Context) -> FetchResult:
        from engine.jobs import download_extra
        before = {f.name: f.stat().st_mtime_ns for f in ctx.raw_dir.glob("*")}
        res = FetchResult()
        failed = 0
        for spec in specs():
            try:
                download_extra.download_emiss([spec], None)
            except Exception as e:  # noqa: BLE001  один показатель не должен ронять остальные
                failed += 1
                res.notes.append(f"{spec['id']} {spec['name']}: {str(e)[:150]}")
        after = {f.name: f.stat().st_mtime_ns for f in ctx.raw_dir.glob("*")}
        res.changed = [n for n, t in after.items() if before.get(n) != t]
        res.unchanged = [n for n in after if n not in res.changed]
        if failed == len(specs()):
            raise SourceUnavailable("ЕМИСС недоступен: " + "; ".join(res.notes[:2]))
        return res

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        for spec in specs():
            files = _files(ctx.raw_dir, spec)
            if not files:
                continue
            try:
                self._one(spec, files, rows)
            except (ValueError, KeyError) as e:
                log.warning("emiss_parse_failed  %s %s: %s", spec["id"], spec["name"], e)
        return self.frame(rows)

    def _one(self, spec: dict, files: list[Path], rows: list[tuple]) -> None:
        name = spec["name"]
        d = pd.concat([_read(f) for f in files], ignore_index=True)
        terr = _territory_col(d)
        if d.empty or terr is None or "PERIOD" not in d:
            return
        for pattern in (spec.get("keep") or {}).values():
            hit = {c: d[c].astype(str).map(lambda v, p=pattern: bool(re.search(p, v))) for c in d.columns if c.endswith("_name")}
            col = next((c for c, m in hit.items() if m.any()), None)
            if col is None:
                return
            d = d[hit[col]]
        if spec.get("year_from"):
            d = d[d["time"].astype(int) >= spec["year_from"]]
        for suffix, pattern in (spec.get("split") or {None: None}).items():
            part, label = d, name
            if pattern:
                hit = pd.Series(True, index=d.index)
                for pat in [pattern] if isinstance(pattern, str) else pattern:
                    hit &= pd.concat([d[c].astype(str).str.contains(pat, regex=True)
                                      for c in d.columns if c.endswith("_name")], axis=1).any(axis=1)
                part, label = d[hit], f"{name}_{suffix}"
            until = (spec.get("ytd_until") or {}).get(suffix)
            if until:
                part = _ytd_to_month(part, terr, until)
            self._series(spec, label, part, terr, rows)

    def _series(self, spec: dict, label: str, d: pd.DataFrame, terr: str, rows: list[tuple]) -> None:
        if d.empty:
            return
        # остальные измерения с несколькими значениями – несколько рядов на регион: не усредняем вслепую
        if [c for c in d.columns if c.endswith("_name") and c != terr and d[c].nunique() > 1]:
            return
        d = d.assign(**{"_p": [_period_start(p, int(y)) for p, y in zip(d["PERIOD"], d["time"], strict=False)]})
        d["start"] = [p[0] for p in d["_p"]]
        d["freq"] = [p[1] for p in d["_p"]]
        d = d.dropna(subset=["start"])
        if d.empty:
            return
        finest = next(f for f in ("M", "Q", "Y") if (d["freq"] == f).any())    # в выгрузке бывают и месяцы, и итог за год
        d = d[d["freq"] == finest]
        for terr_name, g in d.groupby(terr):
            tn = str(terr_name)
            code = "RU" if tn.startswith("Российская Федерация") and "без" not in tn else region_code(tn)
            if not code:
                continue
            sid = f"emiss.{label}.{code.lower()}"
            rows += [(sid, p, v) for p, v in zip(g["start"], g["value"], strict=False)]
            title = spec.get("title") or label
            self.add_meta(sid, name=f"{title}, {'Россия' if code == 'RU' else region_names().get(code, tn)}", unit=spec.get("unit", "см. ЕМИСС"),
                          freq=finest, geo_level="country" if code == "RU" else "region", geo_code=code,
                          source_url=f"https://fedstat.ru/indicator/{spec['id']}", license=LICENSE)
