import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { LoginForm } from "@/components/auth/forms";

export const metadata: Metadata = { title: "Вход" };

export default function LoginPage() {
  return (
    <AuthShell
      title="Войти в CiVion"
      lead="Прогнозы, риски и налоги вашего бизнеса в одном месте."
      footer={
        <>
          Нет аккаунта?{" "}
          <Link href="/register" className="text-ink underline underline-offset-4">
            Зарегистрироваться
          </Link>
        </>
      }
    >
      <LoginForm />
    </AuthShell>
  );
}
