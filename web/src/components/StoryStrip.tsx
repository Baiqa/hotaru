import Link from "next/link";
import { formatDay, plural } from "@/lib/format-date";
import type { StoryStrip as Strip } from "@/lib/stories";

/** Место события в сюжете: соседи до и после. */
export function StoryStrip({ strip }: { strip: Strip }) {
  return (
    <section aria-labelledby="story-heading">
      <h2 id="story-heading" className="text-base font-semibold">
        Что было до и после
      </h2>
      <ol className="mt-4 flex flex-col gap-4">
        {strip.events.map((event) => {
          const current = event.eventId === strip.currentId;
          return (
            <li key={event.eventId} aria-current={current ? "true" : undefined}>
              <p className="text-sm text-muted">{formatDay(event.startedAt)}</p>
              {current ? (
                <p className="font-semibold leading-snug">
                  <span className="bg-glow box-decoration-clone">Вы читаете это событие</span>
                </p>
              ) : (
                <Link href={`/events/${event.eventId}`} className="block leading-snug hover:underline">
                  {event.title}
                </Link>
              )}
            </li>
          );
        })}
      </ol>
      <Link href={`/stories/${strip.id}`} className="mt-4 inline-block text-sm text-muted underline underline-offset-2 hover:text-foreground">
        Весь сюжет: {strip.total} {plural(strip.total, "событие", "события", "событий")}
      </Link>
    </section>
  );
}
