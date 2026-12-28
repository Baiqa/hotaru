import Link from "next/link";
import type { EventMember } from "@/lib/events";
import { formatDate } from "@/lib/format-date";

/** Все материалы события: издание и его собственный заголовок. */
export function SourceList({ members, compareHref }: { members: EventMember[]; compareHref?: string }) {
  return (
    <section aria-labelledby="sources-heading">
      <h2 id="sources-heading" className="text-base font-semibold">
        Кто сообщил
      </h2>
      <ul className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-x-10 gap-y-4">
        {members.map((m) => (
          <li key={m.articleId}>
            <p className="text-sm text-muted">
              {m.sourceName}
              {m.publishedAt && `, ${formatDate(m.publishedAt)}`}
            </p>
            <Link href={`/articles/${m.articleId}`} className="block leading-snug hover:underline [overflow-wrap:anywhere]">
              {m.title}
            </Link>
          </li>
        ))}
      </ul>
      {compareHref && (
        <Link
          href={compareHref}
          className="mt-4 inline-block text-sm text-muted underline underline-offset-2 hover:text-foreground"
        >
          Сравнить подачи
        </Link>
      )}
    </section>
  );
}
