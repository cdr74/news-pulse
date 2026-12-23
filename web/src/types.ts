export interface RelatedLink {
  title: string;
  url: string;
  source_name: string;
}

export interface BriefingEntry {
  rank: number;
  story_id: string;
  headline: string;
  summary: string;
  why_it_matters: string;
  category: string;
  substance_score: number;
  outlet_count: number;
  primary_source: string;
  is_official_vendor: boolean;
  url: string;
  related_links: RelatedLink[];
  published_at: string;
}

export interface WeeklyBriefingArchive {
  iso_week: string;
  date_range: string;
  generated_at: string;
  total_scanned: number;
  total_passed_sieve: number;
  total_stories: number;
  entries: BriefingEntry[];
}

export interface ProfileArchive {
  id: string;
  name: string;
  description: string;
  categories: string[];
  weeks: WeeklyBriefingArchive[];
}

export interface PulseExportBundle {
  schema_version: string;
  generated_at: string;
  profiles: ProfileArchive[];
}
