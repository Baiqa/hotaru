import type { TimelineItem } from "@/lib/story-render";
import { QuoteNote } from "./QuoteNote";

/** Хроника события. Время стоит только там, где оно есть в цитате. */
export function EventTimeline({ items }: { items: TimelineItem[] }) {
  return (
    <section aria-labelledby="timeline-heading">
      <h2 id="timeline-heading" className="text-base font-semibold">
        Как всё происходило
      </h2>
      <ol className="mt-4 flex flex-col gap-5 border-l border-line pl-5">
        {items.map((item, i) => (
          <li key={i} className="relative">
            <span aria-hidden className="absolute -left-[25px] top-1.5 size-[9px] rounded-full bg-firefly" />
            {item.when && <p className="text-sm text-muted">{item.when}</p>}
            <details>
              <summary className="block cursor-pointer list-none leading-snug hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-firefly [&::-webkit-details-marker]:hidden">
                {item.text}
              </summary>
              <div className="mt-2 rounded-lg bg-raised px-3 py-2">
                <QuoteNote quote={item.quote} />
              </div>
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}
