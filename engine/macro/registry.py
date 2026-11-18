"""Реестр целей этапа 3: configs/metrics.yaml -> объекты Target."""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.config import load_config

TRANSFORMS = ("level", "log", "yoy", "mom")


@dataclass
class Target:
    id: str
    name: str
    level: str = "country"
    freq: str = "M"
    kind: str = "forecast"                 # forecast – точечный прогноз с интервалом; scenario – только сценарии
    series: list[str] = field(default_factory=list)
    scale: float = 1.0
    offset: float = 0.0
    agg: str = "last"
    transform: str = "level"
    interval: str = "abs"
    horizons: list[int] = field(default_factory=lambda: [1, 3, 6, 12])
    forecast_horizon: int = 12
    models: list[str] = field(default_factory=list)
    model_params: dict = field(default_factory=dict)
    covariates: list[str] = field(default_factory=list)
    ensemble_exclude: list[str] = field(default_factory=list)   # модели набора, которые не входят в mean_all (остаются как эталоны)
    min_train: int = 36
    n_origins: int = 36
    step: int = 1
    min_cal: int = 8
    release_lag_days: int = 20
    max_gap: int = 2                       # дыры в истории до стольких месяцев заполняются (panel.regular)
    fill: str = "linear"                   # linear | yoy
    unit: str = ""
    source: str = ""
    note: str = ""
    enabled: bool = True
    reason: str = ""

    @property
    def is_panel(self) -> bool:
        return self.level != "country"


def load(cfg: dict | None = None) -> tuple[dict, list[Target]]:
    """(весь конфиг, список целей). Значения по умолчанию берутся из раздела defaults."""
    cfg = cfg or load_config("metrics")
    defaults = cfg.get("defaults") or {}
    out = []
    ids = set()
    for raw in cfg.get("targets") or []:
        d = {**defaults, **raw}
        if d["id"] in ids:
            raise ValueError(f"metrics.yaml: цель {d['id']} объявлена дважды")
        ids.add(d["id"])
        t = Target(**{k: v for k, v in d.items() if k in Target.__dataclass_fields__})
        if t.transform not in TRANSFORMS:
            raise ValueError(f"{t.id}: transform {t.transform} (допустимо {TRANSFORMS})")
        if not t.enabled and not t.reason:
            raise ValueError(f"{t.id}: выключенная цель должна иметь reason")
        out.append(t)
    return cfg, out


def enabled_targets(cfg: dict | None = None, kind: str | None = None) -> list[Target]:
    _, ts = load(cfg)
    return [t for t in ts if t.enabled and (kind is None or t.kind == kind)]
