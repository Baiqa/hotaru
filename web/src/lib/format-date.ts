// Даты рисует сервер, а на хостинге его часы идут по UTC, поэтому пояс задан явно.
const TIME_ZONE = "Asia/Almaty";

/**
 * У части статей известен только день: в базе он записан как 00:00:00 или 23:59:59 UTC
 * (миграция fix_article_published_at). Это не время выхода, и перевод конца суток в местный
 * пояс сдвинул бы дату на день вперёд.
 */
function isDayOnly(date: Date): boolean {
  const time = date.toISOString().slice(11);
  return time === "00:00:00.000Z" || time === "23:59:59.000Z";
}

export function formatDate(iso: string): string {
  const date = new Date(iso);
  if (isDayOnly(date)) return formatDay(iso);
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: TIME_ZONE,
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatDay(iso: string): string {
  const date = new Date(iso);
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: isDayOnly(date) ? "UTC" : TIME_ZONE,
    day: "numeric",
    month: "long",
  }).format(date);
}

/** Форма слова по числу: plural(3, "издание", "издания", "изданий") → «издания». */
export function plural(count: number, one: string, few: string, many: string): string {
  const rule = new Intl.PluralRules("ru-RU").select(count);
  return rule === "one" ? one : rule === "few" ? few : many;
}
