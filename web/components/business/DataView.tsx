"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { biz, STATUS_LABEL, type UploadItem } from "@/lib/business";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton } from "@/components/ui/primitives";

const TEMPLATES = [
  { kind: "sales", name: "Продажи" },
  { kind: "purchases", name: "Закупки" },
  { kind: "expenses", name: "Расходы" },
  { kind: "staff", name: "Штат и ФОТ" },
];
const ACCEPT = ".xlsx,.csv,.txt";
const MAX_MB = 20;

function size(n: number) {
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} МБ` : `${Math.max(1, Math.round(n / 1024))} КБ`;
}

export function ReadOnlyNote() {
  return (
    <div role="note" className="mb-6 rounded-card border border-line bg-glass2 px-4 py-3 text-[14px] text-ink2">
      Это демо: синтетические данные придуманного цветочного магазина. Менять и загружать файлы в нём нельзя.{" "}
      <Link href="/app/onboarding?new=1" className="underline underline-offset-2 hover:text-ink">
        Создать свой бизнес
      </Link>
    </div>
  );
}

/** Зона загрузки: перетащите файлы или выберите; каждый файл уходит отдельным запросом, результат показывается списком. */
export function UploadZone({ businessId, onUploaded, compact = false }: { businessId: number; onUploaded: () => void; compact?: boolean }) {
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<{ name: string; ok: boolean; text: string }[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const send = useCallback(
    async (files: FileList | File[]) => {
      const list = Array.from(files);
      if (!list.length) return;
      setBusy(true);
      const out: { name: string; ok: boolean; text: string }[] = [];
      for (const f of list) {
        if (f.size > MAX_MB * 1024 * 1024) {
          out.push({ name: f.name, ok: false, text: `Файл больше ${MAX_MB} МБ.` });
          continue;
        }
        try {
          const r = await biz.upload(businessId, f);
          out.push({ name: f.name, ok: true, text: r.duplicate ? "Этот файл уже загружен – повторно не обрабатываем." : `Принят как «${r.upload.kind_name}», идёт обработка.` });
        } catch (e) {
          out.push({ name: f.name, ok: false, text: e instanceof Error ? e.message : "Не удалось загрузить." });
        }
      }
      setLog(out);
      setBusy(false);
      onUploaded();
      if (input.current) input.current.value = "";
    },
    [businessId, onUploaded],
  );

  return (
    <div>
      <div
        data-testid="upload-zone"
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          void send(e.dataTransfer.files);
        }}
        className={`grid justify-items-center gap-3 rounded-card border border-dashed px-6 text-center transition-colors ${compact ? "py-8" : "py-12"} ${drag ? "border-cyan bg-glass3" : "border-line bg-glass2"}`}
      >
        <p className="text-[17px]">Перетащите файлы сюда</p>
        <p className="max-w-xl text-[14px] text-ink2">
          Шаблоны продаж, закупок, расходов и штата (.xlsx, .csv), выписка из банка в формате 1С (.txt), выгрузка чеков ОФД (.csv). До {MAX_MB} МБ на файл.
        </p>
        <label className="btn btn-solid btn-sm cursor-pointer">
          {busy ? "Загружаем…" : "Выбрать файлы"}
          <input
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            data-testid="file-input"
            aria-label="Выбрать файлы для загрузки"
            className="sr-only"
            disabled={busy}
            onChange={(e) => e.target.files && void send(e.target.files)}
          />
        </label>
      </div>
      {log.length > 0 && (
        <ul className="mt-3 grid gap-1.5 text-[14px]" aria-live="polite" data-testid="upload-log">
          {log.map((l, i) => (
            <li key={i} className={l.ok ? "text-ink2" : "text-loss"}>
              <b className="font-medium text-ink">{l.name}:</b> {l.text}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function StatusChip({ s }: { s: UploadItem["status"] }) {
  const tone = s === "parsed" ? "gain" : s === "failed" ? "loss" : "warn";
  return (
    <Chip tone={tone}>
      <span data-testid="upload-status">{STATUS_LABEL[s]}</span>
    </Chip>
  );
}

function Row({ u, canEdit, onDelete }: { u: UploadItem; canEdit: boolean; onDelete: (u: UploadItem) => void }) {
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  return (
    <>
      <tr className="border-b border-line/60 align-top" data-testid="upload-row">
        <td className="py-3 pr-3">
          <div className="max-w-[260px] truncate font-medium" title={u.filename}>{u.filename}</div>
          <div className="text-[12px] text-ink3">{size(u.size_bytes)}</div>
        </td>
        <td className="py-3 pr-3">{u.kind_name}</td>
        <td className="py-3 pr-3"><StatusChip s={u.status} /></td>
        <td className="py-3 pr-3 tabular-nums">{u.rows}</td>
        <td className="py-3 pr-3">
          {u.errors.length > 0 ? (
            <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="text-warn underline underline-offset-2">
              {open ? "Скрыть" : `Замечаний: ${u.errors.length}`}
            </button>
          ) : (
            <span className="text-ink3">нет</span>
          )}
        </td>
        <td className="py-3 text-right">
          {canEdit &&
            (confirm ? (
              <span className="inline-flex gap-2">
                <button type="button" onClick={() => onDelete(u)} className="text-loss underline underline-offset-2">
                  Да, удалить
                </button>
                <button type="button" onClick={() => setConfirm(false)} className="text-ink3 underline underline-offset-2">
                  Нет
                </button>
              </span>
            ) : (
              <button type="button" onClick={() => setConfirm(true)} className="text-ink2 underline underline-offset-2 hover:text-ink" aria-label={`Удалить ${u.filename}`}>
                Удалить
              </button>
            ))}
        </td>
      </tr>
      {open && (
        <tr className="border-b border-line/60">
          <td colSpan={6} className="pb-3">
            <ul className="grid gap-1 rounded-lg bg-glass2 p-3 text-[13px]" data-testid="upload-errors">
              {u.errors.map((e, i) => (
                <li key={i}>
                  {e.row ? <b className="font-medium">Строка {e.row}</b> : <b className="font-medium">Файл</b>}
                  {e.column ? <span className="text-ink3">, столбец «{e.column}»</span> : null}: {e.message}
                </li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}

export function DataView() {
  const { current, loading, refresh } = useBusiness();
  const id = current?.id;
  const ups = useAsync((s) => (id ? biz.uploads(id, s) : Promise.resolve({ items: [] as UploadItem[] })), [id]);
  const [err, setErr] = useState<string | null>(null);

  const items = ups.data?.items ?? [];
  const pending = items.some((u) => u.status === "new" || u.status === "processing");
  const reload = ups.reload;
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(reload, 1500);
    return () => clearInterval(t);
  }, [pending, reload]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (!current)
    return (
      <>
        <PageHeader eyebrow="Источники" title="Мои данные" lead="Файлы, шаблоны и статус обработки." />
        <EmptyState title="Сначала создайте бизнес" action={<Button href="/app/onboarding" variant="solid" size="sm">Заполнить анкету</Button>}>
          Загруженные файлы привязываются к бизнесу: расскажите о нём в анкете или посмотрите демо в переключателе вверху.
        </EmptyState>
      </>
    );
  const canEdit = !current.read_only;

  const del = async (u: UploadItem) => {
    setErr(null);
    try {
      await biz.deleteUpload(current.id, u.id);
      reload();
      refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось удалить");
    }
  };

  return (
    <>
      <PageHeader eyebrow="Источники" title="Мои данные" lead={`Файлы бизнеса «${current.name}»: загрузка, статус обработки и замечания по строкам.`} />
      {!canEdit && <ReadOnlyNote />}

      {canEdit && (
        <div className="mb-8 grid gap-6">
          <UploadZone businessId={current.id} onUploaded={() => { reload(); refresh(); }} />
          <GlassCard as="section">
            <h2 className="mb-1 text-[18px]">Шаблоны для заполнения</h2>
            <p className="mb-4 text-[14px] text-ink2">В каждом шаблоне есть строка-пример и лист с инструкцией. Банковская выписка и чеки ОФД загружаются как есть.</p>
            <div className="flex flex-wrap gap-2">
              {TEMPLATES.map((t) => (
                <a key={t.kind} href={`/api/templates/${t.kind}.xlsx`} download className="btn btn-ghost btn-sm" data-testid={`template-${t.kind}`}>
                  Скачать «{t.name}»
                </a>
              ))}
            </div>
          </GlassCard>
        </div>
      )}

      <GlassCard as="section">
        <h2 className="mb-4 text-[20px]">Загруженные файлы</h2>
        {err && <p role="alert" className="mb-3 text-loss">{err}</p>}
        {ups.loading && !ups.data ? (
          <Skeleton className="h-32 w-full" />
        ) : ups.error ? (
          <ErrorState message={ups.error.message} onRetry={ups.reload} />
        ) : items.length === 0 ? (
          <p className="text-ink2">Файлов пока нет. Загрузите продажи, чтобы получить прогноз выручки.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] border-collapse text-left text-[14px]">
              <caption className="sr-only">Загруженные файлы и результат обработки</caption>
              <thead>
                <tr className="border-b border-line text-ink3">
                  <th scope="col" className="py-2 pr-3 font-normal">Файл</th>
                  <th scope="col" className="py-2 pr-3 font-normal">Тип</th>
                  <th scope="col" className="py-2 pr-3 font-normal">Статус</th>
                  <th scope="col" className="py-2 pr-3 font-normal">Строк</th>
                  <th scope="col" className="py-2 pr-3 font-normal">Замечания</th>
                  <th scope="col" className="py-2 font-normal"><span className="sr-only">Действия</span></th>
                </tr>
              </thead>
              <tbody>
                {items.map((u) => (
                  <Row key={u.id} u={u} canEdit={canEdit} onDelete={del} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </GlassCard>
    </>
  );
}
