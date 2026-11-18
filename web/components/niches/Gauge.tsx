/** Индекс 0–100 в виде полукруглой шкалы с числом и пояснением в одну строку. */
export function Gauge({
  id,
  name,
  value,
  explanation,
  caption,
  goodHigh,
}: {
  id: string;
  name: string;
  value: number;
  explanation: string;
  caption?: string;
  /** true – чем выше, тем лучше для бизнеса (спрос, окно манёвра); false – тем хуже (давление на маржу, конкуренция); undefined – нейтрально */
  goodHigh?: boolean;
}) {
  const v = Math.max(0, Math.min(100, value));
  const R = 52;
  const C = Math.PI * R; // длина полукруга
  const color = goodHigh === undefined ? "var(--cyan)" : (goodHigh ? v >= 60 : v <= 40) ? "var(--gain)" : (goodHigh ? v <= 40 : v >= 60) ? "var(--loss)" : "var(--warn)";
  return (
    <div className="grid content-start justify-items-center gap-1 rounded-[10px] border border-line bg-surface2 p-4 text-center" data-testid={`gauge-${id}`}>
      <div className="text-[14px] text-ink2">{name}</div>
      <svg viewBox="0 0 130 78" className="w-[150px]" role="img" aria-label={`${name}: ${Math.round(v)} из 100`}>
        <path d="M13 65 A52 52 0 0 1 117 65" fill="none" stroke="var(--glass-3)" strokeWidth="11" strokeLinecap="round" />
        <path d="M13 65 A52 52 0 0 1 117 65" fill="none" stroke={color} strokeWidth="11" strokeLinecap="round" strokeDasharray={`${(v / 100) * C} ${C}`} />
        <text x="65" y="60" textAnchor="middle" fontSize="26" fill="var(--ink)" className="tabular-nums">{Math.round(v)}</text>
      </svg>
      {caption && <div className="text-[13px] font-medium text-ink" data-testid={`gauge-${id}-caption`}>{caption}</div>}
      <p className="text-[13px] leading-snug text-ink2" data-testid={`gauge-${id}-why`}>{explanation}</p>
    </div>
  );
}
