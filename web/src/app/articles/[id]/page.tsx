import Link from "next/link";
import { notFound } from "next/navigation";
import { getArticleById } from "@/lib/articles";
import { getEventIdForArticle } from "@/lib/events";
import { formatDate } from "@/lib/format-date";

export const dynamic = "force-dynamic";

export default async function ArticlePage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const article = await getArticleById(id);

  if (!article) {
    notFound();
  }

  const eventId = await getEventIdForArticle(id);

  return (
    <main className="shell flex-1 pb-20 pt-6">
      <div className="flex items-center gap-5 text-sm text-muted">
        <Link href="/" className="hover:text-foreground hover:underline">
          На главную
        </Link>
        {eventId && (
          <Link href={`/events/${eventId}`} className="hover:text-foreground hover:underline">
            К событию
          </Link>
        )}
      </div>

      <article className="mt-8 grid gap-x-16 gap-y-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <h1 className="font-serif text-[clamp(1.875rem,1.2rem+2.4vw,3.75rem)] font-semibold leading-[1.1] tracking-[-0.01em] text-pretty [overflow-wrap:anywhere]">
          {article.title}
        </h1>
        <div className="flex max-w-[42rem] flex-col items-start gap-5 xl:pt-2">
          <p className="text-sm text-muted">
            {article.sourceName}
            {article.publishedAt && `, ${formatDate(article.publishedAt)}`}
          </p>
          {article.lead && <p className="font-serif text-[1.25rem] leading-relaxed text-pretty">{article.lead}</p>}
          <a
            href={article.sourceUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="rounded-full border border-line px-5 py-2.5 text-sm font-medium hover:bg-raised"
          >
            Читать оригинал: {article.sourceName}
          </a>
        </div>
      </article>
    </main>
  );
}
