"use client";

import { useEffect, useRef } from "react";
import { startScene } from "@/lib/landing/scene";

/** Холст с WebGL-сценой. Загружается лениво (next/dynamic, ssr: false) – Three.js не попадает в первый JS страницы. */
export default function SceneCanvas({ onReady, onFail }: { onReady: () => void; onFail: () => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const cb = useRef({ onReady, onFail });
  cb.current = { onReady, onFail };

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const chapters = Array.from(document.querySelectorAll<HTMLElement>("main > section"));
    let ctl: ReturnType<typeof startScene> = null;
    try {
      ctl = startScene(canvas, chapters);
    } catch {
      ctl = null;
    }
    if (ctl) cb.current.onReady();
    else cb.current.onFail();
    return () => ctl?.destroy();
  }, []);

  return <canvas ref={ref} className="stage" aria-hidden="true" />;
}
