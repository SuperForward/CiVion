import { NextResponse, type NextRequest } from "next/server";

const COOKIE = "civion_session";
// адрес API фиксируется при сборке (так же, как rewrites в next.config.mjs)
const API_ORIGIN = (process.env.API_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "");

type Session = "yes" | "guest" | "no" | "unknown";

/** Политика безопасности контента: только свой origin и Google Fonts. 'unsafe-inline' для скриптов нужен самому Next.js
 *  (встроенные скрипты гидратации), 'unsafe-eval' – только в режиме разработки. */
function csp(): string {
  const dev = process.env.NODE_ENV !== "production";
  return [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com data:",
    "img-src 'self' data: blob:",
    `connect-src 'self'${dev ? " ws:" : ""}`,
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

function secure(res: NextResponse): NextResponse {
  res.headers.set("Content-Security-Policy", csp());
  res.headers.set("X-Frame-Options", "DENY");
  res.headers.set("X-Content-Type-Options", "nosniff");
  res.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  res.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()");
  if ((process.env.CIVION_ENV || "").toLowerCase() === "prod") {
    res.headers.set("Strict-Transport-Security", "max-age=31536000; includeSubDomains");
  }
  return res;
}

/** Проверка сессии на сервере: cookie есть – спрашиваем API. Если API недоступен, не выкидываем пользователя – страница сама покажет ошибку. */
async function hasSession(req: NextRequest): Promise<Session> {
  const token = req.cookies.get(COOKIE)?.value;
  if (!token) return "no";
  try {
    const r = await fetch(`${API_ORIGIN}/api/auth/me`, {
      headers: { cookie: `${COOKIE}=${token}`, accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (r.ok) {
      const j = (await r.json().catch(() => null)) as { user?: { role?: string } } | null;
      return j?.user?.role === "guest" ? "guest" : "yes";
    }
    if (r.status === 401) return "no";
    return "unknown";
  } catch {
    return "unknown";
  }
}

export async function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;

  // /api/* проксируется на FastAPI, у API свои заголовки; остальные страницы без проверки сессии – только заголовки
  if (!(pathname === "/app" || pathname.startsWith("/app/") || pathname === "/login" || pathname === "/register")) {
    return secure(NextResponse.next());
  }

  const session = await hasSession(req);

  if (pathname.startsWith("/app")) {
    if (session === "no") {
      const url = req.nextUrl.clone();
      url.pathname = "/login";
      url.search = `?next=${encodeURIComponent(pathname + search)}`;
      return secure(NextResponse.redirect(url));
    }
    return secure(NextResponse.next());
  }

  // /login и /register: уже вошедшего отправляем в приложение
  if (session === "yes") {
    const url = req.nextUrl.clone();
    url.pathname = "/app";
    url.search = "";
    return secure(NextResponse.redirect(url));
  }
  return secure(NextResponse.next());
}

export const config = { matcher: ["/((?!api/|_next/static|_next/image|favicon.ico|icon.svg|.*\\.(?:png|jpg|jpeg|svg|webp|woff2?|ico|txt|map)$).*)"] };
