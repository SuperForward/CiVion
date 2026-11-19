"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { auth } from "@/lib/api";
import { biz } from "@/lib/business";
import { account } from "@/lib/stage10";

/** «Посмотреть демо» для посетителя без аккаунта: гостевая сессия (только чтение) и демо-бизнес «Цветочный магазин». */
export default function DemoPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        // уже вошедшего пользователя не трогаем: открываем демо в его сессии
        await auth.me().catch(async () => {
          await account.guest();
        });
        const d = await biz.openDemo();
        try {
          localStorage.setItem("civion-business", String(d.id));
        } catch {
          /* без хранилища демо откроется как бизнес по умолчанию */
        }
        if (alive) router.replace("/app");
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "Не удалось открыть демо");
      }
    })();
    return () => {
      alive = false;
    };
  }, [router]);

  return (
    <main className="grid min-h-screen place-items-center bg-bg p-6 text-ink">
      <div className="max-w-md text-center" role="status">
        {error ? (
          <>
            <h1 className="mb-2 text-[24px]">Демо недоступно</h1>
            <p className="mb-4 text-ink2">{error}</p>
            <a className="btn btn-solid" href="/demo">Повторить</a>
          </>
        ) : (
          <>
            <h1 className="mb-2 text-[24px]">Готовим демо</h1>
            <p className="text-ink2">Открываем пример «Цветочный магазин» с придуманными данными…</p>
          </>
        )}
      </div>
    </main>
  );
}
