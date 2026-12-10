#!/usr/bin/env python3
"""Трекер задач проекта: проверка docs/project/tasks.toml и сборка docs/project/STATUS.md.

Источник правды — tasks.toml (правится руками или Claude). STATUS.md генерируется этим
скриптом и руками не правится. История изменений собирается из трёх мест:

1. поля задач `created` / `closed` — открытие и закрытие;
2. история git файла tasks.toml — смена статуса, названия, направления, ожидания, удаление;
3. поле `log` у задачи — ручные заметки (бэкфилл прошлого и важные пояснения);
плюс все коммиты репозитория.

Только стандартная библиотека (Python >= 3.11), чтобы работать без uv и в CI.

    python3 scripts/project_status.py          # пересобрать STATUS.md
    python3 scripts/project_status.py --check  # проверить: 0 — всё хорошо, 1 — ошибка в tasks.toml, 2 — STATUS.md устарел
"""

from __future__ import annotations

import argparse
import re
import datetime as dt
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS_REL = "docs/project/tasks.toml"
TASKS = ROOT / TASKS_REL
STATUS = ROOT / "docs/project/STATUS.md"

# Коммиты, которые делает workflow автообновления: в хронологию не попадают.
BOT_PREFIX = "Трекер: автообновление"

STATUSES = {
    "todo": ("📋", "Бэклог"),
    "in_progress": ("🔨", "В работе"),
    "waiting": ("⏳", "Ждёт ответа"),
    "done": ("✅", "Сделано"),
    "cancelled": ("🚫", "Отменено"),
}
CLOSED = {"done", "cancelled"}
STAGE_STATUS = {"done": "✅ готово", "in_progress": "🔨 в работе", "planned": "📋 впереди"}
TASK_FIELDS = {
    "id", "title", "stage", "status", "created", "closed", "waiting_for", "waiting_since",
    "blocked_by", "plan", "commits", "notes", "log",
}
TRACKED_FIELDS = {"title": "название", "stage": "направление", "waiting_for": "чего ждём", "blocked_by": "зависимости"}
RECENT_DAYS = 30


class TrackerError(Exception):
    pass


# ---------------------------------------------------------------- загрузка и проверка


def parse(text: str) -> dict:
    return tomllib.loads(text)


def validate(data: dict) -> list[str]:
    errors: list[str] = []
    meta = data.get("meta", {})
    if not isinstance(meta.get("focus"), str) or not meta["focus"].strip():
        errors.append("[meta] focus: нужна строка «где мы сейчас»")
    stages = data.get("stage", [])
    stage_ids = [s.get("id") for s in stages]
    for s in stages:
        if not s.get("id") or not s.get("title"):
            errors.append(f"[[stage]] {s}: нужны id и title")
    dup = [k for k, n in Counter(stage_ids).items() if n > 1]
    if dup:
        errors.append(f"повторяются id направлений: {dup}")

    tasks = data.get("task", [])
    ids = [t.get("id") for t in tasks]
    dup = [k for k, n in Counter(ids).items() if n > 1]
    if dup:
        errors.append(f"повторяются id задач: {dup}")
    known = set(ids)
    for t in tasks:
        tid = t.get("id", "?")
        extra = set(t) - TASK_FIELDS
        if extra:
            errors.append(f"{tid}: неизвестные поля {sorted(extra)}")
        for key in ("id", "title", "stage", "status", "created"):
            if key not in t:
                errors.append(f"{tid}: нет поля {key}")
        st = t.get("status")
        if st not in STATUSES:
            errors.append(f"{tid}: статус {st!r}, допустимы {list(STATUSES)}")
        if t.get("stage") not in stage_ids:
            errors.append(f"{tid}: направление {t.get('stage')!r} не описано в [[stage]]")
        for key in ("created", "closed", "waiting_since"):
            if key in t and not isinstance(t[key], dt.date):
                errors.append(f"{tid}: {key} должен быть датой без кавычек (2026-12-10)")
        if st in CLOSED and "closed" not in t:
            errors.append(f"{tid}: статус {st}, но нет даты closed")
        if st not in CLOSED and "closed" in t:
            errors.append(f"{tid}: есть closed, но статус {st}")
        if st == "waiting" and not (t.get("waiting_for") and t.get("waiting_since")):
            errors.append(f"{tid}: у ожидающей задачи нужны waiting_for и waiting_since")
        if st != "waiting" and ("waiting_for" in t or "waiting_since" in t):
            errors.append(f"{tid}: waiting_for/waiting_since только у статуса waiting")
        for dep in t.get("blocked_by", []):
            if dep not in known:
                errors.append(f"{tid}: blocked_by ссылается на несуществующую {dep}")
        for entry in t.get("log", []):
            if not isinstance(entry.get("date"), dt.date) or not entry.get("text"):
                errors.append(f"{tid}: запись log должна быть {{ date = 2026-12-10, text = \"…\" }}")
        plan = t.get("plan")
        if plan and not (ROOT / plan).exists():
            errors.append(f"{tid}: файл плана {plan} не найден")
    return errors


