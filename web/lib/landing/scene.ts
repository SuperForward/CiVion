/** WebGL-сцена лендинга: матовый шар с кольцами из частиц, рифлёное стекло слева, горизонт-планета в финале.
 *  Параметры сцены плавно интерполируются по главам страницы (атрибут data-scene), курсор даёт лёгкий параллакс.
 *  Сцена ставится на паузу, когда вкладка скрыта, и сама снижает разрешение, если кадры медленные. */
import * as THREE from "three";

THREE.ColorManagement.enabled = false; // цвета шейдеров – как в утверждённом прототипе, без конвертации sRGB

export type SceneController = { destroy: () => void };

type Params = { x: number; y: number; r: number; px: number; py: number; pr: number; beam: number; glass: number; ringA: number };
type Colors = { a: string; b: string; c: string };
type SceneDef = Params & Colors;
type Cur = Params & { a: number[]; b: number[]; c: number[] };

const KEYS: (keyof Params)[] = ["x", "y", "r", "px", "py", "pr", "beam", "glass", "ringA"];
const CKEYS: (keyof Colors)[] = ["a", "b", "c"];

function hex(h: string): number[] {
  return [parseInt(h.slice(1, 3), 16) / 255, parseInt(h.slice(3, 5), 16) / 255, parseInt(h.slice(5, 7), 16) / 255];
}

/** 0 – hero (тёмная, луч), 1 – источники (светлая сталь), 2 – ниши и результат (тёмная), 3 – финал (светлая, горизонт). */
function scenes(hw: number, hh: number): SceneDef[] {
  const m = window.innerWidth < 900;
  const asp = window.innerWidth / Math.max(1, window.innerHeight);
  return [
    { x: m ? hw * 0.35 : hw * 0.42, y: hh * 0.74, r: m ? 0.78 : 1.12, px: asp * 0.5 + 0.25, py: -1.32, pr: 1.0, a: "#111b42", b: "#050a24", c: "#34508c", beam: 0.5, glass: m ? 0.62 : 0.5, ringA: 1 },
    { x: 0, y: -hh * 1.02, r: m ? 1.1 : 1.55, px: asp * 0.5 + 0.25, py: -3.5, pr: 1.0, a: "#8495b6", b: "#4d5e86", c: "#c9d6ee", beam: 0.18, glass: m ? 0.62 : 0.5, ringA: 0.9 },
    { x: m ? hw * 0.5 : hw * 0.78, y: -hh * 0.05, r: m ? 0.9 : 1.3, px: -asp * 0.5 - 0.4, py: -3.5, pr: 1.0, a: "#142049", b: "#040922", c: "#34548f", beam: 0.4, glass: m ? 0.62 : 0.48, ringA: 1 },
    { x: m ? 0 : hw * 0.2, y: hh * 0.72, r: m ? 0.85 : 1.05, px: 0, py: -3.25, pr: 3.0, a: "#97a6c3", b: "#6a7a9c", c: "#dbe4f5", beam: 0.12, glass: m ? 0.62 : 0.48, ringA: 0.75 },
  ];
}

