"""СберИндекс: папка для выгрузок (drop-folder). Внутренний API дашбордов не используется.

Сайт sberindex.ru защищает API дашбордов, поэтому автоматического скачивания нет. Вручную: выгрузка кнопкой «CSV»
на странице дашборда или лицензионный набор данных кладутся в data/raw/sberindex/. Коннектор находит файлы, узнаёт
их формат и превращает в ряды (разбор – engine/data/sberindex.py); неопознанные файлы пропускаются с пометкой в логе.

Распознаются:
  consumer-spending-growth_*.csv  «Потребительские расходы, % г/г»
        -> sberindex.spending_growth_<nominal|real>.<ru|код региона>
  potrebitelskie-beznalicnye-rashody-na-urovne-munizipalnyh-obrazovanij_*.csv  (по МО)
        -> sberindex.mo_spending_sum.<категория>: сумма по МО выгрузки (в файле названия МО без кода региона,
           поэтому региональной разбивки нет; это сумма по МО выгрузки, а не «вся Россия»)
"""

from __future__ import annotations

import logging

import pandas as pd

from engine.data import sberindex as legacy
from engine.sources.base import Context, FetchResult, Source
from engine.sources.regions import region_code

log = logging.getLogger("sources")
LICENSE = ("СберИндекс (sberindex.ru): условия набора данных или дашборда; в хранилище попадают только вручную "
           "загруженные файлы")
PAGE = "https://sberindex.ru/ru/dashboards"


class SberIndexSource(Source):
    name = "sberindex"

    def fetch(self, ctx: Context) -> FetchResult:
        """Скачивать нечего: только список файлов в папке. Пусто – подсказка в notes (статус источника: late)."""
        res = FetchResult()
        files = sorted(ctx.raw_dir.glob("*.csv"))
        res.unchanged = [f.name for f in files]
        if not files:
            res.notes.append(f"в {ctx.raw_dir} нет CSV: положите выгрузку с дашборда СберИндекса (docs/DATA_SOURCES.md)")
        return res

    def parse(self, ctx: Context) -> pd.DataFrame:
        self._meta.clear()
        rows: list[tuple] = []
        known = set()
        for f in sorted(ctx.raw_dir.glob("consumer-spending-growth_*.csv")):
            known.add(f.name)
            try:
                self._growth(f, rows)
            except (ValueError, KeyError) as e:
                log.warning("sberindex_parse_failed  %s: %s", f.name, e)
        for f in sorted(ctx.raw_dir.glob(legacy.SPENDING_GLOB)):
            known.add(f.name)
            try:
                self._mo_spending(f, rows)
            except (ValueError, KeyError) as e:
                log.warning("sberindex_parse_failed  %s: %s", f.name, e)
        for f in ctx.raw_dir.glob("*.csv"):
            if f.name not in known:
                log.info("sberindex_unknown_file  %s: формат не распознан, файл пропущен", f.name)
        return self.frame(rows)

    def _growth(self, f, rows):
        g = pd.read_csv(f, sep=";")
        g = g[g["type"] == "Всего"]
        for vt, kind in (("Номинальное", "nominal"), ("Реальное", "real")):
            for area, a in g[g["value_type"] == vt].groupby("ref_area"):
                code = "RU" if area == "Россия" else region_code(str(area))
                if not code:
                    continue
                sid = f"sberindex.spending_growth_{kind}.{code.lower()}"
                rows += [(sid, pd.Timestamp(p), v / 100) for p, v in zip(a["period"], a["value"], strict=False)]
                kind_ru = "номинальный" if kind == "nominal" else "реальный"
                self.add_meta(sid, name=f"Рост потребительских безналичных расходов г/г ({kind_ru}), "
                                        f"{'Россия' if code == 'RU' else area}", unit="доля г/г", freq="M",
                              geo_level="country" if code == "RU" else "region", geo_code=code, source_url=PAGE,
                              license=LICENSE)

    def _mo_spending(self, f, rows):
        d = legacy.load_spending(f)
        for cat, g in d.groupby("category"):
            s = g.groupby("date")["value"].sum()
            sid = f"sberindex.mo_spending_sum.{cat}"
            rows += [(sid, p, v) for p, v in s.items()]
            self.add_meta(sid, name=f"Безналичные расходы, сумма по МО выгрузки, категория {cat}", unit="руб.", freq="M",
                          geo_level="country", geo_code="RU", source_url=PAGE, license=LICENSE)
