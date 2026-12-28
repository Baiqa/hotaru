import Link from "next/link";
import { Lights } from "@/components/Lights";
import { EVENT_GRID, EVENT_GRID_LEAD } from "@/lib/event-grid";
import { listEvents, type EventSummary } from "@/lib/events";
import { formatDate, plural } from "@/lib/format-date";

// Без этого Next.js выполняет запрос один раз при `next build` и замораживает
// список — новые события из кроновых прогонов воркера не будут появляться.
export const dynamic = "force-dynamic";

/** Главное — событие, о котором больше всего материалов; остальные остаются по свежести. */
function withLeadFirst(events: EventSummary[]): EventSummary[] {
  if (events.length === 0) return events;
  const lead = events.reduce((best, e) => (e.articleCount > best.articleCount ? e : best));
  return [lead, ...events.filter((e) => e !== lead)];
}

function EventItem({ event, lead }: { event: EventSummary; lead: boolean }) {
  return (
    <li className={`relative border-t border-line pt-5 ${lead ? EVENT_GRID_LEAD : ""}`}>
      <Lights count={event.sourceNames.length} />
      <Link href={`/events/${event.id}`} className="group block">
        <h2
          className={`font-serif font-semibold text-pretty [overflow-wrap:anywhere] group-hover:underline group-hover:decoration-firefly group-hover:decoration-2 group-hover:underline-offset-4 ${
            lead
              ? "text-[clamp(1.75rem,1.2rem+1.9vw,3.25rem)] leading-[1.12] tracking-[-0.01em]"
              : "text-[1.3125rem] leading-snug"
          }`}
        >
          {event.title}
        </h2>
        {event.summary && (
          <p
            className={
              lead
                ? "mt-5 line-clamp-6 max-w-[42rem] font-serif text-[1.25rem] leading-relaxed"
                : "mt-2 line-clamp-3 leading-relaxed text-muted"
            }
          >
            {event.summary}
          </p>
        )}
        <p className="mt-3 text-sm">{event.sourceNames.join(", ")}</p>
        <p className="mt-0.5 text-sm text-muted">
          {event.articleCount} {plural(event.articleCount, "материал", "материала", "материалов")},{" "}
          {formatDate(event.lastArticleAt)}
        </p>
      </Link>
    </li>
  );
}

export default async function Home() {
  const events = withLeadFirst(await listEvents());

  return (
    <main className="shell flex-1 pb-20 pt-10">
      <h1 className="sr-only">События</h1>
      <ul className={EVENT_GRID}>
        {events.map((event, i) => (
          <EventItem key={event.id} event={event} lead={i === 0} />
        ))}
      </ul>
    </main>
  );
}
