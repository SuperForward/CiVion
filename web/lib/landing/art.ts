/** Иллюстрации в карточках лендинга: рисуются один раз на canvas (точечные «планеты», волны). */

export type ArtKind = "globe" | "bubble" | "wave" | "wave2" | "globe2" | "bubble2";

function rng(seed: number) {
  return function () {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
}

export function drawArt(cv: HTMLCanvasElement, kind: ArtKind): void {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = cv.clientWidth;
  const H = cv.clientHeight;
  if (!W || !H) return;
  cv.width = Math.round(W * dpr);
  cv.height = Math.round(H * dpr);
  const c = cv.getContext("2d");
  if (!c) return;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  const R = rng(kind.length * 977 + 13);

  const bg = c.createLinearGradient(0, 0, 0, H);
  bg.addColorStop(0, "#05041f");
  bg.addColorStop(1, "#02021a");
  c.fillStyle = bg;
  c.fillRect(0, 0, W, H);
  // далёкая планета в углу
  c.save();
  c.beginPath();
  c.arc(W * 1.02, -H * 0.02, W * 0.26, 0, Math.PI * 2);
  const pg = c.createRadialGradient(W * 0.9, H * 0.12, 2, W * 1.02, -H * 0.02, W * 0.26);
  pg.addColorStop(0, "#0b1b4a");
  pg.addColorStop(0.92, "#071233");
  pg.addColorStop(1, "#5b8be0");
  c.fillStyle = pg;
  c.fill();
  c.restore();
  c.strokeStyle = "rgba(120,170,255,.55)";
  c.lineWidth = 1.2;
  c.beginPath();
  c.arc(W * 1.02, -H * 0.02, W * 0.26, Math.PI * 0.5, Math.PI * 1.05);
  c.stroke();
  c.globalCompositeOperation = "lighter";

  function dot(x: number, y: number, r: number, a: number) {
    c!.fillStyle = "rgba(90,150,255," + a + ")";
    c!.beginPath();
    c!.arc(x, y, r, 0, 6.283);
    c!.fill();
  }

  function globe(cx: number, cy: number, rad: number, n: number, glass: boolean) {
    const g = c!.createRadialGradient(cx, cy, rad * 0.2, cx, cy, rad * 1.4);
    g.addColorStop(0, "rgba(40,90,220,.22)");
    g.addColorStop(1, "rgba(0,0,0,0)");
    c!.fillStyle = g;
    c!.beginPath();
    c!.arc(cx, cy, rad * 1.4, 0, 6.283);
    c!.fill();
    const gold = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < n; i++) {
      const y = 1 - (i / (n - 1)) * 2;
      const r = Math.sqrt(1 - y * y);
      const th = gold * i;
      const x = Math.cos(th) * r;
      const z = Math.sin(th) * r;
      if (z < -0.05) continue;
      const land = Math.sin(x * 5.1 + y * 2.3) + Math.cos(y * 6.2 - x * 1.7) * 0.8 + Math.sin(th * 0.7) * 0.3;
      if (land < 0.15) continue;
      const lit = 0.25 + 0.75 * Math.max(0, -x * 0.5 + y * 0.3 + z * 0.8);
      dot(cx + x * rad, cy - y * rad, 0.6 + lit * 1.1, 0.15 + lit * 0.75);
    }
    if (glass) {
      c!.globalCompositeOperation = "source-over";
      c!.strokeStyle = "rgba(200,225,255,.55)";
      c!.lineWidth = 1.4;
      c!.beginPath();
      c!.arc(cx, cy, rad * 1.32, Math.PI * 1.05, Math.PI * 1.55);
      c!.stroke();
      c!.strokeStyle = "rgba(120,170,255,.35)";
      c!.lineWidth = 1;
      c!.beginPath();
      c!.arc(cx, cy, rad * 1.32, 0, 6.283);
      c!.stroke();
      const hg = c!.createRadialGradient(cx - rad * 0.5, cy - rad * 0.7, 1, cx - rad * 0.5, cy - rad * 0.7, rad * 0.9);
      hg.addColorStop(0, "rgba(255,255,255,.18)");
      hg.addColorStop(1, "rgba(255,255,255,0)");
      c!.fillStyle = hg;
      c!.beginPath();
      c!.arc(cx, cy, rad * 1.32, 0, 6.283);
      c!.fill();
      c!.globalCompositeOperation = "lighter";
      for (let e = 0; e < 3; e++) {
        c!.strokeStyle = "rgba(90,150,255," + (0.35 - e * 0.08) + ")";
        c!.setLineDash([2, 5]);
        c!.beginPath();
        c!.ellipse(cx, cy + rad * 0.1, rad * (1.6 + e * 0.22), rad * (0.32 + e * 0.06), 0, 0, 6.283);
        c!.stroke();
      }
      c!.setLineDash([]);
    }
  }

  function wave(lines: number, density: number) {
    for (let l = 0; l < lines; l++) {
      const phase = R() * 6;
      const amp = H * (0.05 + R() * 0.07);
      const base = H * (0.52 + (l - lines / 2) * 0.012);
      for (let i = 0; i < density; i++) {
        const x = (i / density) * W;
        const y = base + Math.sin((x / W) * 6.2 + phase) * amp + Math.sin((x / W) * 15 + phase * 2) * amp * 0.25;
        const a = 0.08 + Math.pow(Math.sin((i / density) * Math.PI), 2) * 0.5;
        dot(x, y + (R() - 0.5) * 4, 0.5 + R() * 1.1, a);
      }
    }
    for (let s = 0; s < 260; s++) dot(R() * W, H * 0.3 + R() * H * 0.6, R() * 0.9, R() * 0.4);
  }

  if (kind === "globe" || kind === "globe2")
    globe(W * 0.5, H * (kind === "globe" ? 0.62 : 0.55), Math.min(W, H) * (kind === "globe" ? 0.4 : 0.33), kind === "globe" ? 1600 : 2200, false);
  if (kind === "bubble" || kind === "bubble2") globe(W * 0.5, H * 0.55, Math.min(W, H) * 0.24, 1100, true);
  if (kind === "wave" || kind === "wave2") wave(kind === "wave" ? 18 : 26, kind === "wave" ? 160 : 260);
  c.globalCompositeOperation = "source-over";
}
