import Link from "next/link";
import { notFound } from "next/navigation";
import { EventTimeline } from "@/components/EventTimeline";
import { KeyFigures } from "@/components/KeyFigures";
import { MetricLineChart } from "@/components/MetricLineChart";
import { StoryStrip } from "@/components/StoryStrip";
import { StoryText } from "@/components/StoryText";
import { getEventById } from "@/lib/events";
import { formatDate, plural } from "@/lib/format-date";
import { getEventFactNumbers, pickKeyFigures, type FactNumber } from "@/lib/key-figures";
import { getMetricChartData, matchMetric, type AllowlistRule, type MetricChartData } from "@/lib/metrics";
import { getStoryStrip } from "@/lib/stories";
import { getEventStory } from "@/lib/story-render";

export const dynamic = "force-dynamic";

async function loadMetricCharts(numbers: FactNumber[]): Promise<MetricChartData[]> {
  const rules = new Map<string, AllowlistRule>();
  for (const n of numbers) {
    const rule = matchMetric(n.label, n.unit);
    if (rule) rules.set(rule.indicatorCode, rule);
  }
  const charts = await Promise.all([...rules.values()].map(getMetricChartData));
  return charts.filter((c): c is MetricChartData => c !== null);
}

export default async function EventPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const event = await getEventById(id);

  if (!event) {
    notFound();
  }

  const [story, strip, numbers] = await Promise.all([
    getEventStory(event.id),
    getStoryStrip(event.id),
    getEventFactNumbers(event.members.map((m) => m.articleId)),
  ]);
  const figures = story ? pickKeyFigures(story, numbers) : [];
  const charts = await loadMetricCharts(numbers);

  const outlets = new Set(event.members.map((m) => m.sourceName)).size;
  // members отсортированы от новых к старым.
  const lastPublished = event.members[0]?.publishedAt ?? event.updatedAt;

  return (
    <main className="mx-auto w-full max-w-5xl flex-1 px-4 pb-20 pt-6 sm:px-6">
      <Link href="/" className="text-sm text-muted hover:text-foreground hover:underline">
        На главную
      </Link>

      <article className="mt-8 grid gap-x-16 gap-y-12 lg:grid-cols-[minmax(0,42rem)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-8">
          <header>
            <h1 className="font-serif text-[clamp(1.875rem,1.4rem+2.2vw,2.75rem)] font-semibold leading-[1.15] tracking-[-0.01em] text-balance [overflow-wrap:anywhere]">
              {story?.title ?? event.title}
            </h1>
            {story?.lead && (
              <p className="mt-5 font-serif text-[1.3125rem] leading-normal text-pretty">{story.lead}</p>
            )}
            <p className="mt-5 text-sm text-muted">
              По материалам {outlets} {plural(outlets, "издания", "изданий", "изданий")}, последний вышел{" "}
              {formatDate(lastPublished)}
            </p>
          </header>

          {figures.length > 0 && <KeyFigures figures={figures} />}

          {story ? (
            <>
              <p className="flex items-center gap-2 text-sm text-muted">
                <span aria-hidden className="size-[7px] shrink-0 rounded-full bg-firefly" />
                Огонёк в конце предложения открывает цитату и издание
              </p>
              <StoryText sections={story.sections} />
            </>
          ) : (
            <p className="text-muted">
              Текст об этом событии ещё не написан. Он появится после следующей обработки новостей.
            </p>
          )}

          {charts.map((chart) => (
            <MetricLineChart key={chart.sourceUrl} {...chart} />
          ))}

          {story && story.background.length > 0 && (
            <aside aria-labelledby="background-heading" className="rounded-lg bg-raised px-5 py-5">
              <h2 id="background-heading" className="text-base font-semibold">
                Справка
              </h2>
              <p className="mt-2 leading-relaxed text-pretty">{story.background.join(" ")}</p>
              <p className="mt-3 text-sm text-muted">Из общих знаний нейросети, а не из статей об этом событии.</p>
            </aside>
          )}
        </div>

        <div className="flex min-w-0 flex-col gap-12 lg:pt-2">
          {story && story.timeline.length > 0 && <EventTimeline items={story.timeline} />}
          {strip && <StoryStrip strip={strip} />}
          <Link href={`/events/${event.id}/compare`} className="text-sm text-muted underline underline-offset-2 hover:text-foreground">
            Сравнить подачи
          </Link>
        </div>
      </article>
    </main>
  );
}
