"use client";
import Link from "next/link";
import { ReactNode } from "react";

const ID = /\b((?:SUP|WH|PRD|CUS|PO|SH|DIS)-[A-Z0-9]{3,6})\b/;

/** Minimal, safe markdown: paragraphs, "- " bullets, **bold**, `code`, [T1] tool refs and entity ids as links.
 *  Never injects HTML; everything is rendered as React text nodes. */
function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\[T\d+\]|\b(?:SUP|WH|PRD|CUS|PO|SH|DIS)-[A-Z0-9]{3,6}\b)/g;
  let last = 0, m: RegExpExecArray | null, i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    const k = `${key}-${i++}`;
    if (t.startsWith("**")) out.push(<strong key={k}>{inline(t.slice(2, -2), k)}</strong>);
    else if (t.startsWith("`")) out.push(<code key={k} className="mono rounded bg-white/5 px-1">{t.slice(1, -1)}</code>);
    else if (t.startsWith("[T")) out.push(<sup key={k} className="mono text-[10px] text-violet">{t}</sup>);
    else if (ID.test(t)) out.push(<Link key={k} href={`/ontology/?id=${t}`} className="mono text-accent hover:underline">{t}</Link>);
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function Markdown({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/);
  return (
    <div className="prose-answer text-[13px] leading-relaxed">
      {blocks.map((b, bi) => {
        const lines = b.split("\n");
        if (lines.every((l) => /^\s*[-*] /.test(l) || !l.trim())) {
          return <ul key={bi}>{lines.filter((l) => l.trim()).map((l, li) => <li key={li}>{inline(l.replace(/^\s*[-*] /, ""), `${bi}-${li}`)}</li>)}</ul>;
        }
        return <p key={bi}>{lines.map((l, li) => <span key={li}>{li > 0 && <br />}{/^\s*[-*] /.test(l) ? <>• {inline(l.replace(/^\s*[-*] /, ""), `${bi}-${li}`)}</> : inline(l, `${bi}-${li}`)}</span>)}</p>;
      })}
    </div>
  );
}
