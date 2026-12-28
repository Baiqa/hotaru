import type { EventStory, Quote } from "./story-render";
import { supabase } from "./supabase";

export type FactNumber = { value: number; unit: string | null; label: string | null; sourceCount: number };
export type KeyFigure = { value: string; unit: string | null; label: string; quote: Quote };

const MAX_FIGURES = 4;
// Одна цифра — не сводка: она и так стоит в тексте.
const MIN_FIGURES = 2;
// «Двое», «трое» — почти всегда деталь, а не ключевая цифра.
const MIN_AMOUNT = 4;
// Подпись должна стоять рядом с числом, а не в другом конце предложения: «среди погибших…, а
// также двое, чьи личности устанавливаются» — это не «2 погибших».
const MAX_DISTANCE = 6;

// Даты, возраст, время и номера — не то, что стоит выносить крупно.
const SKIP = /(^|[^а-яё])(день|дата|дни|месяц|год|лет|возраст|время|минут|час|период|срок|стаж|номер|код|мск|этаж|статья|ноябр|октябр|ранее|прежн|предыдущ)/i;

// Числа до двадцати текст часто пишет словами («погибли шесть человек»).
const WORDS: Record<string, number> = {};
const FORMS: [number, string][] = [
  [2, "два две двух двое двоих"], [3, "три трех трое троих"], [4, "четыре четырех четверо четверых"],
  [5, "пять пяти пятеро"], [6, "шесть шести шестеро шестерых"], [7, "семь семи семеро"], [8, "восемь восьми"],
  [9, "девять девяти"], [10, "десять десяти"], [11, "одиннадцать одиннадцати"], [12, "двенадцать двенадцати"],
  [15, "пятнадцать пятнадцати"], [20, "двадцать двадцати"],
  [4, "four"], [5, "five"], [6, "six"], [7, "seven"], [8, "eight"], [9, "nine"], [10, "ten"], [11, "eleven"], [12, "twelve"],
];
for (const [n, forms] of FORMS) for (const f of forms.split(" ")) WORDS[f] = n;

const SCALES: [RegExp, number][] = [
  [/^\s*(тыс|тысяч|thousand)/i, 1e3],
  [/^\s*(млн|миллион|million|mn?\b)/i, 1e6],
  [/^\s*(млрд|миллиард|billion|bn\b)/i, 1e9],
  [/^\s*(трлн|триллион|trillion|tn\b)/i, 1e12],
];

function scaleOf(text: string | null): number {
  return SCALES.find(([re]) => re.test(text ?? ""))?.[1] ?? 1;
}

type Token = { word: string; amount: number | null };

function tokenize(text: string): Token[] {
  const tokens: Token[] = [];
  const re = /(\d{1,3}(?:[\s,\u00a0\u202f]\d{3})+(?!\d)|\d+(?:[.,]\d+)?)|[a-zа-яё]+/gi;
  for (const m of text.matchAll(re)) {
    const word = m[0].toLowerCase().replaceAll("ё", "е");
    if (!m[1]) {
      tokens.push({ word, amount: WORDS[word] ?? null });
      continue;
    }
    // «140,000» и «1 000» — разделители тысяч, «4,8» — дробь.
    const digits = /^\d{1,3}([\s,\u00a0\u202f]\d{3})+$/.test(word) ? word.replace(/\D/g, "") : word.replace(",", ".");
    tokens.push({ word, amount: round(Number(digits) * scaleOf(text.slice(m.index + m[0].length))) });
  }
  return tokens;
}

// 3.8 * 1e6 в двоичной арифметике не равно 3 800 000 — без округления сравнение не сходится.
function round(n: number): number {
  return Math.round(n * 100) / 100;
}

function hasNumber(text: string, amount: number): boolean {
  return tokenize(text).some((t) => t.amount === amount);
}

function stemsOf(label: string): string[] {
  // «число», «количество», «сумма» есть в подписи почти любого числа и ничего не доказывают.
  return tokenize(label)
    .filter((t) => t.word.length >= 5 && !/^(числ|количеств|уровен|общ|сумм|челов)/.test(t.word))
    .map((t) => t.word.slice(0, 5));
}

function labelIsNear(tokens: Token[], amount: number, stems: string[]): boolean {
  return tokens.some(
    (t, i) =>
      t.amount === amount &&
      tokens
        .slice(Math.max(0, i - MAX_DISTANCE), i + MAX_DISTANCE + 1)
        .some((near) => stems.some((s) => near.word.startsWith(s)))
  );
}

