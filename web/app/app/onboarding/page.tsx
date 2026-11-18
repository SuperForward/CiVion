import { Suspense } from "react";
import { Onboarding } from "@/components/business/Onboarding";
import { Skeleton } from "@/components/ui/primitives";

export const metadata = { title: "Анкета бизнеса" };

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <Onboarding />
    </Suspense>
  );
}
