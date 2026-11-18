"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { webglAvailable } from "@/lib/landing/webgl";

const SceneCanvas = dynamic(() => import("./SceneCanvas"), { ssr: false });

/** Фон лендинга. Сначала – CSS-градиент (он же запасной вариант без WebGL и при prefers-reduced-motion),
 *  WebGL-сцена подгружается после загрузки страницы и плавно заменяет его. */
export function SceneLayer() {
  const [run, setRun] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || !webglAvailable()) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const go = () => {
      timer = setTimeout(() => setRun(true), 400);
    };
    if (document.readyState === "complete") go();
    else window.addEventListener("load", go, { once: true });
    return () => {
      clearTimeout(timer);
      window.removeEventListener("load", go);
    };
  }, []);

  return (
    <>
      <div className="fallback" hidden={ready} />
      {run && <SceneCanvas onReady={() => setReady(true)} onFail={() => setRun(false)} />}
    </>
  );
}
