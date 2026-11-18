"""Граф смежности ниш: какие виды деятельности компании совмещают, у кого общие покупатели, похожий сезон, общие цены закупки.

Сигналы для ниши A и кандидата B (оценка 0..1, итог – взвешенная сумма):
  совместимость (0.55)  по реестру МСП: доля субъектов с основным видом A, у которых B указан дополнительным (share), и
                        lift = share / доля B среди всех субъектов реестра; оценка = sqrt(min(1, share/0.25)) · min(1, lift/5);
                        нужны ≥ MIN_PAIRS субъектов в паре (шум отсекается);
  покупатели (0.15)     та же категория расходов СберИндекса (reference/okved_links.csv);
  сезон (0.20)          корреляция сезонных профилей A и B (оба должны быть не плоскими): (corr + 1) / 2;
  закупки (0.10)        общие группы ИПЦ для закупочных цен (доля пересечения).
Кандидаты: 40 самых частых дополнительных видов A + ниши той же категории расходов и того же раздела со сходным сезоном.
Для каждой ниши отдаётся 5 лучших и «почему» – по самым сильным сигналам (на человеческом языке)."""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from engine.niches import links, okved, registry, season, store

log = logging.getLogger("niches.adjacency")
MIN_PAIRS = 30
W = {"cooc": 0.60, "demand": 0.15, "season": 0.15, "input": 0.10}
TOP = 5


def _times(x: float) -> str:
    n = max(1, round(x))
    return f"{n} {'раза' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 'раз'}"


def label(code: str) -> str:
    """Короткое название ниши для людей: имя из reference/niche_events.yaml (точный код), единственный вид деятельности
    из списка синонимов, иначе официальное название ОКВЭД (до 80 знаков)."""
    ent = season._events_cfg()["niches"].get(code)
    if ent:
        txt = ent["name"]
    else:
        ex = examples().get(code, [])
        txt = ex[0] if len(ex) == 1 else okved.name(code)
    txt = txt if len(txt) <= 80 else txt[:77].rstrip() + "…"
    return txt[:1].upper() + txt[1:]


_EXAMPLES: dict[str, list[str]] = {}


def examples() -> dict[str, list[str]]:
    if not _EXAMPLES:
        syn = pd.read_csv(season.SYN_CSV, dtype=str, keep_default_na=False)
        for r in syn.itertuples():
            _EXAMPLES.setdefault(okved.niche_of(r.okved), []).append(r.activity)
    return _EXAMPLES


_TERMS: dict[str, str] = {}


def search_terms(code: str) -> str:
    """Слова для поиска ниши на карте: виды деятельности и синонимы из reference/okved_synonyms.csv (в нижнем регистре)."""
    if not _TERMS:
        syn = pd.read_csv(season.SYN_CSV, dtype=str, keep_default_na=False)
        for r in syn.itertuples():
            k = okved.niche_of(r.okved)
            _TERMS[k] = (_TERMS.get(k, "") + " " + r.activity + " " + r.synonyms.replace(";", " ")).lower()
    return _TERMS.get(code, "").strip()


def _profiles() -> dict[str, np.ndarray]:
    st = season.load_stored()
    return {k[0]: v[0] for k, v in st.items() if k[1] == "RU"}


