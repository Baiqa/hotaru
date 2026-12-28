import { resolveActiveEventId } from "./events";
import { clampQuote } from "./quote";
import { getEventRender } from "./renders";
import { supabase } from "./supabase";

export type Quote = { text: string; sourceName: string; sourceUrl: string };
export type Sentence = { text: string; quotes: Quote[] };
export type Section = { heading: string | null; sentences: Sentence[] };
export type TimelineItem = { text: string; when: string | null; quote: Quote };

/** Текст события для страницы. title и lead есть только у полного материала (full_story);
 *  у события, до которого он ещё не дошёл, показывается краткая сводка одним разделом. */
export type EventStory = {
  title: string | null;
  lead: string | null;
  sections: Section[];
  timeline: TimelineItem[];
  background: string[];
};

type ArticleRow = { canonical_url: string; sources: { name: string } | { name: string }[] | null };
type QuoteRow = { quote: string; articles: ArticleRow | ArticleRow[] | null };
type RenderQuoteRow = QuoteRow & { sentence_index: number };
type TimelineRow = QuoteRow & { text: string; when_text: string | null };
type StoredBody = { sections: { heading: string; sentences: string[] }[]; background: string[] };

// PostgREST типизирует to-one embed как объект-или-массив — см. events.ts.
function one<T>(v: T | T[] | null | undefined): T | null {
  if (!v) return null;
  return Array.isArray(v) ? (v[0] ?? null) : v;
}

function toQuote(row: QuoteRow): Quote | null {
  const article = one(row.articles);
  const source = article ? one(article.sources) : null;
  if (!article || !source) return null;
  return { text: clampQuote(row.quote), sourceName: source.name, sourceUrl: article.canonical_url };
}

async function getFullStory(eventId: string): Promise<EventStory | null> {
  const { data, error } = await supabase
    .from("renders")
    .select(
      "title, lead, body," +
        " render_quotes(sentence_index, quote_index, quote, articles(canonical_url, sources(name)))," +
        " render_timeline(position, text, when_text, quote, articles(canonical_url, sources(name)))"
    )
    .eq("event_id", eventId)
    .eq("format", "full_story")
    .eq("lang", "ru")
    .order("quote_index", { referencedTable: "render_quotes" })
    .order("position", { referencedTable: "render_timeline" })
    .maybeSingle();

  if (error) {
    throw new Error(`Не удалось загрузить материал события: ${error.message}`);
  }
  if (!data) return null;

  const row = data as unknown as {
    title: string;
    lead: string;
    body: string;
    render_quotes: RenderQuoteRow[] | null;
    render_timeline: TimelineRow[] | null;
  };
  const stored = JSON.parse(row.body) as StoredBody;

  const quotes = new Map<number, Quote[]>();
  for (const q of row.render_quotes ?? []) {
    const quote = toQuote(q);
    if (quote) quotes.set(q.sentence_index, [...(quotes.get(q.sentence_index) ?? []), quote]);
  }

  // sentence_index — сквозной по всем разделам (см. миграцию full_story_renders).
  let index = 0;
  return {
    title: row.title,
    lead: row.lead,
    sections: stored.sections.map((s) => ({
      heading: s.heading,
      sentences: s.sentences.map((text) => ({ text, quotes: quotes.get(index++) ?? [] })),
    })),
    timeline: (row.render_timeline ?? []).flatMap((t) => {
      const quote = toQuote(t);
      return quote ? [{ text: t.text, when: t.when_text, quote }] : [];
    }),
    background: stored.background,
  };
}

export async function getEventStory(id: string): Promise<EventStory | null> {
  const activeId = await resolveActiveEventId(id);
  if (!activeId) return null;

  const full = await getFullStory(activeId);
  if (full) return full;

  const summary = await getEventRender(activeId, "summary_30s");
  if (!summary || summary.sentences.length === 0) return null;
  return {
    title: null,
    lead: null,
    sections: [
      {
        heading: null,
        sentences: summary.sentences.map((s) => ({
          text: s.text,
          quotes: s.claims.map((c) => ({ text: c.evidence, sourceName: c.sourceName, sourceUrl: c.sourceUrl })),
        })),
      },
    ],
    timeline: [],
    background: [],
  };
}
