import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { ForgotForm } from "@/components/auth/forms";

export const metadata: Metadata = { title: "Восстановление пароля" };

export default function ForgotPage() {
  return (
    <AuthShell
      title="Забыли пароль?"
      lead="Укажите почту: если аккаунт существует, мы пришлём ссылку для сброса."
      footer={
        <Link href="/login" className="text-ink underline underline-offset-4">
          Вернуться ко входу
        </Link>
      }
    >
      <ForgotForm />
    </AuthShell>
  );
}
