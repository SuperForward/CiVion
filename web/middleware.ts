import { NextResponse, type NextRequest } from "next/server";

const COOKIE = "civion_session";
// адрес API фиксируется при сборке (так же, как rewrites в next.config.mjs)
const API_ORIGIN = (process.env.API_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "");

type Session = "yes" | "no" | "unknown";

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
    if (r.ok) return "yes";
    if (r.status === 401) return "no";
    return "unknown";
  } catch {
    return "unknown";
  }
}

export async function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;
  const session = await hasSession(req);

  if (pathname.startsWith("/app")) {
    if (session === "no") {
      const url = req.nextUrl.clone();
      url.pathname = "/login";
      url.search = `?next=${encodeURIComponent(pathname + search)}`;
      return NextResponse.redirect(url);
    }
    return NextResponse.next();
  }

  // /login и /register: уже вошедшего отправляем в приложение
  if (session === "yes") {
    const url = req.nextUrl.clone();
    url.pathname = "/app";
    url.search = "";
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = { matcher: ["/app", "/app/:path*", "/login", "/register"] };
