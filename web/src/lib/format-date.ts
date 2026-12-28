// Даты рисует сервер, а на хостинге его часы идут по UTC, поэтому пояс задан явно.
const TIME_ZONE = "Asia/Almaty";

export function formatDate(iso: string): string {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: TIME_ZONE,
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}

export function formatDay(iso: string): string {
  return new Intl.DateTimeFormat("ru-RU", { timeZone: TIME_ZONE, day: "numeric", month: "long" }).format(new Date(iso));
}

/** Форма слова по числу: plural(3, "издание", "издания", "изданий") → «издания». */
export function plural(count: number, one: string, few: string, many: string): string {
  const rule = new Intl.PluralRules("ru-RU").select(count);
  return rule === "one" ? one : rule === "few" ? few : many;
}
