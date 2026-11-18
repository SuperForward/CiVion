import type { ReactNode } from "react";

export function GlassCard({ children, className = "", as: Tag = "div" }: { children: ReactNode; className?: string; as?: "div" | "section" | "article" }) {
  return (
    <Tag
      className={`rounded-card border border-line bg-glass p-5 backdrop-blur-xl [-webkit-backdrop-filter:blur(24px)] ${className}`}
    >
      {children}
    </Tag>
  );
}

export function Eyebrow({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`eyebrow ${className}`}>{children}</div>;
}

export function PageHeader({ eyebrow, title, lead, actions }: { eyebrow?: string; title: string; lead?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div className="grid max-w-3xl gap-3">
        {eyebrow && <Eyebrow>{eyebrow}</Eyebrow>}
        <h1 className="text-[clamp(28px,3vw,40px)] leading-[1.1] tracking-[-0.03em]">{title}</h1>
        {lead && <p className="text-[17px] leading-snug text-ink2">{lead}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  );
}

export function StatTile({
  label,
  value,
  hint,
  tone = "neutral",
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "neutral" | "gain" | "loss";
}) {
  const toneCls = tone === "gain" ? "text-gain" : tone === "loss" ? "text-loss" : "text-ink";
  return (
    <div className="grid content-start gap-1.5 rounded-[10px] border border-line bg-surface2 p-4">
      <div className="text-[13px] text-ink3">{label}</div>
      <div className={`text-[28px] font-normal leading-none tracking-[-0.02em] tabular-nums ${toneCls}`}>{value}</div>
      {hint && <div className="text-[13px] text-ink2">{hint}</div>}
    </div>
  );
}

export function Chip({
  children,
  tone = "neutral",
  active,
  onClick,
  title,
}: {
  children: ReactNode;
  tone?: "neutral" | "gain" | "loss" | "warn";
  active?: boolean;
  onClick?: () => void;
  title?: string;
}) {
  const tones = {
    neutral: "bg-glass3 text-ink2",
    gain: "bg-[color-mix(in_srgb,var(--gain)_16%,transparent)] text-gain",
    loss: "bg-[color-mix(in_srgb,var(--loss)_16%,transparent)] text-loss",
    warn: "bg-[color-mix(in_srgb,var(--warn)_16%,transparent)] text-warn",
  } as const;
  const base = "inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[13px] leading-5";
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        aria-pressed={!!active}
        title={title}
        className={`${base} cursor-pointer transition-colors ${active ? "bg-ink text-bg" : `${tones[tone]} hover:bg-glass3`}`}
      >
        {children}
      </button>
    );
  }
  return (
    <span title={title} className={`${base} ${tones[tone]}`}>
      {children}
    </span>
  );
}

export function EmptyState({
  title,
  children,
  stage,
  action,
}: {
  title: string;
  children?: ReactNode;
  stage?: string;
  action?: ReactNode;
}) {
  return (
    <div className="grid justify-items-center gap-4 rounded-card border border-dashed border-line bg-glass2 px-6 py-14 text-center">
      <div aria-hidden="true" className="grid h-12 w-12 place-items-center rounded-full bg-glass3">
        <i className="block h-2.5 w-2.5 rounded-full bg-ink shadow-[0_0_14px_rgba(169,211,239,0.9)]" />
      </div>
      <h2 className="text-[22px] tracking-[-0.02em]">{title}</h2>
      {children && <div className="max-w-xl text-[16px] leading-relaxed text-ink2">{children}</div>}
      {stage && <Chip>{stage}</Chip>}
      {action}
    </div>
  );
}

export function Skeleton({ className = "", style }: { className?: string; style?: React.CSSProperties }) {
  return <div className={`sk ${className}`} style={style} aria-hidden="true" />;
}

export function SkeletonText({ lines = 3 }: { lines?: number }) {
  return (
    <div className="grid gap-2" role="status" aria-label="Загрузка">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className="h-4" style={{ width: `${90 - i * 12}%` }} />
      ))}
    </div>
  );
}

export function ErrorState({ message, onRetry, title = "Не удалось загрузить данные" }: { message?: string; onRetry?: () => void; title?: string }) {
  return (
    <div role="alert" className="grid justify-items-center gap-3 rounded-card border border-line bg-glass2 px-6 py-12 text-center">
      <div aria-hidden="true" className="grid h-12 w-12 place-items-center rounded-full bg-[color-mix(in_srgb,var(--loss)_16%,transparent)] text-xl text-loss">
        !
      </div>
      <h2 className="text-[20px]">{title}</h2>
      {message && <p className="max-w-lg text-ink2">{message}</p>}
      {onRetry && (
        <button type="button" onClick={onRetry} className="btn btn-solid btn-sm mt-2">
          Повторить
        </button>
      )}
    </div>
  );
}
