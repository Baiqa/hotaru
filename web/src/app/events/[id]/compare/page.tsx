import Link from "next/link";
import { notFound } from "next/navigation";
import { SourceList } from "@/components/SourceList";
import { getEventById } from "@/lib/events";
import { getEventComparison, type ComparisonFact } from "@/lib/comparison";
import { getEventStory } from "@/lib/story-render";

export const dynamic = "force-dynamic";

/** Строка матрицы: факт раскрывается в формулировки изданий, огонёк — издание его упомянуло. */
function FactRow({ fact, sources }: { fact: ComparisonFact; sources: string[] }) {
  return (
    <tr className="block border-t border-line py-4 align-top md:table-row md:py-0">
      <th scope="row" className="block text-left font-normal md:table-cell md:py-3 md:pr-8">
        <details>
          <summary className="cursor-pointer list-none leading-snug hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-firefly [&::-webkit-details-marker]:hidden">
            {fact.representativeText}
            {fact.bucket === "disputed" && (
              <span className="ml-2 inline-block rounded-full bg-glow px-2 py-0.5 text-sm font-medium">Расходится</span>
            )}
          </summary>
          <ul className="mt-3 flex max-w-[44rem] flex-col gap-2 rounded-lg bg-raised px-4 py-3 text-sm leading-normal">
            {fact.members.map((m, i) => (
              <li key={i}>
                {m.text}{" "}
                <a
                  href={m.sourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="whitespace-nowrap text-muted underline underline-offset-2 hover:text-foreground"
                >
                  {m.sourceName}
                </a>
              </li>
            ))}
          </ul>
        </details>
      </th>
      {sources.map((source) => {
        const mentioned = fact.sourceNames.includes(source);
        return (
          // На телефоне столбцов нет: под фактом перечислены только упомянувшие его издания.
          <td
            key={source}
            className={`${mentioned ? "mr-4 mt-2 inline-flex items-center gap-1.5" : "hidden"} text-sm text-muted md:table-cell md:px-3 md:py-3 md:text-center`}
          >
            {mentioned ? (
              <>
                <span aria-hidden className="inline-block size-[9px] rounded-full bg-firefly" />
                <span className="md:sr-only">{source}</span>
              </>
            ) : (
              <span className="sr-only">не упоминает</span>
            )}
          </td>
        );
      })}
    </tr>
  );
}

export default async function ComparePage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const event = await getEventById(id);

  if (!event) {
    notFound();
  }

  const [comparison, story] = await Promise.all([getEventComparison(id), getEventStory(event.id)]);

  return (
    <main className="shell flex-1 pb-20 pt-6">
      <Link href={`/events/${id}`} className="text-sm text-muted hover:text-foreground hover:underline">
        К событию
      </Link>

      <article className="mt-8 flex flex-col gap-10">
        <h1 className="max-w-[80rem] font-serif text-[clamp(1.75rem,1.2rem+1.9vw,3.25rem)] font-semibold leading-[1.12] tracking-[-0.01em] text-pretty [overflow-wrap:anywhere]">
          {story?.title ?? event.title}
        </h1>

        <SourceList members={event.members} />

        {comparison ? (
          <section aria-labelledby="facts-heading">
            <h2 id="facts-heading" className="text-base font-semibold">
              Какой факт кто упомянул
            </h2>
            <p className="mt-1 text-sm text-muted">Нажмите на факт, чтобы увидеть формулировки изданий</p>
            <div className="mt-4 overflow-x-auto">
              <table className="block w-full border-collapse md:table">
                <thead className="hidden md:table-header-group">
                  <tr className="align-bottom text-sm text-muted">
                    <th scope="col" className="w-1/2 py-2 pr-8 text-left font-medium">
                      Факт
                    </th>
                    {comparison.sources.map((source) => (
                      <th key={source} scope="col" className="px-3 py-2 text-center font-medium">
                        {source}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="block md:table-row-group">
                  {comparison.facts.map((fact) => (
                    <FactRow key={fact.groupId} fact={fact} sources={comparison.sources} />
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : (
          <p className="text-muted">
            Сравнивать пока нечего: факты этого события ещё не сгруппированы по изданиям. Таблица появится после
            следующей обработки новостей.
          </p>
        )}
      </article>
    </main>
  );
}
