import { useEffect, useMemo, useState } from "react";
import {
  Calendar,
  Moon,
  Newspaper,
  Search,
  Sun,
  Terminal,
  X,
} from "lucide-react";
import { StoryCard } from "./components/StoryCard";
import type { PulseExportBundle } from "./types";

const THEME_STORAGE_KEY = "news-pulse-theme";

function getInitialDarkMode(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
  if (saved === "dark") return true;
  if (saved === "light") return false;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
}

export default function App() {
  const [darkMode, setDarkMode] = useState<boolean>(getInitialDarkMode);
  const [bundle, setBundle] = useState<PulseExportBundle | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedProfileId, setSelectedProfileId] = useState<string>("");
  const [selectedWeekId, setSelectedWeekId] = useState<string>("");
  const [selectedCategory, setSelectedCategory] = useState<string>("All");
  const [searchQuery, setSearchQuery] = useState<string>("");

  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) {
      root.classList.add("dark");
      window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    } else {
      root.classList.remove("dark");
      window.localStorage.setItem(THEME_STORAGE_KEY, "light");
    }
  }, [darkMode]);

  useEffect(() => {
    let active = true;
    async function loadPulseData() {
      try {
        const response = await fetch("./pulse.json", { cache: "no-cache" });
        if (!response.ok) {
          throw new Error(`HTTP ${response.status} loading ./pulse.json`);
        }
        const parsed = (await response.json()) as PulseExportBundle;
        if (!active) return;
        setBundle(parsed);
        const firstProfile = parsed.profiles[0];
        if (firstProfile) {
          setSelectedProfileId(firstProfile.id);
          setSelectedWeekId(firstProfile.weeks[0]?.iso_week ?? "");
        }
      } catch (err) {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load pulse.json");
      } finally {
        if (active) setLoading(false);
      }
    }
    void loadPulseData();
    return () => {
      active = false;
    };
  }, []);

  const activeProfile = useMemo(() => {
    if (!bundle || bundle.profiles.length === 0) return null;
    return (
      bundle.profiles.find((p) => p.id === selectedProfileId) ??
      bundle.profiles[0]
    );
  }, [bundle, selectedProfileId]);

  const activeWeek = useMemo(() => {
    if (!activeProfile || activeProfile.weeks.length === 0) return null;
    return (
      activeProfile.weeks.find((w) => w.iso_week === selectedWeekId) ??
      activeProfile.weeks[0]
    );
  }, [activeProfile, selectedWeekId]);

  const categoryCounts = useMemo(() => {
    const counts = new Map<string, number>();
    if (!activeWeek) return counts;
    for (const entry of activeWeek.entries) {
      counts.set(entry.category, (counts.get(entry.category) ?? 0) + 1);
    }
    return counts;
  }, [activeWeek]);

  const visibleCategories = useMemo(() => {
    if (!activeProfile || !activeWeek) return [];
    const ordered = activeProfile.categories.filter(
      (cat) => (categoryCounts.get(cat) ?? 0) > 0
    );
    for (const cat of categoryCounts.keys()) {
      if (!ordered.includes(cat)) ordered.push(cat);
    }
    return ordered;
  }, [activeProfile, activeWeek, categoryCounts]);

  const filteredEntries = useMemo(() => {
    if (!activeWeek) return [];
    const q = searchQuery.trim().toLowerCase();
    return activeWeek.entries.filter((entry) => {
      if (selectedCategory !== "All" && entry.category !== selectedCategory) {
        return false;
      }
      if (!q) return true;
      return (
        entry.headline.toLowerCase().includes(q) ||
        entry.summary.toLowerCase().includes(q) ||
        entry.why_it_matters.toLowerCase().includes(q) ||
        entry.primary_source.toLowerCase().includes(q) ||
        entry.category.toLowerCase().includes(q)
      );
    });
  }, [activeWeek, selectedCategory, searchQuery]);

  function handleProfileChange(nextId: string) {
    setSelectedProfileId(nextId);
    setSelectedCategory("All");
    setSearchQuery("");
    const nextProfile = bundle?.profiles.find((p) => p.id === nextId);
    setSelectedWeekId(nextProfile?.weeks[0]?.iso_week ?? "");
  }

  function handleWeekChange(nextWeek: string) {
    setSelectedWeekId(nextWeek);
    setSelectedCategory("All");
  }

  return (
    <div className="min-h-screen bg-paper-50 text-stone-900 transition-colors dark:bg-stone-950 dark:text-stone-100">
      <header className="sticky top-0 z-20 border-b border-paper-200 bg-paper-50/90 backdrop-blur-md dark:border-stone-800 dark:bg-stone-950/90">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-stone-900 text-paper-50 dark:bg-paper-50 dark:text-stone-900">
              <Newspaper className="h-4 w-4" />
            </div>
            <div>
              <h1 className="font-serif text-lg font-bold leading-none tracking-tight">
                News Pulse
              </h1>
              <p className="mt-0.5 text-[11px] uppercase tracking-wider text-stone-500 dark:text-stone-400">
                Weekly Briefing Reader
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {bundle && bundle.profiles.length > 1 && (
              <select
                aria-label="Select topic profile"
                value={activeProfile?.id ?? ""}
                onChange={(e) => handleProfileChange(e.target.value)}
                className="rounded-lg border border-paper-200 bg-white px-2.5 py-1.5 text-xs font-medium text-stone-800 focus:border-indigo-500 focus:outline-none dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100"
              >
                {bundle.profiles.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name}
                  </option>
                ))}
              </select>
            )}

            {activeProfile && activeProfile.weeks.length > 0 && (
              <div className="relative flex items-center">
                <Calendar className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-stone-400" />
                <select
                  aria-label="Select ISO week"
                  value={activeWeek?.iso_week ?? ""}
                  onChange={(e) => handleWeekChange(e.target.value)}
                  className="rounded-lg border border-paper-200 bg-white py-1.5 pl-8 pr-3 font-mono text-xs font-medium text-stone-800 focus:border-indigo-500 focus:outline-none dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100"
                >
                  {activeProfile.weeks.map((week) => (
                    <option key={week.iso_week} value={week.iso_week}>
                      {week.iso_week}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <button
              type="button"
              onClick={() => setDarkMode((prev) => !prev)}
              aria-label="Toggle color theme"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-paper-200 bg-white text-stone-600 transition-colors hover:bg-paper-100 hover:text-stone-900 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-300 dark:hover:bg-stone-800"
            >
              {darkMode ? (
                <Sun className="h-4 w-4" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
        {loading && (
          <div className="space-y-4">
            {[1, 2, 3].map((n) => (
              <div
                key={n}
                className="h-40 animate-pulse rounded-xl border border-paper-200 bg-white/80 dark:border-stone-800 dark:bg-stone-900/60"
              />
            ))}
          </div>
        )}

        {!loading && error && (
          <div className="rounded-xl border border-red-200 bg-red-50 p-5 text-sm text-red-800 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
            <p className="font-semibold">Could not load weekly briefing bundle</p>
            <p className="mt-1 font-mono text-xs">{error}</p>
          </div>
        )}

        {!loading && !error && (!activeProfile || !activeWeek) && (
          <section className="rounded-2xl border border-paper-200 bg-white p-8 text-center shadow-sm dark:border-stone-800 dark:bg-stone-900">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-paper-100 text-stone-700 dark:bg-stone-800 dark:text-stone-200">
              <Terminal className="h-6 w-6" />
            </div>
            <h2 className="mt-4 font-serif text-2xl font-semibold text-stone-900 dark:text-stone-50">
              No weekly briefings exported yet
            </h2>
            <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-stone-600 dark:text-stone-400">
              Run your first profile sync to populate{" "}
              <code className="rounded bg-paper-100 px-1.5 py-0.5 font-mono text-xs dark:bg-stone-800">
                web/public/pulse.json
              </code>{" "}
              with a ranked Top-N weekly briefing.
            </p>
            <div className="mx-auto mt-5 max-w-md rounded-lg bg-stone-900 px-4 py-3 text-left font-mono text-xs text-paper-50 dark:bg-stone-950">
              uv run pulse sync --profile ai-sdlc
            </div>
          </section>
        )}

        {!loading && !error && activeProfile && activeWeek && (
          <>
            <section className="mb-6 border-b border-paper-200 pb-6 dark:border-stone-800">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-serif text-3xl font-bold tracking-tight text-stone-900 dark:text-stone-50">
                  {activeProfile.name}
                </h2>
                <span className="font-mono text-xs text-stone-500 dark:text-stone-400">
                  {activeWeek.iso_week} · {activeWeek.date_range}
                </span>
              </div>

              {activeProfile.description && (
                <p className="mt-2 max-w-2xl text-sm leading-relaxed text-stone-600 dark:text-stone-400">
                  {activeProfile.description}
                </p>
              )}

              <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-stone-500 dark:text-stone-400">
                <span>
                  <strong className="font-mono text-stone-800 dark:text-stone-200">
                    {activeWeek.total_scanned}
                  </strong>{" "}
                  scanned
                </span>
                <span>
                  <strong className="font-mono text-stone-800 dark:text-stone-200">
                    {activeWeek.total_stories}
                  </strong>{" "}
                  deduplicated stories
                </span>
                <span>
                  <strong className="font-mono text-stone-800 dark:text-stone-200">
                    Top {activeWeek.entries.length}
                  </strong>{" "}
                  briefing
                </span>
              </div>

              <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setSelectedCategory("All")}
                    className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                      selectedCategory === "All"
                        ? "bg-stone-900 text-paper-50 dark:bg-paper-50 dark:text-stone-900"
                        : "bg-paper-100 text-stone-600 hover:bg-paper-200 dark:bg-stone-800 dark:text-stone-300 dark:hover:bg-stone-700"
                    }`}
                  >
                    All ({activeWeek.entries.length})
                  </button>
                  {visibleCategories.map((category) => (
                    <button
                      key={category}
                      type="button"
                      onClick={() => setSelectedCategory(category)}
                      className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                        selectedCategory === category
                          ? "bg-indigo-600 text-white dark:bg-indigo-500"
                          : "bg-paper-100 text-stone-600 hover:bg-paper-200 dark:bg-stone-800 dark:text-stone-300 dark:hover:bg-stone-700"
                      }`}
                    >
                      {category} ({categoryCounts.get(category) ?? 0})
                    </button>
                  ))}
                </div>

                <div className="relative sm:w-56">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-stone-400" />
                  <input
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Filter stories…"
                    className="w-full rounded-lg border border-paper-200 bg-white py-1.5 pl-8 pr-7 text-xs text-stone-800 placeholder:text-stone-400 focus:border-indigo-500 focus:outline-none dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery("")}
                      aria-label="Clear search"
                      className="absolute right-2 top-2 text-stone-400 hover:text-stone-600 dark:hover:text-stone-200"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            </section>

            {filteredEntries.length === 0 ? (
              <div className="rounded-xl border border-paper-200 bg-white p-8 text-center text-sm text-stone-500 dark:border-stone-800 dark:bg-stone-900 dark:text-stone-400">
                No stories match the current filter.
              </div>
            ) : (
              <div className="space-y-4">
                {filteredEntries.map((entry) => (
                  <StoryCard key={entry.story_id} entry={entry} />
                ))}
              </div>
            )}
          </>
        )}
      </main>

      <footer className="mx-auto max-w-4xl border-t border-paper-200 px-4 py-6 text-xs text-stone-400 dark:border-stone-800 dark:text-stone-500 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>News Pulse — Subject-agnostic weekly briefing engine</span>
          {bundle && (
            <span className="font-mono">
              Bundle generated {bundle.generated_at.slice(0, 10)}
            </span>
          )}
        </div>
      </footer>
    </div>
  );
}
