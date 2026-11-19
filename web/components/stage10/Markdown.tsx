import type { ReactNode } from "react";

/** Минимальный отрисовщик markdown для справки: абзацы, ### заголовки, списки, таблицы, **жирный**, `код`. Без HTML из текста. */
function inline(s: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const t = m[0];
    out.push(t.startsWith("**") ? <strong key={i++} className="font-medium text-ink">{t.slice(2, -2)}</strong> : <code key={i++} className="rounded bg-glass3 px-1.5 py-0.5 text-[0.9em]">{t.slice(1, -1)}</code>);
    last = m.index + t.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let k = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    if (l.startsWith("### ")) {
      blocks.push(<h4 key={k++} className="mb-1 mt-4 text-[17px] text-ink">{inline(l.slice(4))}</h4>);
      i++;
    } else if (l.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        const cells = lines[i].split("|").slice(1, -1).map((c) => c.trim());
        if (!cells.every((c) => /^-+$/.test(c))) rows.push(cells);
        i++;
      }
      const [head, ...body] = rows;
      blocks.push(
        <div key={k++} className="my-3 overflow-x-auto">
          <table className="w-full min-w-[520px] text-[14px]">
            <thead><tr>{head.map((c, j) => <th key={j} className="px-2 py-2 text-left font-medium text-ink3">{inline(c)}</th>)}</tr></thead>
            <tbody>{body.map((r, j) => <tr key={j}>{r.map((c, n) => <td key={n} className="border-t border-line px-2 py-2 align-top">{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
    } else if (/^(\*|-) /.test(l) || /^\d+\. /.test(l)) {
      const ordered = /^\d+\. /.test(l);
      const items: string[] = [];
      while (i < lines.length && (ordered ? /^\d+\. /.test(lines[i]) : /^(\*|-) /.test(lines[i]))) {
        items.push(lines[i].replace(/^(\*|-|\d+\.) /, ""));
        i++;
      }
      const Tag = ordered ? "ol" : "ul";
      blocks.push(<Tag key={k++} className={`my-2 grid gap-1.5 pl-5 ${ordered ? "list-decimal" : "list-disc"}`}>{items.map((t, j) => <li key={j}>{inline(t)}</li>)}</Tag>);
    } else {
      const para: string[] = [];
      while (i < lines.length && lines[i].trim() && !/^(###|\||\* |- |\d+\. )/.test(lines[i])) { para.push(lines[i]); i++; }
      blocks.push(<p key={k++} className="my-2">{inline(para.join(" "))}</p>);
    }
  }
  return <div className="text-[16px] leading-relaxed text-ink2">{blocks}</div>;
}
