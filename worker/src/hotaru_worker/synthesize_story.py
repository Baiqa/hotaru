"""Раннер полного материала о событии (формат full_story).

События — из файла (--events-file) или все события ядра без материала (--core-since ДАТА). Второй
режим возобновляемый: готовое пропускается само, а событие, проваленное MAX_CORE_FAILURES раз (по
журналу --log), больше не берётся. Дневная квота останавливает прогон, продолжать на следующий день. С --dry-run результат пишется в JSONL, БД не меняется;
без него годные материалы записываются в renders.
--from-jsonl загружает в БД уже готовые результаты пробы, не вызывая модель.
"""

import json
import logging
import os
import time

import httpx
from google.genai import errors as genai_errors

from . import config, db, quota, runlog, story_synthesis, synthesis

logger = logging.getLogger("hotaru_worker.synthesize_story")


MAX_CORE_FAILURES = 2
# Перегрузка Gemini (503) длится от минут до часов (2026-10-20, 2026-12-10, 2026-12-21). Ждём и
# повторяем то же событие, а не перебираем впустую остальную очередь; ~3 часа — и сдаёмся.
OUTAGE_PAUSE_SECONDS = 600
MAX_OUTAGE_PAUSES = 18


def _is_outage(exc: Exception) -> bool:
    return isinstance(exc, httpx.TransportError) or (
        isinstance(exc, genai_errors.APIError) and (exc.code == 429 or exc.code >= 500) and not quota.is_daily_quota(exc)
    )


def generate_waiting_out_outage(generate):
    """generate() с ожиданием, пока модель недоступна. Последняя ошибка пробрасывается."""
    for pause in range(MAX_OUTAGE_PAUSES + 1):
        try:
            return generate()
        except (genai_errors.APIError, httpx.TransportError) as exc:
            if not _is_outage(exc) or pause == MAX_OUTAGE_PAUSES or runlog.out_of_time():
                raise
            logger.warning("модель недоступна (%s), пауза %s мин (%s/%s)", getattr(exc, "code", "сеть"),
                           OUTAGE_PAUSE_SECONDS // 60, pause + 1, MAX_OUTAGE_PAUSES)
            time.sleep(OUTAGE_PAUSE_SECONDS)


def core_queue(database_url: str, since: str, log_path: str | None) -> list[str]:
    failures: dict[str, int] = {}
    if log_path and os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as fh:
            for line in fh:
                rec = json.loads(line)
                # Только провал пост-проверки. Сбой API (запись с error) — не вина события.
                if rec.get("result") and not rec["result"].get("ok"):
                    failures[rec["event_id"]] = failures.get(rec["event_id"], 0) + 1
    with db.connect(database_url) as conn:
        ids = db.core_events_missing_story(conn, since)
    return [i for i in ids if failures.get(i, 0) < MAX_CORE_FAILURES]


def load_jsonl(path: str) -> dict:
    """Записывает в БД годные результаты пробы. Если событие есть в файле дважды, побеждает
    последняя запись (перезапуск проваленных дописывается в конец)."""
    records = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            records[rec["event_id"]] = rec
    stats = {"events": len(records), "written": 0, "skipped": 0}
    with db.connect(config.load().database_url) as conn:
        for event_id, rec in records.items():
            result = rec.get("result")
            if not result or not result.get("ok"):
                stats["skipped"] += 1
                continue
            db.save_story_render(conn, event_id, result["model"], result)
            stats["written"] += 1
    return stats


def run_once() -> dict:
    args = runlog.args()
    if args.from_jsonl:
        return load_jsonl(args.from_jsonl)
    cfg = config.load()
    if args.core_since:
        event_ids = core_queue(cfg.database_url, args.core_since, args.log)
        logger.info("ядро: осталось %s событий без полного материала", len(event_ids))
    elif args.events_file:
        with open(args.events_file, encoding="utf-8") as fh:
            event_ids = [line.strip() for line in fh if line.strip()]
    else:
        raise SystemExit("нужен --events-file FILE, --core-since ДАТА или --from-jsonl FILE")

    client = synthesis.build_client()
    stats = {"events": 0, "written": 0, "failed": 0, "no_articles": 0}
    with open(args.dry_run or args.log or os.devnull, "a", encoding="utf-8") as out:
        for event_id in event_ids:
            if runlog.out_of_time():
                stats["stopped_by_time"] = True
                break
            # Соединение не держим во время вызова модели (урок 2026-12-10).
            with db.connect(cfg.database_url) as conn:
                rows = db.event_articles_for_story(conn, event_id)
                originals, years = db.event_originals(conn, event_id)
                context = db.story_context_for_event(conn, event_id, story_synthesis.STORY_CONTEXT_EVENTS)
            stats["events"] += 1
            if not rows:
                stats["no_articles"] += 1
                continue
            articles = story_synthesis.select_articles(rows)
            published = [a["published_at"] for a in articles if a.get("published_at")]
            event_year = max(published).year if published else None
            try:
                result = generate_waiting_out_outage(
                    lambda: story_synthesis.generate_story(
                        client, event_id, articles, originals, years, event_year, story_context=context
                    )
                )
            except (genai_errors.APIError, httpx.TransportError, ValueError) as exc:
                if isinstance(exc, genai_errors.APIError) and quota.is_daily_quota(exc):
                    stats["stopped_quota"] = True
                    logger.warning("дневная квота кончилась на событии %s", event_id)
                    break
                if _is_outage(exc):
                    stats["stopped_outage"] = True
                    logger.warning("модель недоступна слишком долго, останавливаюсь на событии %s", event_id)
                    break
                logger.warning("сбой генерации для события %s (%s)", event_id, exc)
                stats["failed"] += 1
                out.write(json.dumps({"event_id": event_id, "error": str(exc)}, ensure_ascii=False) + "\n")
                out.flush()
                continue
            record = {
                "event_id": event_id,
                "articles_used": [
                    {"article_id": str(a["article_id"]), "source": a["source_name"], "has_body": bool(a.get("body"))}
                    for a in articles
                ],
                "story_context": len(context),
                "result": result,
            }
            if not result["ok"]:
                stats["failed"] += 1
            else:
                stats["written"] += 1
                if not args.dry_run:
                    with db.connect(cfg.database_url) as conn:
                        db.save_story_render(conn, event_id, result["model"], result)
            out.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            out.flush()
    logger.info("полный материал, проба: %s", stats)
    return stats


def _add_arguments(parser) -> None:
    parser.add_argument("--events-file", help="файл с id событий, по одному в строке")
    parser.add_argument("--dry-run", metavar="JSONL", help="писать результат в файл, БД не менять")
    parser.add_argument("--core-since", metavar="ДАТА", help="все события ядра без материала, последняя статья после этой даты")
    parser.add_argument("--log", metavar="JSONL", help="журнал результатов (дописывается), вместе с записью в БД")
    parser.add_argument("--from-jsonl", metavar="JSONL", help="записать в БД готовые результаты пробы, модель не вызывать")


def main() -> None:
    runlog.run("synthesize-story", run_once, add_arguments=_add_arguments)


if __name__ == "__main__":
    main()
