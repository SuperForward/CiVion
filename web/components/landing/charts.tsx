"use client";

import { useEffect, useId, useRef } from "react";
import { drawArt, type ArtKind } from "@/lib/landing/art";

/* ---------- график в дашборде (SVG, статический) ---------- */
export function DashChart() {
  const hist = [52, 55, 49, 58, 62, 60, 66, 63, 70, 68, 74, 72, 79, 76, 82];
  const fc = [84, 86, 83, 89, 91, 94];
  const W = 600;
  const H = 230;
  const n = hist.length + fc.length - 1;
  const X = (i: number) => (i / n) * W;
  const Y = (v: number) => H - 18 - ((v - 40) / 60) * (H - 40);
  let d = `M${X(0)} ${Y(hist[0])}`;
  for (let i = 1; i < hist.length; i++) d += ` L${X(i)} ${Y(hist[i])}`;
  const area = `${d} L${X(hist.length - 1)} ${H} L0 ${H} Z`;
  const j0 = hist.length - 1;
  let f = `M${X(j0)} ${Y(hist[j0])}`;
  let up = "";
  let lo = "";
  for (let k = 0; k < fc.length; k++) {
    const jj = j0 + k + 1;
    const s = 2 + k * 1.6;
    f += ` L${X(jj)} ${Y(fc[k])}`;
    up += `${k ? " L" : "L"}${X(jj)} ${Y(fc[k] + s)}`;
    lo = ` L${X(jj)} ${Y(fc[k] - s)}${lo}`;
  }
  const band = `M${X(j0)} ${Y(hist[j0])} ${up}${lo} Z`;
  const gid = useId().replace(/:/g, "");
  return (
    <svg className="d-chart" viewBox="0 0 600 230" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={`ga${gid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity=".22" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
      </defs>
      {[0, 1, 2, 3].map((g) => (
        <line key={g} x1="0" x2="600" y1={20 + g * 60} y2={20 + g * 60} stroke="rgba(255,255,255,.06)" />
      ))}
      <path d={area} fill={`url(#ga${gid})`} />
      <path d={band} fill="rgba(169,211,239,.12)" />
      <path d={d} fill="none" stroke="#fff" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
      <path d={f} fill="none" stroke="#a9d3ef" strokeWidth="1.6" strokeDasharray="5 5" vectorEffect="non-scaling-stroke" />
      <line x1={X(j0)} x2={X(j0)} y1="10" y2={H} stroke="rgba(255,255,255,.18)" strokeDasharray="2 4" />
      <text x={X(j0) + 8} y="22" fill="rgba(255,255,255,.62)" fontSize="11" fontFamily="Onest, sans-serif">
        прогноз
      </text>
    </svg>
  );
}

/* ---------- сезонная кривая ниши ---------- */
export function SeasonChart({ values }: { values: number[] }) {
  const W = 600;
  const H = 150;
  const X = (i: number) => (i / 11) * W;
  const Y = (x: number) => H - 10 - (x / 100) * (H - 26);
  let d = `M${X(0)} ${Y(values[0])}`;
  for (let i = 1; i < 12; i++) {
    const cx = (X(i - 1) + X(i)) / 2;
    d += ` C${cx} ${Y(values[i - 1])} ${cx} ${Y(values[i])} ${X(i)} ${Y(values[i])}`;
  }
  const peak = values.indexOf(Math.max(...values));
  const gid = useId().replace(/:/g, "");
  return (
    <svg className="season" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={`sg${gid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#a9d3ef" stopOpacity=".28" />
          <stop offset="1" stopColor="#a9d3ef" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${d} L${W} ${H} L0 ${H} Z`} fill={`url(#sg${gid})`} />
      <path d={d} fill="none" stroke="#fff" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
      <circle cx={X(peak)} cy={Y(values[peak])} r="4" fill="#fff" />
    </svg>
  );
}

/* ---------- иллюстрации в карточках ---------- */
export function ArtCanvas({ kind }: { kind: ArtKind }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cv = ref.current;
    if (!cv) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const draw = () => drawArt(cv, kind);
    // рисуем, когда карточка рядом с экраном: иллюстрации не нужны при первой отрисовке страницы
    const io = new IntersectionObserver(
      (es) => {
        if (es.some((e) => e.isIntersecting)) {
          draw();
          io.disconnect();
        }
      },
      { rootMargin: "400px 0px" },
    );
    io.observe(cv);
    const onResize = () => {
      clearTimeout(timer);
      timer = setTimeout(draw, 200);
    };
    window.addEventListener("resize", onResize);
    return () => {
      io.disconnect();
      clearTimeout(timer);
      window.removeEventListener("resize", onResize);
    };
  }, [kind]);
  return <canvas ref={ref} aria-hidden="true" />;
}

