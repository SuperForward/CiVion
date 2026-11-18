import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { RegisterForm } from "@/components/auth/forms";

export const metadata: Metadata = { title: "Регистрация" };

export default function RegisterPage() {
  return (
    <AuthShell
      title="Создать аккаунт"
      lead="Займёт минуту: почта, пароль и согласие на обработку данных."
      footer={
        <>
          Уже есть аккаунт?{" "}
          <Link href="/login" className="text-ink underline underline-offset-4">
            Войти
          </Link>
        </>
      }
    >
      <RegisterForm />
    </AuthShell>
  );
}
