"""«Работа России» (trudvsem.ru): еженедельный срез всех вакансий -> ряды по регионам.

Скачивание – прежний загрузчик engine.jobs.download_extra.download_trudvsem: официальная ежедневная выгрузка
(~2 ГБ) читается потоком, на диск пишется только обезличенная выжимка data/raw/trudvsem/vacancies_<дата>.parquet
(контакты и реквизиты работодателей не читаются). Хранятся последние keep_snapshots срезов: история рядов копится
в хранилище рядов, а не в сыром каталоге.

Ряды (на дату среза, частота W, регион или RU):
  trudvsem.vacancies.<код>       число действующих вакансий (статус «Одобрено», не удалённые)
  trudvsem.work_places.<код>     число рабочих мест в них
  trudvsem.salary_median.<код>   медианная предлагаемая зарплата, руб.: середина вилки «от–до» (или одно из значений),
                                 только вакансии с указанной зарплатой
"""

from __future__ import annotations

import logging
import re
from datetime import date

import numpy as np
import pandas as pd

from engine.config import load_config
from engine.sources.base import Context, FetchResult, Source, SourceUnavailable
from engine.sources.regions import region_code, region_names

log = logging.getLogger("sources")
LICENSE = "открытые данные портала «Работа России» (trudvsem.ru), обезличенная выжимка"
URL = "https://opendata.trudvsem.ru/csv/vacancy.csv"
COLS = ["regionName", "workPlaces", "salaryMin", "salaryMax", "deleted", "status"]


def offered_salary(lo: pd.Series, hi: pd.Series) -> pd.Series:
    """Предлагаемая зарплата: середина вилки, если указаны обе границы; иначе та, что указана; иначе NaN."""
    lo, hi = pd.to_numeric(lo, errors="coerce"), pd.to_numeric(hi, errors="coerce")
    both = (lo > 0) & (hi > 0)
    return pd.Series(np.where(both, (lo + hi) / 2, np.where(lo > 0, lo, np.where(hi > 0, hi, np.nan))), index=lo.index)


def summarize(v: pd.DataFrame) -> pd.DataFrame:
    """Срез вакансий -> по регионам: vacancies, work_places, salary_median (+ строка RU)."""
    v = v[(v["deleted"] != "True") & (v["status"] == "Одобрено")].copy()
    v["salary"] = offered_salary(v["salaryMin"], v["salaryMax"])
    v["workPlaces"] = pd.to_numeric(v["workPlaces"], errors="coerce")
    v["code"] = v["regionName"].map(lambda n: region_code(n) if isinstance(n, str) else None)
    out = []
    for code, g in [("RU", v), *[(c, g) for c, g in v.dropna(subset=["code"]).groupby("code")]]:
        out.append({"code": code, "vacancies": len(g), "work_places": g["workPlaces"].sum(),
                    "salary_median": g["salary"].median()})
    return pd.DataFrame(out)


class TrudvsemSource(Source):
    name = "trudvsem"

    def fetch(self, ctx: Context) -> FetchResult:
        from engine.jobs import download_extra
        res = FetchResult()
        out = ctx.raw_dir / f"vacancies_{date.today():%Y-%m-%d}.parquet"
        if out.exists():
            res.unchanged.append(out.name)
        else:
            cfg = {**load_config("extra_sources")["trudvsem"],
                   **({"dump_url": ctx.params["dump_url"]} if "dump_url" in ctx.params else {})}
            try:
                download_extra.download_trudvsem(cfg)
            except (RuntimeError, OSError, ValueError) as e:
                raise SourceUnavailable(f"выгрузка вакансий не скачалась: {str(e)[:300]}") from e
            res.changed.append(out.name)
        keep = int(ctx.params.get("keep_snapshots", 4))
        for old in sorted(ctx.raw_dir.glob("vacancies_*.parquet"))[:-keep]:
            old.unlink(missing_ok=True)
        return res

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        for f in sorted(ctx.raw_dir.glob("vacancies_*.parquet")):
            day = re.search(r"(\d{4}-\d{2}-\d{2})", f.name).group(1)
            s = summarize(pd.read_parquet(f, columns=COLS))
            for r in s.itertuples():
                for col, name, unit in (("vacancies", "Вакансии «Работы России»", "ед."),
                                        ("work_places", "Рабочих мест в вакансиях", "ед."),
                                        ("salary_median", "Медианная предлагаемая зарплата в вакансиях", "руб.")):
                    v = getattr(r, col)
                    if pd.isna(v):
                        continue
                    sid = f"trudvsem.{col}.{r.code.lower()}"
                    rows.append((sid, day, v))
                    if sid not in self._meta:
                        self.add_meta(sid, name=f"{name}, {'Россия' if r.code == 'RU' else region_names().get(r.code, r.code)}", unit=unit,
                                      freq="W", geo_level="country" if r.code == "RU" else "region", geo_code=r.code,
                                      source_url=URL, license=LICENSE)
        return self.frame(rows)