/* ---------- графики, выходящие из-под панели дашборда ---------- */
function rng(seed: number) {
  return function () {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
}
function walk(seed: number, n: number, smooth: number, waves: number): number[] {
  const R = rng(seed);
  let v = 0;
  const out: number[] = [];
  for (let i = 0; i < n; i++) {
    v = v * smooth + (R() - 0.5) * 0.5;
    const x = i / (n - 1);
    out.push(Math.sin(x * Math.PI * waves + seed) * 0.55 + v * 0.6);
  }
  const m = out.reduce((a, o) => Math.max(a, Math.abs(o)), 0);
  return out.map((o) => o / m);
}

/** Линии за панелью: амплитуда зависит от расстояния панели до центра окна (плавная кривая от 0 до 1). */
export function DashLines({ children }: { children: React.ReactNode }) {
  const wrap = useRef<HTMLDivElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const wrapEl = wrap.current;
    const canvas = cv.current;
    if (!wrapEl || !canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let dpr = 1, W = 0, H = 0, PH = 0, ext = 0, last = -1, raf = 0;
    let series: { p: number[]; col: string; w: number; k: number }[] = [];

    function size() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      PH = wrapEl!.offsetHeight;
      ext = Math.min(260, window.innerHeight * 0.28);
      W = canvas!.clientWidth;
      H = PH + ext * 2 + 20;
      canvas!.style.height = H + "px";
      canvas!.width = Math.round(W * dpr);
      canvas!.height = Math.round(H * dpr);
      series = [
        { p: walk(7, 260, 0.9, 3.4), col: "rgba(255,255,255,.9)", w: 1.6, k: 1 },
        { p: walk(19, 220, 0.86, 2.6), col: "rgba(169,211,239,.85)", w: 1.4, k: 0.85 },
        { p: walk(31, 200, 0.8, 4.2), col: "rgba(111,143,201,.8)", w: 1.2, k: 0.7 },
      ];
      last = -1;
      update();
    }
    function draw(v: number) {
      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx!.clearRect(0, 0, W, H);
      const cy = H / 2;
      const half = PH / 2;
      for (const S of series) {
        const n = S.p.length;
        ctx!.beginPath();
        for (let i = 0; i < n; i++) {
          const x = (i / (n - 1)) * W;
          const a = (half * 0.82 + ext * v) * S.k;
          const y = cy - S.p[i] * a;
          if (i) ctx!.lineTo(x, y);
          else ctx!.moveTo(x, y);
        }
        ctx!.strokeStyle = S.col;
        ctx!.lineWidth = S.w;
        ctx!.stroke();
      }
    }
    function update() {
      raf = 0;
      const r = wrapEl!.getBoundingClientRect();
      const vh = window.innerHeight;
      const d = Math.abs(r.top + r.height / 2 - vh / 2) / (vh * 0.75);
      let v = reduce ? 1 : Math.max(0, Math.min(1, 1 - d));
      v = v * v * (3 - 2 * v);
      if (Math.abs(v - last) > 0.002) {
        last = v;
        draw(v);
      }
    }
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    size();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", size);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", size);
    };
  }, []);

  return (
    <div className="dash-wrap" ref={wrap}>
      <canvas className="dash-lines" ref={cv} aria-hidden="true" />
      {children}
    </div>
  );
}
