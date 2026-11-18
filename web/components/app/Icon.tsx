import type { IconName } from "@/lib/nav";

const P: Record<IconName, string> = {
  pulse: "M3 12h4l2-6 4 12 2-6h6",
  forecast: "M3 17l5-5 4 3 8-9M16 6h4v4",
  market: "M4 20V10m6 10V4m6 16v-7m4 7H2",
  niches: "M12 3l9 5-9 5-9-5 9-5zm-9 9l9 5 9-5m-18 4l9 5 9-5",
  risks: "M12 3l9 16H3L12 3zm0 6v5m0 3v.01",
  taxes: "M6 4h12v16l-3-2-3 2-3-2-3 2V4zm3 5h6m-6 4h6",
  events: "M4 5h16v14H4V5zm4 4h8m-8 4h5",
  plan: "M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2",
  reports: "M7 3h8l4 4v14H7V3zm8 0v4h4M10 12h6m-6 4h6",
  data: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  bell: "M6 16V11a6 6 0 0112 0v5l2 2H4l2-2zm4 4a2 2 0 004 0",
  help: "M12 21a9 9 0 100-18 9 9 0 000 18zm-2-11a2 2 0 114 0c0 1.5-2 1.7-2 3.2M12 17v.01",
  settings: "M12 15a3 3 0 100-6 3 3 0 000 6zm7.4-3a7.4 7.4 0 00-.1-1.2l2-1.6-2-3.4-2.4 1a7.6 7.6 0 00-2-1.2L14.5 3h-4l-.4 2.6a7.6 7.6 0 00-2 1.2l-2.4-1-2 3.4 2 1.6a7.4 7.4 0 000 2.4l-2 1.6 2 3.4 2.4-1a7.6 7.6 0 002 1.2l.4 2.6h4l.4-2.6a7.6 7.6 0 002-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z",
  admin: "M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6l8-3zm-3 9l2 2 4-4",
};

export function Icon({ name, className = "h-5 w-5" }: { name: IconName; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <path d={P[name]} />
    </svg>
  );
}
