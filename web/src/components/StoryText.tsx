"use client";

import { Fragment, useId, useState } from "react";
import type { Section, Sentence } from "@/lib/story-render";
import { plural } from "@/lib/format-date";
import { QuoteNote } from "./QuoteNote";

const MAX_LIGHTS = 3;

function outletsOf(sentence: Sentence): string[] {
  return [...new Set(sentence.quotes.map((q) => q.sourceName))];
}

function SentenceWithSources({ sentence }: { sentence: Sentence }) {
  const [open, setOpen] = useState(false);
  const noteId = useId();
  const outlets = outletsOf(sentence);

  if (outlets.length === 0) return <span>{sentence.text} </span>;

  const label = `${plural(outlets.length, "Источник", "Источники", "Источники")}: ${outlets.join(", ")}`;
  return (
    <>
      <span className={open ? "bg-glow box-decoration-clone transition-colors" : "transition-colors"}>
        {sentence.text}
      </span>
      {/* Огоньков столько, сколько изданий стоит за предложением. */}
      <button
        type="button"
        aria-expanded={open}
        aria-controls={noteId}
        aria-label={label}
        title={label}
        onClick={() => setOpen(!open)}
        className="group mx-0.5 inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center gap-[3px] rounded-full px-1 align-middle hover:bg-glow focus-visible:outline-2 focus-visible:outline-firefly"
      >
        {outlets.slice(0, MAX_LIGHTS).map((name) => (
          <span key={name} className="size-[7px] rounded-full bg-firefly" />
        ))}
      </button>{" "}
      <span id={noteId} hidden={!open} className="my-3 space-y-3 rounded-lg bg-raised px-4 py-3 not-[[hidden]]:block">
        {sentence.quotes.map((q, i) => (
          <QuoteNote key={i} quote={q} />
        ))}
      </span>
    </>
  );
}

export function StoryText({ sections }: { sections: Section[] }) {
  return (
    <div className="flex flex-col gap-9">
      {sections.map((section, i) => (
        <section key={i}>
          {section.heading && (
            <h2 className="mb-2 font-serif text-[1.375rem] font-semibold leading-snug text-balance">{section.heading}</h2>
          )}
          <p className="font-serif text-[1.125rem] leading-[1.7] text-pretty">
            {section.sentences.map((s, j) => (
              <Fragment key={j}>
                <SentenceWithSources sentence={s} />
              </Fragment>
            ))}
          </p>
        </section>
      ))}
    </div>
  );
}
