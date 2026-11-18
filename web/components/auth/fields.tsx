"use client";

import { useId, type InputHTMLAttributes, type ReactNode } from "react";

export function Field({
  label,
  error,
  hint,
  ...input
}: { label: string; error?: string | null; hint?: ReactNode } & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  const msg = error ? `${id}-e` : hint ? `${id}-h` : undefined;
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="text-[14px] text-ink2">
        {label}
      </label>
      <input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={msg}
        className="h-12 rounded-lg border border-line bg-glass px-3.5 text-[16px] text-ink outline-none transition-colors placeholder:text-ink3 focus:border-cyan"
        {...input}
      />
      {error ? (
        <p id={`${id}-e`} className="text-[13px] text-loss">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-h`} className="text-[13px] text-ink3">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div role="alert" className="rounded-lg border border-line bg-[color-mix(in_srgb,var(--loss)_14%,transparent)] px-3.5 py-2.5 text-[14px] text-loss">
      {message}
    </div>
  );
}

/** Адрес для возврата после входа: только внутренние пути приложения. */
export function safeNext(raw: string | null): string {
  if (raw && raw.startsWith("/app") && !raw.startsWith("//") && !raw.includes("\\")) return raw;
  return "/app";
}
