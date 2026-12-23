import { useState } from "react";
import {
  ArrowUpRight,
  BadgeCheck,
  ChevronDown,
  ChevronUp,
  Layers,
} from "lucide-react";
import type { BriefingEntry } from "../types";

interface StoryCardProps {
  entry: BriefingEntry;
}

function formatShortDate(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return isoTimestamp.slice(0, 10);
  }
  return parsed.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function StoryCard({ entry }: StoryCardProps) {
  const [expanded, setExpanded] = useState(false);

  return (
    <article className="rounded-xl border border-paper-200 bg-white p-5 shadow-sm transition-colors hover:border-stone-300 dark:border-stone-800 dark:bg-stone-900/90 dark:hover:border-stone-700 sm:p-6">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
        <span className="inline-flex items-center rounded-md bg-stone-900 px-2 py-0.5 font-mono font-semibold text-paper-50 dark:bg-paper-50 dark:text-stone-900">
          #{entry.rank}
        </span>

        <span className="inline-flex items-center rounded-full bg-indigo-50 px-2.5 py-0.5 font-medium text-indigo-700 dark:bg-indigo-950/70 dark:text-indigo-300">
          {entry.category}
        </span>

        {entry.is_official_vendor && (
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
            <BadgeCheck className="h-3.5 w-3.5" />
            Official
          </span>
        )}

        <span className="text-stone-500 dark:text-stone-400">
          {entry.primary_source}
        </span>

        <span className="text-stone-300 dark:text-stone-700">·</span>

        <span className="inline-flex items-center gap-1 text-stone-500 dark:text-stone-400">
          <Layers className="h-3.5 w-3.5" />
          {entry.outlet_count} {entry.outlet_count === 1 ? "outlet" : "outlets"}
        </span>

        <span className="ml-auto font-mono text-stone-400 dark:text-stone-500">
          {formatShortDate(entry.published_at)}
        </span>
      </div>

      <h2 className="font-serif text-xl font-semibold leading-snug tracking-tight text-stone-900 dark:text-stone-50 sm:text-[1.35rem]">
        <a
          href={entry.url}
          target="_blank"
          rel="noopener noreferrer"
          className="group inline-flex items-baseline gap-1.5 hover:text-indigo-700 dark:hover:text-indigo-300"
        >
          <span>{entry.headline}</span>
          <ArrowUpRight className="h-4 w-4 shrink-0 translate-y-0.5 text-stone-400 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-indigo-600 dark:group-hover:text-indigo-300" />
        </a>
      </h2>

      <p className="mt-2.5 text-[15px] leading-relaxed text-stone-700 dark:text-stone-300">
        {entry.summary}
      </p>

      <div className="mt-3.5 border-l-2 border-indigo-400/80 pl-3.5 text-sm leading-relaxed text-stone-600 dark:border-indigo-500/70 dark:text-stone-400">
        <span className="font-semibold text-stone-800 dark:text-stone-200">
          Why it matters:{" "}
        </span>
        {entry.why_it_matters}
      </div>

      {entry.related_links.length > 0 && (
        <div className="mt-4 border-t border-paper-200 pt-3 dark:border-stone-800">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-stone-500 transition-colors hover:text-stone-900 dark:text-stone-400 dark:hover:text-stone-200"
            aria-expanded={expanded}
          >
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" />
            )}
            Related coverage ({entry.related_links.length})
          </button>

          {expanded && (
            <ul className="mt-2.5 space-y-1.5 pl-1 text-sm">
              {entry.related_links.map((link) => (
                <li key={link.url} className="flex items-baseline gap-2">
                  <span className="text-stone-400">•</span>
                  <a
                    href={link.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-stone-700 underline decoration-stone-300 underline-offset-2 hover:text-indigo-700 hover:decoration-indigo-400 dark:text-stone-300 dark:decoration-stone-700 dark:hover:text-indigo-300"
                  >
                    {link.title}
                  </a>
                  <span className="shrink-0 text-xs text-stone-400 dark:text-stone-500">
                    ({link.source_name})
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </article>
  );
}