export function startScene(canvas: HTMLCanvasElement, chapters: HTMLElement[]): SceneController | null {
  const small = window.innerWidth < 760;
  let renderer: THREE.WebGLRenderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "high-performance" });
  } catch {
    return null;
  }
  if (!renderer.getContext()) return null;

  let dpr = Math.min(window.devicePixelRatio || 1, small ? 1.5 : 1.75);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100);
  camera.position.z = 6;

  const sphereMat = new THREE.ShaderMaterial({
    uniforms: {
      uLight: { value: new THREE.Vector3(-0.55, 0.45, 0.7) },
      uBase: { value: new THREE.Color("#02051a") },
      uLit: { value: new THREE.Color("#1a2c5e") },
      uRim: { value: new THREE.Color("#7fb8d4") },
      uRimK: { value: 0.85 },
    },
    vertexShader:
      "varying vec3 vN; varying vec3 vWN; varying vec3 vP; void main(){ vN = normalize(normalMatrix*normal); vWN = normalize(mat3(modelMatrix)*normal); vec4 mv = modelViewMatrix*vec4(position,1.0); vP = mv.xyz; gl_Position = projectionMatrix*mv; }",
    fragmentShader: [
      "uniform vec3 uLight, uBase, uLit, uRim; uniform float uRimK; varying vec3 vN; varying vec3 vWN; varying vec3 vP;",
      "void main(){",
      "  vec3 L = normalize(uLight); vec3 N = normalize(vWN);",
      "  float ndl = dot(N, L);",
      "  float diff = smoothstep(-0.15, 1.0, ndl);",
      "  vec3 V = normalize(-vP); float fr = pow(1.0 - max(dot(normalize(vN), V), 0.0), 2.6);",
      "  vec3 col = mix(uBase, uLit, diff * diff * 0.9);",
      "  float glow = pow(max(dot(N, normalize(L + vec3(0.0,0.0,1.0))), 0.0), 6.0);",
      "  col += uLit * glow * 0.35;",
      "  float rimSide = smoothstep(-0.45, 0.35, dot(N, normalize(vec3(-L.x, -L.y*1.2, 0.2))));",
      "  col += uRim * fr * (0.35 + 0.9 * rimSide) * uRimK;",
      "  gl_FragColor = vec4(col, 1.0);",
      "}",
    ].join("\n"),
  });
  const orb = new THREE.Group();
  scene.add(orb);
  const sphereGeo = new THREE.SphereGeometry(1, 96, 96);
  const sphere = new THREE.Mesh(sphereGeo, sphereMat);
  orb.add(sphere);

  /* кольца из частиц вокруг шара */
  const N = small ? 5000 : 11000;
  const pos = new Float32Array(N * 3);
  const rnd = new Float32Array(N);
  for (let i = 0; i < N; i++) {
    const ring = Math.random() < 0.62 ? 0 : 1;
    const a = Math.random() * Math.PI * 2;
    const r = ring === 0 ? 1.42 + Math.pow(Math.random(), 1.8) * 0.34 : 1.95 + Math.pow(Math.random(), 2.2) * 0.12;
    pos[i * 3] = Math.cos(a) * r;
    pos[i * 3 + 1] = (Math.random() - 0.5) * 0.018;
    pos[i * 3 + 2] = Math.sin(a) * r;
    rnd[i] = Math.random();
  }
  const rg = new THREE.BufferGeometry();
  rg.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  rg.setAttribute("aRand", new THREE.BufferAttribute(rnd, 1));
  const rU = {
    uPR: { value: dpr },
    uTime: { value: 0 },
    uLight: sphereMat.uniforms.uLight as { value: THREE.Vector3 },
    uAlpha: { value: 1 },
  };
  const ringMat = new THREE.ShaderMaterial({
    uniforms: rU,
    transparent: true,
    depthWrite: false,
    depthTest: true,
    blending: THREE.AdditiveBlending,
    vertexShader: [
      "attribute float aRand; uniform float uPR, uTime; uniform vec3 uLight; varying float vA;",
      "void main(){",
      "  vec4 mv = modelViewMatrix * vec4(position, 1.0);",
      "  gl_Position = projectionMatrix * mv;",
      "  gl_PointSize = (9.0 + aRand * 14.0) * uPR / -mv.z;",
      "  vec3 wp = (modelMatrix * vec4(position,1.0)).xyz;",
      "  float lit = 0.35 + 0.65 * smoothstep(-1.5, 1.5, dot(normalize(wp), normalize(uLight)) * 1.5);",
      "  vA = (0.4 + aRand * 0.6) * lit * (0.75 + 0.25 * sin(uTime * 1.3 + aRand * 40.0));",
      "}",
    ].join("\n"),
    fragmentShader:
      "uniform float uAlpha; varying float vA; void main(){ float d = length(gl_PointCoord - 0.5); if (d > 0.5) discard; gl_FragColor = vec4(vec3(0.78,0.88,1.0), smoothstep(0.5, 0.0, d) * vA * uAlpha); }",
  });
  const rings = new THREE.Points(rg, ringMat);
  rings.rotation.set(1.22, 0, 0.36);
  const ringSpin = new THREE.Group();
  ringSpin.add(rings);
  orb.add(ringSpin);

  const rt = new THREE.WebGLRenderTarget(2, 2, {
    minFilter: THREE.LinearFilter,
    magFilter: THREE.LinearFilter,
    format: THREE.RGBAFormat,
    depthBuffer: true,
  });
  const post = new THREE.Scene();
  const oc = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const cU = {
    tScene: { value: rt.texture },
    uRes: { value: new THREE.Vector2(1, 1) },
    uPR: { value: dpr },
    uTime: rU.uTime,
    uBgA: { value: new THREE.Vector3() },
    uBgB: { value: new THREE.Vector3() },
    uBeamC: { value: new THREE.Vector3() },
    uBeam: { value: 0 },
    uGlass: { value: 0.5 },
    uRib: { value: 1 },
    uGrain: { value: 0.05 },
    uPc: { value: new THREE.Vector2(0, -9) },
    uPr: { value: 1 },
    uLight2: { value: new THREE.Vector2(-0.4, 1.0) },
  };
  const planeGeo = new THREE.PlaneGeometry(2, 2);
  const postMat = new THREE.ShaderMaterial({
    uniforms: cU,
    depthTest: false,
    depthWrite: false,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: [
      "uniform sampler2D tScene; uniform vec2 uRes; uniform float uPR, uTime, uBeam, uGlass, uRib, uGrain;",
      "uniform vec3 uBgA, uBgB, uBeamC; uniform vec2 uPc, uLight2; uniform float uPr; varying vec2 vUv;",
      "float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }",
      "vec3 bgAt(vec2 uv){",
      "  float t = clamp(uv.y * 0.75 + (1.0 - uv.x) * 0.25, 0.0, 1.0);",
      "  vec3 c = mix(uBgB, uBgA, smoothstep(0.0, 1.0, t));",
      "  float bc = dot(uv - vec2(0.0, 1.0), normalize(vec2(0.78, -1.0)));",
      "  c += uBeamC * uBeam * exp(-pow((bc - 0.22) / 0.11, 2.0));",
      "  c += uBeamC * uBeam * 0.45 * exp(-pow((bc - 0.42) / 0.06, 2.0));",
      "  float asp = uRes.x / uRes.y;",
      "  vec2 p = vec2((uv.x - 0.5) * asp, uv.y - 0.5);",
      "  vec2 dp = p - uPc; float d = length(dp) - uPr;",
      "  vec2 n = normalize(dp); float lit = dot(n, normalize(uLight2));",
      "  vec3 body = mix(vec3(0.012,0.03,0.10), vec3(0.07,0.13,0.28), smoothstep(-0.6, 1.0, lit) * smoothstep(-0.35, 0.0, d));",
      "  float aa = 1.5 / uRes.y;",
      "  float inside = 1.0 - smoothstep(-aa, aa, d);",
      "  c = mix(c, body, inside);",
      "  float rim = exp(d * 55.0) * inside * (0.25 + 0.75 * smoothstep(-0.2, 0.9, lit));",
      "  c += vec3(0.45, 0.72, 0.86) * rim * 0.75;",
      "  c += vec3(0.45, 0.72, 0.86) * exp(-abs(d) * 160.0) * 0.35 * smoothstep(-0.3, 0.8, lit);",
      "  return c;",
      "}",
      "void main(){",
      "  float glass = (1.0 - smoothstep(uGlass - 0.004, uGlass + 0.004, vUv.x)) * uRib;",
      "  float w = 44.0 * uPR;",
      "  float f = fract(gl_FragCoord.x / w);",
      "  vec2 uv = vUv + vec2((f - 0.5) * 0.055 * glass, 0.0);",
      "  float px = glass * 2.5 * uPR / uRes.x;",
      "  vec4 s = texture2D(tScene, uv) * 0.4 + texture2D(tScene, uv + vec2(px, 0.0)) * 0.3 + texture2D(tScene, uv - vec2(px, 0.0)) * 0.3;",
      "  vec3 col = bgAt(uv) * (1.0 - clamp(s.a, 0.0, 1.0)) + s.rgb;",
      "  float shade = 0.84 + 0.26 * smoothstep(0.0, 0.85, f) - 0.2 * smoothstep(0.86, 1.0, f);",
      "  col *= mix(1.0, shade, glass);",
      "  col += glass * 0.035 * smoothstep(0.95, 1.0, f);",
      "  vec2 q = vUv - 0.5; col *= 1.0 - dot(q, q) * 0.35;",
      "  col += (hash(gl_FragCoord.xy + fract(uTime * 7.0) * 113.0) - 0.5) * uGrain;",
      "  gl_FragColor = vec4(col, 1.0);",
      "}",
    ].join("\n"),
  });
  post.add(new THREE.Mesh(planeGeo, postMat));

  let sw = -1;
  let sh = -1;
  function resize() {
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    sw = window.innerWidth;
    sh = window.innerHeight;
    renderer.setPixelRatio(dpr);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    rt.setSize(Math.floor(w * dpr), Math.floor(h * dpr));
    cU.uRes.value.set(w * dpr, h * dpr);
    cU.uPR.value = dpr;
    rU.uPR.value = dpr;
  }
  resize();
  window.addEventListener("resize", resize);

  /* курсор: мягкий параллакс */
  let mx = 0, my = 0, smx = 0, smy = 0;
  const onMove = (e: PointerEvent) => {
    mx = (e.clientX / window.innerWidth) * 2 - 1;
    my = (e.clientY / window.innerHeight) * 2 - 1;
  };
  window.addEventListener("pointermove", onMove, { passive: true });

  function activeScene(): number {
    const mid = window.innerHeight * 0.5;
    for (const ch of chapters) {
      const r = ch.getBoundingClientRect();
      if (r.top <= mid && r.bottom > mid) return Number(ch.getAttribute("data-scene")) || 0;
    }
    return 0;
  }

  let cur: Cur | null = null;
  const start = performance.now();
  let last = start;
  let slow = 0, seen = 0, lowered = false;
  let raf = 0;
  let running = false;

  function frame(now: number) {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    if (window.innerWidth < 2 || window.innerHeight < 2) return;
    if (sw !== window.innerWidth || sh !== window.innerHeight) resize();
    const t = (now - start) / 1000;
    rU.uTime.value = t;
    const hh = Math.tan(THREE.MathUtils.degToRad(17.5)) * 6;
    const hw = hh * camera.aspect;
    const S = scenes(hw, hh)[activeScene()];
    if (!cur) {
      cur = { ...(Object.fromEntries(KEYS.map((k) => [k, S[k]])) as Params), a: hex(S.a), b: hex(S.b), c: hex(S.c) };
    }
    const e = 1 - Math.exp(-dt * 1.6);
    for (const k of KEYS) cur[k] += (S[k] - cur[k]) * e;
    for (const k of CKEYS) {
      const h = hex(S[k]);
      for (let j = 0; j < 3; j++) cur[k][j] += (h[j] - cur[k][j]) * e;
    }
    const me = 1 - Math.exp(-dt * 1.4);
    smx += (mx - smx) * me;
    smy += (my - smy) * me;

    orb.position.set(cur.x + smx * 0.07, cur.y - smy * 0.05, 0);
    orb.scale.setScalar(cur.r);
    orb.rotation.set(smy * 0.04, smx * 0.06, 0);
    ringSpin.rotation.y = 0;
    ringSpin.children[0].rotation.y = t * 0.05;
    cU.uPc.value.set(cur.px + smx * 0.01, cur.py);
    cU.uPr.value = cur.pr;
    cU.uLight2.value.set(-0.4 + smx * 0.2, 1.0);
    rU.uLight.value.set(-0.55 + smx * 0.25, 0.45 - smy * 0.2, 0.7);
    rU.uAlpha.value = cur.ringA;
    cU.uBgA.value.set(cur.a[0], cur.a[1], cur.a[2]);
    cU.uBgB.value.set(cur.b[0], cur.b[1], cur.b[2]);
    cU.uBeamC.value.set(cur.c[0], cur.c[1], cur.c[2]);
    cU.uBeam.value = cur.beam;
    cU.uGlass.value = cur.glass;

    renderer.setRenderTarget(rt);
    renderer.setClearColor(0x000000, 0);
    renderer.clear();
    renderer.render(scene, camera);
    renderer.setRenderTarget(null);
    renderer.render(post, oc);

    // слабое устройство: если больше трети кадров медленные – снижаем разрешение до 1x
    if (!lowered && t > 1.5 && t < 8) {
      seen++;
      if (dt > 0.026) slow++;
      if (seen > 90 && slow / seen > 0.35) {
        lowered = true;
        dpr = 1;
        resize();
      }
    }
  }

  function play() {
    if (running) return;
    running = true;
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }
  function pause() {
    running = false;
    cancelAnimationFrame(raf);
  }
  const onVis = () => (document.hidden ? pause() : play());
  document.addEventListener("visibilitychange", onVis);
  if (!document.hidden) play();

  return {
    destroy() {
      pause();
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onMove);
      sphereGeo.dispose();
      sphereMat.dispose();
      rg.dispose();
      ringMat.dispose();
      planeGeo.dispose();
      postMat.dispose();
      rt.dispose();
      renderer.dispose();
    },
  };
}
