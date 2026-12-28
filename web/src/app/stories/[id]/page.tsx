import Link from "next/link";
import { notFound } from "next/navigation";
import { getStoryById } from "@/lib/stories";
import { formatDate, plural } from "@/lib/format-date";

export const dynamic = "force-dynamic";

export default async function StoryPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const story = await getStoryById(id);

  if (!story) {
    notFound();
  }

  return (
    <main className="shell flex-1 pb-20 pt-6">
      <Link href="/" className="text-sm text-muted hover:text-foreground hover:underline">
        На главную
      </Link>

      <article className="mt-8">
        <h1 className="max-w-[60rem] font-serif text-[clamp(1.875rem,1.2rem+2.4vw,3.75rem)] font-semibold leading-[1.1] tracking-[-0.01em] text-pretty [overflow-wrap:anywhere]">
          {story.title}
        </h1>
        <p className="mt-4 text-sm text-muted">
          {story.events.length} {plural(story.events.length, "событие", "события", "событий")} в сюжете, от первого к
          последнему
        </p>

        {/* Хронология от старого к новому. На телефоне линия вертикальная (CLAUDE.md §5: без
            горизонтального скролла), на широком экране идёт слева направо и переносится по строкам. */}
        <ol className="mt-10 grid gap-y-7 border-l border-line pl-6 sm:grid-cols-[repeat(auto-fit,minmax(17rem,1fr))] sm:gap-y-12 sm:border-l-0 sm:pl-0">
          {story.events.map((event) => (
            <li key={event.eventId} className="relative sm:border-t sm:border-line sm:pr-10 sm:pt-5">
              <span
                aria-hidden
                className="absolute -left-[29px] top-1.5 size-[9px] rounded-full bg-firefly sm:left-0 sm:top-0 sm:-translate-y-1/2"
              />
              <p className="text-sm text-muted">{formatDate(event.startedAt)}</p>
              <Link
                href={`/events/${event.eventId}`}
                className="mt-1 block font-serif text-[1.1875rem] font-semibold leading-snug hover:underline [overflow-wrap:anywhere]"
              >
                {event.title}
              </Link>
            </li>
          ))}
        </ol>
      </article>
    </main>
  );
}
