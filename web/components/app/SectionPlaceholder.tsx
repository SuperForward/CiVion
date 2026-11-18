import { PLACEHOLDERS } from "@/lib/nav";
import { Button } from "@/components/ui/Button";
import { EmptyState, PageHeader } from "@/components/ui/primitives";

/** Оформленная заглушка раздела: что здесь появится и на каком этапе. */
export function SectionPlaceholder({ id }: { id: string }) {
  const p = PLACEHOLDERS[id];
  return (
    <>
      <PageHeader eyebrow={p.eyebrow} title={p.title} lead={p.lead} />
      <EmptyState
        title={p.emptyTitle}
        stage={p.stage}
        action={
          id !== "market" ? (
            <Button href="/app/market" variant="solid" size="sm">
              Открыть «Рынок и макро»
            </Button>
          ) : undefined
        }
      >
        {p.body}
      </EmptyState>
    </>
  );
}
