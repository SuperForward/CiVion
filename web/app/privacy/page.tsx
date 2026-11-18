import type { Metadata } from "next";
import { AuthShell } from "@/components/auth/AuthShell";

export const metadata: Metadata = { title: "Конфиденциальность" };

export default function PrivacyPage() {
  return (
    <AuthShell title="Политика конфиденциальности" lead="Страница-заглушка: итоговый текст будет подготовлен до запуска беты.">
      <div className="grid gap-4 text-[15px] leading-relaxed text-ink2">
        <p>
          CiVion обрабатывает только те данные, которые вы указываете сами: почту, параметры бизнеса и загруженные файлы. Данные используются для расчёта прогнозов и уведомлений и не передаются третьим лицам.
        </p>
        <p>
          Персональные данные хранятся на серверах в России в соответствии с 152-ФЗ. Вы можете запросить выгрузку или удаление данных по адресу hello@civion.ru.
        </p>
        <p className="text-ink3">Это временный текст для разработки, он не является юридическим документом.</p>
      </div>
    </AuthShell>
  );
}