function format(value: number, unit: string | null): { value: string; unit: string | null } {
  const ru = (n: number) => new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(n);
  if (unit?.trim() === "%") return { value: `${ru(value)}%`, unit: null };
  if (value >= 1e6) return { value: `${ru(value / 1e6)} млн`, unit };
  return { value: ru(value), unit };
}

/** «6 человек, погибшие» и «48 мандатов, полученные мандаты» — единица ничего не добавляет к подписи.
 *  Множители («млн рублей») остаются: без них число неверно. */
function unitFor(unit: string | null, label: string): string | null {
  if (!unit || unit.trim() === "%" || scaleOf(unit) > 1) return unit;
  const repeated = stemsOf(label).some((s) => unit.toLowerCase().startsWith(s));
  return repeated || /^человек/i.test(unit.trim()) ? null : unit;
}

/** «16 количество раненых» → «16 раненых». */
function shortLabel(label: string): string {
  return label.replace(/^(количество|число)\s+/i, "");
}

/** Ключевые цифры события. Берутся из фактов, но показываются, только если то же число стоит
 *  в проверенном предложении материала и подпись перекликается с этим предложением: в фактах
 *  лежат и первые сообщения («2 погибших»), которые позже обновились (Краков, 2026-12-21). */
export function pickKeyFigures(story: EventStory, facts: FactNumber[]): KeyFigure[] {
  const picked: (KeyFigure & { sourceCount: number; order: number; amount: number })[] = [];
  const sentences = story.sections.flatMap((s) => s.sentences);
  // Лид своих цитат не имеет, но проверен по всем цитатам материала.
  const passages = [...(story.lead ? [{ text: story.lead, quotes: sentences.flatMap((s) => s.quotes) }] : []), ...sentences];

  passages.forEach(({ text, quotes }, order) => {
    const tokens = tokenize(text);
    for (const fact of facts) {
      const label = fact.label?.trim();
      if (!label || /[a-z]/i.test(label) || /[a-z]/i.test(fact.unit ?? "")) continue;
      if (SKIP.test(label) || SKIP.test(fact.unit ?? "")) continue;
      const amount = round(fact.value * scaleOf(fact.unit));
      if (amount < MIN_AMOUNT || !labelIsNear(tokens, amount, stemsOf(label))) continue;
      const quote = quotes.find((q) => hasNumber(q.text, amount));
      if (!quote) continue;

      const same = picked.find((p) => p.amount === amount);
      if (same) {
        same.sourceCount = Math.max(same.sourceCount, fact.sourceCount);
        continue;
      }
      picked.push({ ...format(fact.value, unitFor(fact.unit, label)), label: shortLabel(label), quote, sourceCount: fact.sourceCount, order, amount });
    }
  });

  const top = picked
    .toSorted((a, b) => b.sourceCount - a.sourceCount || a.order - b.order)
    .slice(0, MAX_FIGURES)
    .toSorted((a, b) => a.order - b.order);
  return top.length < MIN_FIGURES ? [] : top.map(({ value, unit, label, quote }) => ({ value, unit, label, quote }));
}

type GroupRow = { source_count: number };
type MemberRow = { claim_groups: GroupRow | GroupRow[] | null };
type ClaimRow = {
  claim_numbers: { value: number; unit: string | null; label: string | null }[] | null;
  claim_group_members: MemberRow | MemberRow[] | null;
};

function one<T>(v: T | T[] | null | undefined): T | null {
  if (!v) return null;
  return Array.isArray(v) ? (v[0] ?? null) : v;
}

export async function getEventFactNumbers(articleIds: string[]): Promise<FactNumber[]> {
  if (articleIds.length === 0) return [];
  const { data, error } = await supabase
    .from("claims")
    .select("claim_numbers!inner(value, unit, label), claim_group_members(claim_groups(source_count))")
    .in("article_id", articleIds);

  if (error) {
    throw new Error(`Не удалось загрузить числа события: ${error.message}`);
  }
  return ((data ?? []) as unknown as ClaimRow[]).flatMap((c) => {
    const group = one(one(c.claim_group_members)?.claim_groups);
    return (c.claim_numbers ?? []).map((n) => ({ ...n, value: Number(n.value), sourceCount: group?.source_count ?? 1 }));
  });
}
