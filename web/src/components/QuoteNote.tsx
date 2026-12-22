import type { Quote } from "@/lib/story-render";

/** Цитата и издание. Внутри <p>, поэтому только строчные элементы. */
export function QuoteNote({ quote }: { quote: Quote }) {
  const lang = /[а-яё]/i.test(quote.text) ? undefined : "en";
  return (
    <span className="block font-sans text-sm leading-normal text-foreground">
      <q lang={lang}>{quote.text}</q>{" "}
      <a
        href={quote.sourceUrl}
        target="_blank"
        rel="noopener noreferrer"
        className="whitespace-nowrap text-muted underline underline-offset-2 hover:text-foreground"
      >
        {quote.sourceName}
      </a>
    </span>
  );
}
