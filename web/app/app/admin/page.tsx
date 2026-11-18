"use client";

import { useUser } from "@/components/app/AppShell";
import { SectionPlaceholder } from "@/components/app/SectionPlaceholder";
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
  return <SectionPlaceholder id="admin" />;
}
