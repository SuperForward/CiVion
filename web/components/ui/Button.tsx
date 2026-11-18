import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";

export function Arrow() {
  return (
    <span className="ic" aria-hidden="true">
      <svg viewBox="0 0 12 12">
        <path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
      </svg>
    </span>
  );
}

type Variant = "black" | "white" | "ghost" | "solid" | "dark";

type Common = {
  variant?: Variant;
  size?: "sm" | "md" | "lg";
  arrow?: boolean;
  className?: string;
  children: ReactNode;
};

type LinkProps = Common & { href: string; prefetch?: boolean } & Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, "href" | "className" | "children">;
type BtnProps = Common & { href?: undefined } & Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className" | "children">;

/** Кнопка: чёрная с белым кружком-стрелкой, белая с чёрным кружком, «solid» (меняется с темой) или полупрозрачная. */
export function Button(props: LinkProps | BtnProps) {
  const { variant = "solid", size = "md", arrow, className = "", children } = props;
  const withArrow = arrow ?? (variant !== "ghost" && variant !== "dark");
  const cls = `btn btn-${variant} ${size === "lg" ? "btn-lg" : size === "sm" ? "btn-sm" : ""} ${className}`.trim();
  const inner = (
    <>
      {children}
      {withArrow && <Arrow />}
    </>
  );
  if (props.href !== undefined) {
    const { variant: _v, size: _s, arrow: _a, className: _c, children: _ch, href, prefetch, ...rest } = props;
    void _v; void _s; void _a; void _c; void _ch;
    if (href.startsWith("/") && !href.startsWith("//")) {
      return (
        <Link href={href} prefetch={prefetch ?? false} className={cls} {...rest}>
          {inner}
        </Link>
      );
    }
    return (
      <a href={href} className={cls} {...rest}>
        {inner}
      </a>
    );
  }
  const { variant: _v, size: _s, arrow: _a, className: _c, children: _ch, type, ...rest } = props as BtnProps;
  void _v; void _s; void _a; void _c; void _ch;
  return (
    <button type={type ?? "button"} className={cls} {...rest}>
      {inner}
    </button>
  );
}
