import type { KeyFigure } from "@/lib/key-figures";
import { QuoteNote } from "./QuoteNote";

/** Крупные цифры события. Нажатие раскрывает цитату, из которой взято число. */
export function KeyFigures({ figures }: { figures: KeyFigure[] }) {
  return (
    <section aria-label="Ключевые цифры" className="grid grid-cols-2 items-start gap-x-6 gap-y-5 border-y border-line py-6 sm:grid-cols-4">
      {figures.map((f, i) => (
        // Раскрытая цитата занимает всю ширину: в колонке на четверть экрана её не прочесть.
        <details key={i} className="group open:order-last open:col-span-full">
          <summary className="block cursor-pointer list-none focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-firefly [&::-webkit-details-marker]:hidden">
            <span className="block font-serif text-[clamp(2rem,1.5rem+1.4vw,3rem)] font-semibold leading-none tabular-nums underline decoration-transparent decoration-2 underline-offset-4 group-hover:decoration-firefly">
              {f.value}
            </span>
            <span className="mt-2 block text-sm leading-snug text-muted">
              {f.unit ? `${f.unit}, ${f.label}` : f.label}
            </span>
          </summary>
          <div className="mt-3 max-w-[44rem] rounded-lg bg-raised px-4 py-3">
            <QuoteNote quote={f.quote} />
          </div>
        </details>
      ))}
    </section>
  );
}