def _season_corr(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    if a is None or b is None or np.std(a) < 1e-6 or np.std(b) < 1e-6:
        return None
    return float(np.corrcoef(a, b)[0, 1])


GENERIC_WORDS = ("прочая", "прочие", "прочий", "прочих", "не включенн")


def _block(code: str) -> str:
    return code[:4]                        # подкласс xx.x: «47.7», «56.1»


def _pmi_score(n_ab: float, n_a: float, p_b: float) -> tuple[float, float]:
    """Сглаженный lift и его логарифм (PMI): к числителю и знаменателю добавлено по 5 субъектов, чтобы редкие пары не давали
    огромного lift; для p_b ≈ 0 (редкий код) сглаживание делает оценку осторожной."""
    lift = (n_ab + 5.0) / (n_a * p_b + 5.0)
    return lift, float(np.log(lift))


def compute(snapshot: str | None = None) -> pd.DataFrame:
    snaps = registry.available_snapshots()
    if not snaps:
        raise RuntimeError("нет реестра МСП: python -m engine.niches.run registry")
    snap = snapshot or snaps[-1]
    pairs = store.read("select main_code, extra_code, n from msp_pairs where snapshot = ? and n >= ?", [snap, MIN_PAIRS])
    codes = store.read("select code, n_main_ok, n_any_ok from msp_codes where snapshot = ?", [snap])
    total = float(store.read("select entities_ok from msp_snapshots where snapshot = ?", [snap])["entities_ok"].iloc[0])
    n_main = dict(zip(codes["code"], codes["n_main_ok"], strict=True))
    n_any = dict(zip(codes["code"], codes["n_any_ok"], strict=True))
    niches = set(okved.niche_codes())
    prof = _profiles()
    pairs = pairs.assign(niche=pairs["extra_code"].map(okved.niche_of))
    pairs = pairs[pairs["niche"].isin(niches) & (pairs["niche"] != pairs["main_code"])]
    pairs = pairs.groupby(["main_code", "niche"], as_index=False)["n"].sum()
    # «пачки кодов»: партнёр B перечисляют почти все ниши того же класса -> это шаблон регистрации, а не специализация
    cls_size = pd.Series(sorted(niches)).str[:2].value_counts().to_dict()
    pairs["cls"] = pairs["main_code"].str[:2]
    breadth = pairs.groupby(["cls", "niche"])["main_code"].nunique()
    by_main = {m: g for m, g in pairs.groupby("main_code")}
    rows = []
    for a in sorted(niches):
        na = n_main.get(a, 0)
        la = links.link_for(a)
        cand: dict[str, dict] = {}
        g = by_main.get(a)
        if g is not None and na >= MIN_PAIRS:
            for r in g.itertuples():
                share = r.n / na
                p_b = n_any.get(r.niche, 0) / total
                lift, pmi = _pmi_score(r.n, na, p_b)
                cand[r.niche] = {"share": share, "lift": lift, "pmi": pmi, "n": int(r.n)}
        for b in niches:                      # кандидаты по спросу (та же категория расходов), даже без пар в реестре
            if b == a or b in cand:
                continue
            lb = links.link_for(b)
            if la and lb and la.sber_category == lb.sber_category and la.sber_category != "other" and okved.info(b)["section"] == okved.info(a)["section"]:
                cand[b] = {"share": 0.0, "lift": 0.0, "pmi": 0.0, "n": 0}
        scored = []
        for b, c in cand.items():
            lb = links.link_for(b)
            cooc = 0.0
            boiler = False
            if c["n"]:
                cooc = np.sqrt(min(1.0, c["share"] / 0.08)) * min(1.0, max(0.0, c["pmi"]) / np.log(8))
                if b[:2] == a[:2]:
                    cooc *= 0.7 if _block(a) == _block(b) else 0.9            # соседние коды одного блока: частая «пачка»
                    if cls_size.get(a[:2], 1) >= 8 and breadth.get((a[:2], b), 0) / cls_size[a[:2]] > 0.4:
                        cooc *= 0.5
                        boiler = True
                else:
                    cooc = min(1.0, cooc * 1.25)                               # другой класс: настоящее расширение бизнеса
                if any(w in okved.name(b).lower() for w in GENERIC_WORDS):
                    cooc *= 0.5                                                # «прочие» коды – универсальные заглушки
            demand = 1.0 if (la and lb and la.sber_category == lb.sber_category and la.sber_category != "other") else 0.0
            corr = _season_corr(prof.get(a), prof.get(b))
            sea = 0.0 if corr is None else (corr + 1) / 2
            inp = 0.0
            if la and lb:
                sa, sb = set(la.cpi_input), set(lb.cpi_input)
                inp = len(sa & sb) / len(sa | sb)
            score = W["cooc"] * cooc + W["demand"] * demand + W["season"] * (sea if (corr or 0) > 0.5 else 0.0) + W["input"] * inp
            if not c["n"]:
                score *= 0.6                                                   # без пар в реестре – только косвенные сигналы, ниже ниш с доказанным совмещением
            reasons = []
            if c["n"] and c["share"] >= 0.03 and c["pmi"] >= np.log(2) and not boiler:
                reasons.append(f"{c['share']:.0%} компаний ниши «{label(a)}» также занимаются «{label(b)}» (в {_times(c['lift'])} чаще среднего)")
            if demand:
                reasons.append(f"те же покупатели (категория расходов «{links.SBER[la.sber_category]}»)")
            if corr is not None and corr > 0.5:
                reasons.append(f"похожий сезон (корреляция профилей {corr:.2f})")
            if inp >= 1.0 and la:
                reasons.append(f"те же закупочные цены ({', '.join(links.CPI_NAMES[x] for x in la.cpi_input)})")
            if not reasons:
                continue
            scored.append((b, float(score), "; ".join(reasons), c, corr, demand))
        scored.sort(key=lambda t: -t[1])
        picked, blocks = [], {}
        for t in scored:                       # не больше двух ниш из одного блока xx.x: разнообразие вместо «пачки» соседних кодов
            blk = _block(t[0])
            if blocks.get(blk, 0) >= 2:
                continue
            blocks[blk] = blocks.get(blk, 0) + 1
            picked.append(t)
            if len(picked) == TOP:
                break
        for b, score, reason, c, corr, demand in picked:
            rows.append((a, b, score, reason, float(c["share"]), float(c["lift"]), int(c["n"]), None if corr is None else float(corr), float(demand)))
    df = pd.DataFrame(rows, columns=["okved", "adj_okved", "score", "reason", "share", "lift", "pairs_n", "season_corr", "same_demand"])
    df = df.sort_values(["okved", "score"], ascending=[True, False])
    df["rank"] = df.groupby("okved").cumcount() + 1
    df["adj_name"] = df["adj_okved"].map(label)
    df["snapshot"] = snap
    return df[["okved", "rank", "adj_okved", "adj_name", "score", "reason", "share", "lift", "pairs_n", "season_corr", "same_demand", "snapshot"]]


def run(snapshot: str | None = None) -> dict:
    df = compute(snapshot)
    store.replace_table("niche_adjacent", df)
    return {"rows": len(df), "niches": int(df["okved"].nunique())}


def adjacent(code: str) -> list[dict]:
    df = store.read("select * from niche_adjacent where okved = ? order by rank", [okved.niche_of(code)])
    return [] if df.empty else [{"okved": r.adj_okved, "name": r.adj_name, "score": round(float(r.score), 3), "reason": r.reason}
                                for r in df.itertuples()]
