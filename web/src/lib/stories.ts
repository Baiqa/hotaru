import { supabase } from "./supabase";

export type StoryEventItem = {
  eventId: string;
  title: string;
  startedAt: string;
  position: number;
};

export type Story = {
  id: string;
  title: string;
  events: StoryEventItem[];
};

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// PostgREST типизирует to-one embed как объект-или-массив — см. events.ts.
function one<T>(v: T | T[] | null | undefined): T | null {
  if (!v) return null;
  return Array.isArray(v) ? (v[0] ?? null) : v;
}

type EventRow = {
  id: string;
  title: string;
  started_at: string;
  status: string;
  renders: { format: string; title: string | null }[] | null;
};
type StoryEventRow = { position: number; events: EventRow | EventRow[] | null };
type StoryRow = { id: string; title: string; story_events: StoryEventRow[] | null };

export async function getStoryById(id: string): Promise<Story | null> {
  if (!UUID_RE.test(id)) {
    return null;
  }

  const { data, error } = await supabase
    .from("stories")
    .select("id, title, story_events(position, events(id, title, started_at, status, renders(format, title)))")
    .eq("id", id)
    .eq("status", "active")
    .order("position", { referencedTable: "story_events", ascending: true })
    .maybeSingle();

  if (error) {
    throw new Error(`Не удалось загрузить сюжет: ${error.message}`);
  }
  if (!data) {
    return null;
  }

  const row = data as unknown as StoryRow;
  const events = (row.story_events ?? [])
    .map((se) => {
      const ev = one(se.events);
      // Слитое событие пусто: его статьи у канонического, которое стоит в сюжете само.
      if (!ev || ev.status !== "active") return null;
      // Свой русский заголовок, если материал уже написан; иначе — заголовок первой статьи.
      const title = ev.renders?.find((r) => r.format === "full_story")?.title ?? ev.title;
      return { eventId: ev.id, title, startedAt: ev.started_at, position: se.position };
    })
    .filter((e): e is StoryEventItem => e !== null);

  return { id: row.id, title: row.title, events };
}

// Этап 4: ссылка "Сюжет: ... ->" на странице события — только если событие уже
// дошло до hotaru-assign-stories. В отличие от рендера/сравнения, здесь нет
// смысла в "недостаточно данных": ссылка либо есть, либо её нет вовсе.
export async function getStoryForEvent(eventId: string): Promise<{ id: string; title: string } | null> {
  if (!UUID_RE.test(eventId)) {
    return null;
  }

  const { data, error } = await supabase
    .from("story_events")
    .select("stories(id, title)")
    .eq("event_id", eventId)
    .maybeSingle();

  if (error) {
    throw new Error(`Не удалось найти сюжет события: ${error.message}`);
  }
  if (!data) {
    return null;
  }

  type Row = { stories: { id: string; title: string } | { id: string; title: string }[] | null };
  return one((data as unknown as Row).stories);
}

const NEIGHBOURS = 2;

export type StoryStrip = { id: string; total: number; events: StoryEventItem[]; currentId: string };

/** Соседи события в сюжете: до двух до и после. null — события нет в сюжете или оно там одно. */
export async function getStoryStrip(eventId: string): Promise<StoryStrip | null> {
  const ref = await getStoryForEvent(eventId);
  const story = ref ? await getStoryById(ref.id) : null;
  const at = story?.events.findIndex((e) => e.eventId === eventId) ?? -1;
  if (!story || at < 0 || story.events.length < 2) return null;
  return {
    id: story.id,
    total: story.events.length,
    events: story.events.slice(Math.max(0, at - NEIGHBOURS), at + NEIGHBOURS + 1),
    currentId: eventId,
  };
}
