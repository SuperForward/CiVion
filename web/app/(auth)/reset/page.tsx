import type { Metadata } from "next";
import { Suspense } from "react";
import { AuthShell } from "@/components/auth/AuthShell";
import { ResetForm } from "@/components/auth/forms";
import { Skeleton } from "@/components/ui/primitives";

export const metadata: Metadata = { title: "Новый пароль" };

export default function ResetPage() {
  return (
    <AuthShell title="Новый пароль" lead="Придумайте пароль не короче 10 символов.">
      <Suspense fallback={<Skeleton className="h-32 w-full" />}>
        <ResetForm />
      </Suspense>
    </AuthShell>
  );
}
