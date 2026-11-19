"use client";

import { useUser } from "@/components/app/AppShell";
import { AdminTaxReviews } from "@/components/business/AdminTaxReviews";
import { AdminPanel } from "@/components/stage10/AdminPanel";
import { EmptyState, PageHeader } from "@/components/ui/primitives";

export default function AdminPage() {
  const { user } = useUser();
  if (user.role !== "admin")
    return (
      <>
        <PageHeader eyebrow="Служебное" title="Админка" />
        <EmptyState title="Нет доступа">Раздел доступен только администраторам.</EmptyState>
      </>
    );
  return (
    <>
      <PageHeader eyebrow="Служебное" title="Админка" lead="Источники, запуски, точность моделей, очередь задач, изменения налогового законодательства и пользователи." />
      <div className="grid gap-5">
        <AdminPanel />
        <AdminTaxReviews />
      </div>
    </>
  );
}
