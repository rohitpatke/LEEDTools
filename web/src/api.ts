// Talks to our own server only. Addresses go in request bodies, never in a URL.

export type VersionId = "v4" | "v4.1" | "v5";
export type Point = { lat: number; lon: number };
export type Suggestion = Point & { place_id: string; label: string };
export type Problem = {
  code: string;
  message: string;
  next_step: string;
  matches?: { place_id: string; label: string }[];
};
export type Step = "locating" | "finding_stops" | "counting_trips" | "scoring";

export type Config = {
  versions: {
    id: VersionId;
    label: string;
    credit: string;
    max_points: number;
    credit_max_points: number;
  }[];
  max_entrances: number;
  map: string | null;
};

/** Trips for each day of the week, Monday first. */
export type ByDay = Record<string, number>;

export type Route = Point & {
  agency: string;
  route: string;
  mode: string;
  stop: string;
  stop_id: string;
  direction: string;
  walk_mi: number;
  weekday_trips: number;
  weekend_trips: number;
  walk_ends_at: string;
  entrance: number;
  path: [number, number][];
  share: { weekday: number; weekend: number };
  by_day: ByDay;
  drop_off_only: ByDay;
  other_direction: null | { direction: string; by_day: ByDay };
  checks: string[];
  schedules: { day: string; departures: number[] }[];
};

export type Excluded = Point & {
  agency: string;
  route: string;
  mode: string;
  stop: string;
  stop_id: string;
  walk_mi: number | null;
  reason: string;
};

/** A score that other eligible stops and directions would give. */
export type OtherScore = {
  points: number;
  bonus_points: number;
  weekday_trips: number;
  weekend_trips: number;
  changes: {
    agency: string;
    route: string;
    mode: string;
    stop: string;
    direction: string;
    walk_mi: number | null;
  }[];
};

export type Tier = { points: number; weekday: number; weekend: number };

export type Result = {
  version: VersionId;
  version_label: string;
  credit: string;
  scope: string;
  address: string;
  site: Point & {
    address_lat: number;
    address_lon: number;
    pin_moved: boolean;
    pin_moved_ft: number;
    entrances: Point[];
    entrance_confirmed: boolean;
  };
  generated_at: string;
  score: {
    points: number;
    max_points: number;
    base_points: number;
    bonus_points: number;
    table: string;
    weekday_trips: number;
    weekend_trips: number;
    weekday: string;
    weekend_days: string[];
    weekend_label: string;
    weekend_note: string;
    extra_point: string | null;
    next_tier: null | {
      points: number;
      weekday_required: number;
      weekend_required: number;
      weekday_needed: number;
      weekend_needed: number;
    };
  };
  boarding_only: { points: number; weekday_trips: number; weekend_trips: number };
  choices: { summary: string; every_combination: boolean; lowest: OtherScore; best: OtherScore };
  classifications: { service: string; changes_points: boolean; text: string }[];
  zero_day: null | {
    changes_points: boolean;
    published_points: number;
    stricter_points: number;
    text: string;
  };
  standing: string;
  completeness: {
    status: "known_missing_service" | "coverage_not_verified" | "verified_complete";
    label: string;
    summary: string;
    effect: string | null;
    missing: { name: string; why: string; near: string[] }[];
  };
  checklist: { done: boolean; text: string }[];
  not_evaluated: string[];
  areas: { miles: number; modes: string[]; shape: GeoJSON.Geometry }[];
  routes: Route[];
  excluded: Excluded[];
  notice: Problem | null;
  warnings: string[];
  assumptions: string[];
  rules: {
    version: string;
    note: string;
    tiers: Tier[];
    references: { title: string; url: string | null }[];
  };
  data: {
    name: string;
    downloaded: string;
    week_of?: string;
    covers_to?: string;
    published?: string | null;
    url?: string | null;
    sha256?: string | null;
    terms?: {
      url: string | null;
      version: string;
      reviewed: string;
      summary: string;
      confirmed: boolean;
    };
  }[];
  result_id: string;
};

export type Request = {
  version: VersionId;
  address?: string;
  place_id?: string;
  pin?: Point;
  more_entrances?: Point[];
  entrance_confirmed?: true;
  coverage_checked?: true;
};

export class Failure extends Error {
  constructor(readonly problem: Problem) {
    super(problem.code);
  }
}

const OFFLINE: Problem = {
  code: "offline",
  message: "We couldn't reach the server.",
  next_step: "Check your internet connection and try again.",
};

async function post(url: string, body: unknown, signal?: AbortSignal): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: signal ?? null,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Failure(OFFLINE);
  }
  if (response.ok) return response;
  const detail = (await response.json().catch(() => null)) as { error?: Problem } | null;
  throw new Failure(detail?.error ?? OFFLINE);
}

/** The server makes the PDF from its own stored copy of the result, so only the id is sent. */
export async function report(resultId: string): Promise<{ file: Blob; name: string }> {
  const response = await post("/api/report", { result_id: resultId });
  const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1];
  try {
    return { file: await response.blob(), name: name ?? "transit-estimate.pdf" };
  } catch {
    throw new Failure(OFFLINE);
  }
}

export async function getConfig(): Promise<Config> {
  const response = await fetch("/api/config").catch(() => null);
  if (!response?.ok) throw new Failure(OFFLINE);
  return response.json();
}

export async function suggest(text: string, signal: AbortSignal): Promise<Suggestion[]> {
  const response = await post("/api/suggest", { text }, signal);
  return ((await response.json()) as { suggestions: Suggestion[] }).suggestions;
}

/** Runs a calculation. The server sends one JSON object per line: each step, then the result. */
export async function calculate(request: Request, onStep: (step: Step) => void): Promise<Result> {
  const response = await post("/api/calculate", request);
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      text += value ?? "";
      const lines = text.split("\n");
      text = lines.pop()!;
      for (const line of lines) {
        const item = JSON.parse(line) as { step?: Step; result?: Result; error?: Problem };
        if (item.error) throw new Failure(item.error);
        if (item.result) return item.result;
        if (item.step) onStep(item.step);
      }
      if (done) throw new Failure(OFFLINE);
    }
  } catch (error) {
    throw error instanceof Failure ? error : new Failure(OFFLINE);
  }
}
