"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { ApiError, auth } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Field, FormError, safeNext } from "./fields";

const errText = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : "Что-то пошло не так. Повторите позже.");

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await auth.login(email, password);
      const next = safeNext(new URLSearchParams(window.location.search).get("next"));
      router.replace(next);
      router.refresh();
    } catch (err) {
      setError(errText(err));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <FormError message={error} />
      <Field label="Почта" type="email" name="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      <Field label="Пароль" type="password" name="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
      <div className="text-right text-[14px]">
        <Link href="/forgot" className="text-ink2 underline-offset-4 hover:underline">
          Забыли пароль?
        </Link>
      </div>
      <Button type="submit" variant="white" size="lg" disabled={busy || !email || !password}>
        {busy ? "Входим…" : "Войти"}
      </Button>
    </form>
  );
}

export function RegisterForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const short = password.length > 0 && password.length < 10;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 10) return setError("Пароль должен быть не короче 10 символов.");
    if (!consent) return setError("Нужно согласие на обработку персональных данных.");
    setBusy(true);
    setError(null);
    try {
      await auth.register(email, password, consent);
      router.replace("/app");
      router.refresh();
    } catch (err) {
      setError(errText(err));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <FormError message={error} />
      <Field label="Почта" type="email" name="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      <Field
        label="Пароль"
        type="password"
        name="password"
        autoComplete="new-password"
        required
        minLength={10}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        hint="Не короче 10 символов"
        error={short ? "Пока меньше 10 символов" : null}
      />
      <label className="flex cursor-pointer items-start gap-3 text-[14px] leading-snug text-ink2">
        <input
          type="checkbox"
          name="consent"
          checked={consent}
          onChange={(e) => setConsent(e.target.checked)}
          className="mt-0.5 h-5 w-5 shrink-0 accent-[#a9d3ef]"
        />
        <span>
          Я согласен на обработку персональных данных и принимаю{" "}
          <Link href="/privacy" target="_blank" className="text-ink underline underline-offset-4">
            политику конфиденциальности
          </Link>
        </span>
      </label>
      <Button type="submit" variant="white" size="lg" disabled={busy || !email || !password}>
        {busy ? "Создаём аккаунт…" : "Создать аккаунт"}
      </Button>
    </form>
  );
}

export function ForgotForm() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await auth.forgot(email);
      setDone(r.message);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  }

  if (done)
    return (
      <div role="status" className="grid gap-5">
        <p className="text-[16px] leading-snug">{done}</p>
        <Button href="/login" variant="ghost" size="lg">
          Вернуться ко входу
        </Button>
      </div>
    );
  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <FormError message={error} />
      <Field label="Почта" type="email" name="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      <Button type="submit" variant="white" size="lg" disabled={busy || !email}>
        {busy ? "Отправляем…" : "Отправить ссылку"}
      </Button>
    </form>
  );
}

export function ResetForm() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 10) return setError("Пароль должен быть не короче 10 символов.");
    setBusy(true);
    setError(null);
    try {
      const r = await auth.reset(token, password);
      setDone(r.message);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  }

  if (!token)
    return (
      <div className="grid gap-5">
        <FormError message="В ссылке нет токена. Запросите сброс пароля заново." />
        <Button href="/forgot" variant="ghost" size="lg">
          Запросить ссылку
        </Button>
      </div>
    );
  if (done)
    return (
      <div role="status" className="grid gap-5">
        <p className="text-[16px] leading-snug">{done}</p>
        <Button href="/login" variant="white" size="lg">
          Войти
        </Button>
      </div>
    );
  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <FormError message={error} />
      <Field label="Новый пароль" type="password" name="password" autoComplete="new-password" required minLength={10} hint="Не короче 10 символов" value={password} onChange={(e) => setPassword(e.target.value)} />
      <Button type="submit" variant="white" size="lg" disabled={busy || !password}>
        {busy ? "Сохраняем…" : "Сохранить пароль"}
      </Button>
    </form>
  );
}
