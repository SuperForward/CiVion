"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { account } from "@/lib/stage10";

const STEPS = [
  { target: "nav-/app", title: "Пульс бизнеса", text: "Главный экран: прогноз выручки с интервалом, риск кассового разрыва, три главных события недели и действия на неделю с суммами в рублях." },
  { target: "nav-/app/data", title: "Мои данные", text: "Здесь вы загружаете продажи, закупки, расходы или выписку из банка по шаблонам. Минимум для прогноза – продажи за 3 месяца." },
  { target: "nav-/app/forecast", title: "Прогноз", text: "Прогноз выручки и маржи на 12 месяцев и ползунки «что если»: курс, ставка, зарплаты. Результат – в рублях." },
  { target: "nav-/app/plan", title: "План действий", text: "Варианты решений по срочности: ситуация, оценка эффекта в рублях и допущения. Это аналитика, а не финансовая рекомендация. Рассмотренное можно отмечать." },
  { target: "nav-/app/help", title: "Помощь", text: "Руководство, глоссарий и методология: как читать интервалы P10–P90 и откуда берутся данные. Тур можно повторить в настройках." },
];

type Rect = { top: number; left: number; width: number; height: number };

/** Лёгкий тур по приложению при первом входе: 5 шагов с подсветкой разделов меню. Закрытие запоминается на пользователя. */
export function Tour({ onClose }: { onClose: () => void }) {
  const [i, setI] = useState(0);
  const [rect, setRect] = useState<Rect | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const step = STEPS[i];

  const measure = useCallback(() => {
    const el = document.querySelector<HTMLElement>(`[data-tour="${step.target}"]`);
    const r = el?.getBoundingClientRect();
    setRect(r && r.width > 0 && r.height > 0 ? { top: r.top, left: r.left, width: r.width, height: r.height } : null);
  }, [step.target]);

  useLayoutEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [measure]);

  const finish = useCallback(() => {
    account.tour(true).catch(() => undefined);
    onClose();
  }, [onClose]);

  useEffect(() => {
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && finish();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [finish, i]);

  const style: React.CSSProperties = rect
    ? { top: Math.max(12, Math.min(rect.top, window.innerHeight - 260)), left: rect.left + rect.width + 16 }
    : { top: "50%", left: "50%", transform: "translate(-50%, -50%)" };

  return (
    <div className="fixed inset-0 z-[60]" role="dialog" aria-modal="true" aria-label="Знакомство с приложением" data-testid="tour">
      <div className="absolute inset-0 bg-black/60" onClick={finish} aria-hidden="true" />
      {rect && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute rounded-lg ring-2 ring-cyan"
          style={{ top: rect.top - 4, left: rect.left - 4, width: rect.width + 8, height: rect.height + 8, boxShadow: "0 0 0 9999px rgba(0,0,0,0.0)" }}
        />
      )}
      <div ref={ref} tabIndex={-1} className="absolute w-[min(340px,calc(100vw-32px))] rounded-card border border-line bg-surface p-5 shadow-[var(--shadow)] outline-none" style={style}>
        <div className="mb-1 text-[12px] uppercase tracking-wide text-ink3">Шаг {i + 1} из {STEPS.length}</div>
        <h2 className="mb-2 text-[20px]">{step.title}</h2>
        <p className="mb-4 text-[15px] leading-relaxed text-ink2">{step.text}</p>
        <div className="flex items-center justify-between gap-2">
          <button type="button" className="text-[14px] text-ink3 underline" onClick={finish} data-testid="tour-skip">
            Пропустить
          </button>
          <div className="flex gap-2">
            {i > 0 && (
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setI(i - 1)}>
                Назад
              </button>
            )}
            {i < STEPS.length - 1 ? (
              <button type="button" className="btn btn-solid btn-sm" onClick={() => setI(i + 1)} data-testid="tour-next">
                Далее
              </button>
            ) : (
              <button type="button" className="btn btn-solid btn-sm" onClick={finish} data-testid="tour-done">
                Понятно
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