def load() -> dict:
    if not TASKS.exists():
        raise TrackerError(f"нет файла {TASKS_REL}")
    try:
        data = parse(TASKS.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise TrackerError(f"{TASKS_REL}: ошибка TOML: {exc}") from exc
    errors = validate(data)
    if errors:
        raise TrackerError(f"{TASKS_REL}:\n  - " + "\n  - ".join(errors))
    return data


# ---------------------------------------------------------------- git


def git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return ""


def commits() -> list[tuple[dt.date, str, str]]:
    out = []
    for line in git("log", "--format=%h%x09%ad%x09%s", "--date=short").splitlines():
        h, d, s = line.split("\t", 2)
        if not s.startswith(BOT_PREFIX):
            out.append((dt.date.fromisoformat(d), h, s))
    return out


def tasks_by_id(data: dict) -> dict[str, dict]:
    return {t["id"]: t for t in data.get("task", []) if "id" in t}


def diff_events(old: dict, new: dict, day: dt.date, ref: str) -> list[tuple[dt.date, str]]:
    """Изменения между двумя версиями tasks.toml, которых нет в полях created/closed."""
    events = []
    if old.get("meta", {}).get("focus") != new.get("meta", {}).get("focus") and old:
        events.append((day, f"🎯 Фокус проекта обновлён{ref}"))
    o, n = tasks_by_id(old), tasks_by_id(new)
    for tid in sorted(set(o) - set(n)):
        events.append((day, f"🗑 Удалена задача {tid} «{o[tid].get('title', '')}»{ref}"))
    for tid in sorted(set(o) & set(n)):
        a, b = o[tid], n[tid]
        sa, sb = a.get("status"), b.get("status")
        if sa != sb and sb not in CLOSED:  # закрытие и так видно по полю closed
            ia, la = STATUSES.get(sa, ("", sa))
            ib, lb = STATUSES.get(sb, ("", sb))
            extra = f": {b['waiting_for']}" if sb == "waiting" and b.get("waiting_for") else ""
            events.append((day, f"🔄 {tid} «{b.get('title', '')}»: {la} → {lb}{extra}{ref}"))
        changed = [label for key, label in TRACKED_FIELDS.items()
                   if a.get(key) != b.get(key) and not (key == "waiting_for" and sa != sb)]
        if changed:
            events.append((day, f"✏️ {tid} «{b.get('title', '')}»: изменено — {', '.join(changed)}{ref}"))
    return events


def history_events(current: dict) -> list[tuple[dt.date, str]]:
    log = git("log", "--reverse", "--format=%H%x09%h%x09%ad", "--date=short", "--", TASKS_REL)
    events: list[tuple[dt.date, str]] = []
    prev: dict = {}
    for line in log.splitlines():
        full, short, d = line.split("\t")
        try:
            snap = parse(git("show", f"{full}:{TASKS_REL}"))
        except tomllib.TOMLDecodeError:
            continue
        if prev:
            events += diff_events(prev, snap, dt.date.fromisoformat(d), f" ({short})")
        prev = snap
    if prev:  # незакоммиченные правки
        events += diff_events(prev, current, dt.date.today(), "")
    return events


# ---------------------------------------------------------------- отрисовка


def bar(done: int, total: int, width: int = 10) -> str:
    if not total:
        return "—"
    filled = round(width * done / total)
    return f"{'█' * filled}{'░' * (width - filled)} {done}/{total}"


def stage_status(tasks: list[dict]) -> str:
    if tasks and all(t["status"] in CLOSED for t in tasks):
        return "done"
    if any(t["status"] in {"done", "in_progress", "waiting"} for t in tasks):
        return "in_progress"
    return "planned"


def fmt_date(d: dt.date) -> str:
    return d.strftime("%d.%m.%Y")


def task_line(t: dict, stages: dict, today: dt.date, with_stage: bool = True) -> str:
    parts = [f"**{t['id']}** {t['title']}"]
    if with_stage:
        parts.append(f"<sub>{stages[t['stage']]['title']}</sub>")
    tail = []
    if t.get("blocked_by"):
        tail.append("после " + ", ".join(t["blocked_by"]))
    if t.get("plan"):
        tail.append(f"[план](../../{t['plan']})")
    if t.get("commits"):
        tail.append("коммиты " + ", ".join(f"`{c}`" for c in t["commits"]))
    line = " · ".join(parts)
    if tail:
        line += " — " + "; ".join(tail)
    if t.get("notes"):
        line += f"<br>↳ {t['notes']}"
    return line


def render(data: dict, today: dt.date) -> str:
    meta = data["meta"]
    stages = {s["id"]: s for s in data["stage"]}
    tasks = data["task"]
    by_stage: dict[str, list[dict]] = defaultdict(list)
    for t in tasks:
        by_stage[t["stage"]].append(t)
    counts = Counter(t["status"] for t in tasks)
    total = len(tasks)
    closed = counts["done"] + counts["cancelled"]

    out: list[str] = []
    w = out.append
    w("# Состояние проекта Hotaru")
    w("")
    w("> Файл собирается автоматически командой `python3 scripts/project_status.py` из")
    w(f"> [`{Path(TASKS_REL).name}`]({Path(TASKS_REL).name}) и истории git. Руками не править — правьте `tasks.toml`.")
    w("> Правила ведения: [README.md](README.md).")
    w("")
    w(f"Обновлено: **{fmt_date(today)}**. Всего задач: **{total}**, закрыто **{closed}** "
      f"({round(100 * closed / total) if total else 0}%).")
    w("")
    w("| " + " | ".join(f"{icon} {label}" for icon, label in STATUSES.values()) + " |")
    w("|" + "---|" * len(STATUSES))
    w("| " + " | ".join(str(counts[s]) for s in STATUSES) + " |")
    w("")

    w("## 🎯 Где мы сейчас")
    w("")
    w(meta["focus"].strip())
    w("")

    w("## 🗺 Направления и этапы")
    w("")
    w("| Направление | Состояние | Прогресс | Открыто |")
    w("|---|---|---|---|")
    for sid, s in stages.items():
        st = by_stage.get(sid, [])
        done = sum(t["status"] in CLOSED for t in st)
        open_ids = ", ".join(t["id"] for t in st if t["status"] not in CLOSED) or "—"
        w(f"| **{s['title']}**{('<br><sub>' + s['goal'] + '</sub>') if s.get('goal') else ''} "
          f"| {STAGE_STATUS[stage_status(st)]} | `{bar(done, len(st))}` | {open_ids} |")
    w("")

    waiting = sorted((t for t in tasks if t["status"] == "waiting"), key=lambda t: t["waiting_since"])
    w(f"## ⏳ Ждут ответа ({len(waiting)})")
    w("")
    if waiting:
        w("| Задача | Чего ждём | Ждём с | Дней |")
        w("|---|---|---|---|")
        for t in waiting:
            days = (today - t["waiting_since"]).days
            w(f"| **{t['id']}** {t['title']} | {t['waiting_for']} | {fmt_date(t['waiting_since'])} | {days} |")
    else:
        w("Ничего не ждёт ответа.")
    w("")

    for status in ("in_progress", "todo"):
        icon, label = STATUSES[status]
        items = [t for t in tasks if t["status"] == status]
        w(f"## {icon} {label} ({len(items)})")
        w("")
        if not items:
            w("Пусто.")
            w("")
            continue
        if status == "todo":
            for sid, s in stages.items():
                group = [t for t in items if t["stage"] == sid]
                if group:
                    w(f"**{s['title']}**")
                    w("")
                    for t in group:
                        w(f"- {task_line(t, stages, today, with_stage=False)}")
                    w("")
        else:
            for t in items:
                w(f"- {task_line(t, stages, today)}")
            w("")

    done = sorted((t for t in tasks if t["status"] in CLOSED), key=lambda t: t["closed"], reverse=True)
    recent = [t for t in done if (today - t["closed"]).days <= RECENT_DAYS]
    older = [t for t in done if t not in recent]
    w(f"## ✅ Закрыто ({len(done)})")
    w("")

    def closed_rows(items: list[dict]) -> None:
        w("| Закрыта | Задача | Направление |")
        w("|---|---|---|")
        for t in items:
            icon = STATUSES[t["status"]][0]
            w(f"| {fmt_date(t['closed'])} | {icon} **{t['id']}** {t['title']} | {stages[t['stage']]['title']} |")
        w("")

    if recent:
        w(f"За последние {RECENT_DAYS} дней:")
        w("")
        closed_rows(recent)
    else:
        w(f"За последние {RECENT_DAYS} дней ничего не закрыто.")
        w("")
    if older:
        w(f"<details><summary>Раньше ({len(older)})</summary>")
        w("")
        closed_rows(older)
        w("</details>")
        w("")

    # Хронология
    events: list[tuple[dt.date, int, str]] = []
    for t in tasks:
        events.append((t["created"], 0, f"➕ Поставлена {t['id']} «{t['title']}»"))
        if t["status"] in CLOSED:
            icon = STATUSES[t["status"]][0]
            word = "Закрыта" if t["status"] == "done" else "Отменена"
            events.append((t["closed"], 2, f"{icon} {word} {t['id']} «{t['title']}»"))
        for entry in t.get("log", []):
            events.append((entry["date"], 1, f"📝 {t['id']}: {entry['text']}"))
    for d, text in history_events(data):
        events.append((d, 1, text))
    for d, h, s in commits():
        events.append((d, 3, f"`{h}` {s}"))

    by_day: dict[dt.date, list[tuple[int, str]]] = defaultdict(list)
    for d, order, text in events:
        by_day[d].append((order, text))
    w("## 📜 Хронология")
    w("")
    w("Задачи (поставлены, закрыты, изменены, заметки) и коммиты по дням, свежие сверху.")
    w("")
    months: dict[str, list[dt.date]] = defaultdict(list)
    for d in sorted(by_day, reverse=True):
        months[d.strftime("%Y-%m")].append(d)
    for i, (month, days) in enumerate(months.items()):
        n = sum(len(by_day[d]) for d in days)
        w(f"<details{' open' if i == 0 else ''}><summary><b>{month}</b> — событий: {n}</summary>")
        w("")
        for d in days:
            w(f"**{fmt_date(d)}**")
            w("")
            for _, text in sorted(by_day[d], key=lambda x: x[0]):
                w(f"- {text}")
            w("")
        w("</details>")
        w("")
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="только проверить, ничего не записывать")
    ap.add_argument("--date", type=dt.date.fromisoformat, help="дата «сегодня» (для воспроизводимости)")
    args = ap.parse_args()
    try:
        data = load()
    except TrackerError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    # Дата «сегодня» — дата последнего изменения проекта, а не часы машины:
    # иначе STATUS.md менялся бы каждый день без изменений в проекте.
    last_commit = commits()[:1]
    dirty = bool(git("status", "--porcelain"))
    today = args.date or (last_commit[0][0] if last_commit and not dirty else dt.date.today())
    text = render(data, today)
    if args.check:
        current = STATUS.read_text(encoding="utf-8") if STATUS.exists() else ""
        # Сравниваем без того, что зависит от даты сборки: строки «Обновлено», числа дней ожидания,
        # деления закрытых на «свежие/раньше» и хронологии (в ней коммит, где лежит сам STATUS.md).
        def core(s: str) -> list[str]:
            s = s.split("## 📜 Хронология")[0]
            lines = [re.sub(r"\| \d+ \|$", "|", l) for l in s.splitlines()
                     if not l.startswith(("Обновлено:", "За последние", "<details>", "</details>"))]
            return sorted(l for l in lines if l.strip())
        if core(current) != core(text):
            print("STATUS.md устарел: запустите python3 scripts/project_status.py", file=sys.stderr)
            return 2
        print(f"ok: {len(data['task'])} задач, STATUS.md актуален")
        return 0
    STATUS.write_text(text, encoding="utf-8")
    print(f"записан {STATUS.relative_to(ROOT)}: {len(data['task'])} задач")
    return 0


if __name__ == "__main__":
    sys.exit(main())
