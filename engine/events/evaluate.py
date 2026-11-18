"""Оценка классификатора и определения регионов на отложенной разметке (split = test, 150 заголовков).

Тестовые заголовки в обучение не попадают. Метрики:
  вид: точность, macro-F1, по видам precision/recall; доли «прочего»; отдельно – случайная выборка (естественное
       распределение: в RSS преобладает политика) и выборка с экономическими словами;
  регионы: precision и recall пар (заголовок, регион) – найденные против размеченных вручную;
  знак и сила: доля совпадений правил из kinds.py с ручной разметкой (по истинному виду и по предсказанному).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_recall_fscore_support

from engine.config import REPORTS_DIR
from engine.events import classify as C
from engine.events import kinds, regions


def split_regions(s: str) -> set[str]:
    return {x for x in str(s or "").split(";") if x}


def region_metrics(d: pd.DataFrame) -> dict:
    tp = fp = fn = 0
    bad_fp, bad_fn = [], []
    for r in d.itertuples():
        got = set(regions.find_regions(r.title_clean))
        want = split_regions(r.regions)
        tp += len(got & want)
        fp += len(got - want)
        fn += len(want - got)
        if got - want:
            bad_fp.append((r.title_clean, sorted(got - want)))
        if want - got:
            bad_fn.append((r.title_clean, sorted(want - got)))
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    return {"precision": prec, "recall": rec, "tp": tp, "fp": fp, "fn": fn, "titles": len(d),
            "titles_with_region": int(sum(1 for r in d.itertuples() if split_regions(r.regions))), "fp_examples": bad_fp[:8], "fn_examples": bad_fn[:8]}


def evaluate(write: bool = True) -> dict:
    d = C.load_labels()
    test = d[d["split"] == "test"].reset_index(drop=True)
    model = C.train("train")
    preds = model.predict(test["title_clean"].tolist())
    y_true, y_pred = test["kind"].tolist(), [p.kind for p in preds]
    acc = float(np.mean([a == b for a, b in zip(y_true, y_pred, strict=True)]))
    labels = sorted(set(y_true) | set(y_pred))
    p, r, f, s = precision_recall_fscore_support(y_true, y_pred, labels=labels, zero_division=0)
    per = {k: {"precision": float(p[i]), "recall": float(r[i]), "f1": float(f[i]), "support": int(s[i])} for i, k in enumerate(labels)}
    ok = np.array([a == b for a, b in zip(y_true, y_pred, strict=True)])
    is_other = np.array([k == "other" for k in y_true])
    grp = test["group"].to_numpy()
    conf: dict[tuple[str, str], int] = {}
    for a, b in zip(y_true, y_pred, strict=True):
        if a != b:
            conf[(a, b)] = conf.get((a, b), 0) + 1
    errors = [(t, a, b) for t, a, b in zip(test["title_clean"], y_true, y_pred, strict=True) if a != b]
    # знак и сила правилами
    sg_true = [kinds.sign(k, t) for k, t in zip(test["kind"], test["title_clean"], strict=True)]
    sg_pred = [kinds.sign(k, t) for k, t in zip(y_pred, test["title_clean"], strict=True)]
    nonother = ~is_other
    sign_acc_true = float(np.mean([a == b for a, b in zip(sg_true, test["sign"], strict=True)]))
    sign_acc_econ = float(np.mean([a == b for a, b, m in zip(sg_true, test["sign"], nonother, strict=True) if m]))
    st_true = [kinds.strength(k, t, s_) for k, t, s_ in zip(test["kind"], test["title_clean"], sg_true, strict=True)]
    st_acc = float(np.mean([a == b for a, b in zip(st_true, test["strength"], strict=True)]))
    st_within1 = float(np.mean([abs(a - b) <= 1 for a, b in zip(st_true, test["strength"], strict=True)]))
    res = {
        "n_test": len(test), "n_train": int((d["split"] == "train").sum()), "accuracy": acc,
        "macro_f1": float(f1_score(y_true, y_pred, average="macro", labels=labels, zero_division=0)),
        "macro_f1_present": float(f1_score(y_true, y_pred, average="macro", labels=sorted(set(y_true)), zero_division=0)),
        "accuracy_economic_only": float(ok[~is_other].mean()) if (~is_other).any() else None,
        "accuracy_other_only": float(ok[is_other].mean()) if is_other.any() else None,
        "accuracy_random_group": float(ok[grp == "R"].mean()) if (grp == "R").any() else None,
        "n_random_group": int((grp == "R").sum()), "accuracy_enriched_group": float(ok[grp == "E"].mean()),
        "other_share_test": float(is_other.mean()),
        "per_kind": per, "confusions": sorted(((a, b, n) for (a, b), n in conf.items()), key=lambda x: -x[2])[:12],
        "errors": errors, "regions": region_metrics(test), "regions_all_labeled": region_metrics(d),
        "sign_accuracy_rules": sign_acc_true, "sign_accuracy_rules_economic": sign_acc_econ,
        "strength_accuracy_rules": st_acc, "strength_within_1": st_within1,
        "sign_accuracy_on_predicted_kind": float(np.mean([a == b for a, b in zip(sg_pred, test["sign"], strict=True)])),
    }
    if write:
        write_report(res)
    return res


def write_report(r: dict) -> None:
    names = {k: kinds.kind_name(k) for k in kinds.kind_ids()}
    L = ["# Классификатор событий: качество на отложенной разметке", "",
         f"Обучение: {r['n_train']} размеченных заголовков (+ вспомогательные формулировки reference/event_seeds.csv, вес 0,5; "
         f"в оценку не входят). Тест: {r['n_test']} заголовков (split = test), в обучении не участвовали.", "",
         f"- **Точность по виду: {r['accuracy'] * 100:.1f}%** (цель ≥ 80%); macro-F1 по всем видам: {r['macro_f1']:.2f}, "
         f"по видам, представленным в тесте: {r['macro_f1_present']:.2f}",
         f"- Доля «прочего» в тесте: {r['other_share_test'] * 100:.0f}% – на нём точность {r['accuracy_other_only'] * 100:.1f}%; "
         f"на экономических видах: {r['accuracy_economic_only'] * 100:.1f}%",
         f"- Случайная часть теста (естественное распределение RSS, {r['n_random_group']} заголовков): "
         f"{r['accuracy_random_group'] * 100:.1f}%; часть, отобранная по экономическим словам: {r['accuracy_enriched_group'] * 100:.1f}%",
         "", "## По видам", "", "| вид | precision | recall | F1 | заголовков в тесте |", "|---|---|---|---|---|"]
    for k, v in r["per_kind"].items():
        L.append(f"| {names.get(k, k)} | {v['precision']:.2f} | {v['recall']:.2f} | {v['f1']:.2f} | {v['support']} |")
    L += ["", "## Главные путаницы (истина → предсказано: число)", ""]
    L += [f"- {names[a]} → {names[b]}: {n}" for a, b, n in r["confusions"]]
    rg = r["regions"]
    L += ["", "## Регионы", "",
          f"Тест: precision **{rg['precision'] * 100:.1f}%**, recall {rg['recall'] * 100:.1f}% "
          f"(верно найдено {rg['tp']}, лишних {rg['fp']}, пропущено {rg['fn']}; заголовков с регионом {rg['titles_with_region']} из {rg['titles']}).",
          f"Вся разметка ({r['regions_all_labeled']['titles']} заголовков): precision {r['regions_all_labeled']['precision'] * 100:.1f}%, "
          f"recall {r['regions_all_labeled']['recall'] * 100:.1f}%.",
          "", "Лишние: " + "; ".join(f"«{t[:60]}» → {x}" for t, x in rg["fp_examples"]) if rg["fp_examples"] else "Лишних нет.",
          "", "Пропущенные: " + "; ".join(f"«{t[:60]}» → {x}" for t, x in rg["fn_examples"]) if rg["fn_examples"] else "Пропущенных нет.",
          "", "## Знак и сила (правила kinds.py против ручной разметки)", "",
          f"- знак совпал в {r['sign_accuracy_rules'] * 100:.0f}% заголовков (на экономических видах – {r['sign_accuracy_rules_economic'] * 100:.0f}%);",
          f"- сила совпала в {r['strength_accuracy_rules'] * 100:.0f}% (в пределах ±1 – {r['strength_within_1'] * 100:.0f}%).",
          "", "## Ошибки вида", ""]
    L += [f"- «{t[:90]}»: истина {names[a]}, предсказано {names[b]}" for t, a, b in r["errors"]]
    out = REPORTS_DIR / "events"
    out.mkdir(parents=True, exist_ok=True)
    (out / "classifier_eval.md").write_text("\n".join(L) + "\n", encoding="utf-8")
