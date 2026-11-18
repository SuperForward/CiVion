import Link from "next/link";
import type { ReactNode } from "react";

/** Оболочка страниц входа: лёгкая статическая версия сцены (CSS, без WebGL) и стеклянная карточка. */
export function AuthShell({ title, lead, children, footer }: { title: string; lead?: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <div data-theme="dark" className="relative isolate min-h-screen overflow-hidden bg-[#03021b] text-white">
      <div aria-hidden="true" className="auth-scene">
        <div className="auth-glass" />
        <div className="auth-orb" />
        <div className="auth-ring" />
      </div>
      <header className="relative z-10 flex h-[88px] items-center px-[max(16px,var(--side))]">
        <Link href="/" className="logo" aria-label="CiVion, на главную">
          <i aria-hidden="true" />
          CiVion
        </Link>
      </header>
      <main className="relative z-10 grid place-items-center px-4 pb-16 pt-4">
        <div className="w-full max-w-[440px] rounded-card border border-line bg-glass p-7 shadow-[0_20px_80px_rgba(0,0,0,0.45)] backdrop-blur-2xl [-webkit-backdrop-filter:blur(30px)] sm:p-9">
          <h1 className="text-[30px] leading-tight tracking-[-0.03em]">{title}</h1>
          {lead && <p className="mt-2 text-[16px] leading-snug text-ink2">{lead}</p>}
          <div className="mt-7">{children}</div>
        </div>
        {footer && <div className="mt-6 text-center text-[15px] text-ink2">{footer}</div>}
      </main>
    </div>
  );
}
