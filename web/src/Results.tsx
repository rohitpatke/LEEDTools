import { lazy, Suspense, useEffect, useState, type MouseEvent, type RefObject } from "react";
import { Failure, report } from "./api";
import type { Excluded, Point, Problem, Result, Route } from "./api";
import { anyDate, byHour, count, dateInWeek, day, miles, plural } from "./format";
import { ModeIcon } from "./ModeIcon";
import type { Theme } from "./theme";

const ResultMap = lazy(() => import("./ResultMap"));

const SECTIONS = [
  ["score", "Score"],
  ["map", "Map"],
  ["routes", "Routes"],
  ["assumptions", "Assumptions"],
  ["schedules", "Schedules"],
  ["download", "Download"],
] as const;

type Props = {
  result: Result;
  mapUrl: string | null;
  theme: Theme;
  stale: boolean;
  running: boolean;
  pin: Point | null;
  onPin: (pin: Point | null) => void;
  onRecalculate: (() => void) | null;
  heading: RefObject<HTMLHeadingElement | null>;
};

export function Results(props: Props) {
  const { result, stale, running, onRecalculate, heading } = props;
  return (
    <div className={`results${stale ? " stale" : ""}`}>
      <div className="sticky">
        <SectionLinks />
        {stale && (
          <div className="stale-note">
            <p role="status">
              <strong>Out of date.</strong> The address, version or pin changed after these results.
            </p>
            {onRecalculate && (
              <button
                type="button"
                className="primary"
                aria-disabled={running || undefined}
                onClick={onRecalculate}
              >
                Recalculate
              </button>
            )}
          </div>
        )}
      </div>
      <Score result={result} heading={heading} />
      <section aria-labelledby="map" className="card">
        <h2 id="map" tabIndex={-1}>
          Map
        </h2>
        <Suspense fallback={<p>Loading the map.</p>}>
          <ResultMap
            key={`${result.result_id} ${props.theme}`}
            result={result}
            mapUrl={props.mapUrl}
            theme={props.theme}
            pin={props.pin}
            onPin={props.onPin}
            onRecalculate={stale ? onRecalculate : null}
          />
        </Suspense>
      </section>
      <Routes result={result} />
      <Assumptions result={result} />
      <Schedules result={result} />
      <Download resultId={result.result_id} stale={stale} />
    </div>
  );
}

function Download({ resultId, stale }: { resultId: string; stale: boolean }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState<Problem | null>(null);

  useEffect(() => {
    setMessage("");
    setProblem(null);
  }, [resultId, stale]);

  async function download() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    setMessage("Making the PDF. A site with many routes can take a while.");
    try {
      const { file, name } = await report(resultId);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      setMessage("The PDF has been downloaded.");
    } catch (error) {
      if (!(error instanceof Failure)) throw error;
      setProblem(error.problem);
      setMessage("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="download" className="card">
      <h2 id="download" tabIndex={-1}>
        Download
      </h2>
      <button
        type="button"
        className="primary"
        disabled={stale}
        aria-disabled={busy || undefined}
        aria-describedby="download-note"
        onClick={download}
      >
        Download PDF
      </button>
      <p className="hint" id="download-note">
        {stale
          ? "These results are out of date. Recalculate before downloading."
          : "The report has the map, score, routes, method and every departure time counted."}
      </p>
      <p role="status">{message}</p>
      <div role="alert">
        {problem && (
          <div className="problem">
            <p>
              <strong>Problem: {problem.message}</strong>
            </p>
            <p>{problem.next_step}</p>
          </div>
        )}
      </div>
    </section>
  );
}

function SectionLinks() {
  const [current, setCurrent] = useState<string>("score");

  useEffect(() => {
    const seen = new IntersectionObserver(
      (entries) => {
        for (const entry of entries)
          if (entry.isIntersecting) setCurrent(entry.target.getAttribute("aria-labelledby")!);
      },
      { rootMargin: "-25% 0px -70% 0px" },
    );
    for (const [id] of SECTIONS)
      seen.observe(document.querySelector(`section[aria-labelledby="${id}"]`)!);
    return () => seen.disconnect();
  }, []);

  function go(event: MouseEvent, id: string) {
    event.preventDefault(); // keeps the address bar unchanged
    const target = document.getElementById(id)!;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "start" });
  }

  return (
    <nav aria-label="Result sections">
      <ul>
        {SECTIONS.map(([id, label]) => (
          <li key={id}>
            <a
              href={`#${id}`}
              aria-current={current === id ? "true" : undefined}
              onClick={(event) => go(event, id)}
            >
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function Score({ result, heading }: Pick<Props, "result" | "heading">) {
  const { score, rules } = result;
  const next = score.next_tier;
  const needs = next
    ? [
        next.weekday_needed > 0 && plural(next.weekday_needed, "more weekday trip"),
        next.weekend_needed > 0 && plural(next.weekend_needed, "more weekend trip"),
      ].filter(Boolean)
    : [];
  return (
    <section aria-labelledby="score" className="card">
      <h2 id="score" tabIndex={-1} ref={heading} className="score">
        <span className="score-label">Score </span>
        <span className="points">{score.points}</span>{" "}
        <span>of {plural(score.max_points, "point")}</span>
      </h2>
      <p>
        {result.version_label}, {result.address}
        {result.site.pin_moved &&
          `, with the pin moved ${count(result.site.pin_moved_ft)} feet`}.{" "}
        <strong>Estimate only.</strong>
      </p>
      {result.notice && (
        <div className="problem">
          <p>
            <strong>{result.notice.message}</strong>
          </p>
          <p>{result.notice.next_step}</p>
        </div>
      )}
      <dl className="facts">
        <div>
          <dt>Weekday trips</dt>
          <dd>{count(score.weekday_trips)}</dd>
          <dd className="hint">{score.weekday}, the weekday with the fewest</dd>
        </div>
        <div>
          <dt>Weekend trips</dt>
          <dd>{count(score.weekend_trips)}</dd>
          <dd className="hint">{score.weekend_day}, the weekend day with the most</dd>
        </div>
        <div>
          <dt>Next tier</dt>
          <dd>{next ? `${next.points} points` : "None"}</dd>
          <dd className="hint">
            {next ? `Needs ${needs.join(" and ")}` : "This is the highest tier"}
          </dd>
        </div>
      </dl>
      {score.bonus_points > 0 && (
        <p>
          Includes {plural(score.bonus_points, "extra point")} because no single route supplies more
          than 60% of the required trips.
        </p>
      )}
      {score.table !== "main" && (
        <p>Scored on the table for sites served only by commuter rail or ferry.</p>
      )}
      <table className="tiers">
        <caption>Minimum trips for each tier. Both must be met.</caption>
        <thead>
          <tr>
            <th scope="col">Points</th>
            <th scope="col">Weekday</th>
            <th scope="col">Weekend</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {rules.tiers.map((tier) => (
            <tr key={tier.points} className={tier.points === score.base_points ? "earned" : ""}>
              <th scope="row">{tier.points}</th>
              <td>{tier.weekday}</td>
              <td>{tier.weekend}</td>
              <td>
                {tier.points < score.base_points
                  ? "✓ Met"
                  : tier.points === score.base_points
                    ? "✓ Your tier"
                    : "Not met"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        {sentence(rules.note)} Rules file {rules.version}.
      </p>
    </section>
  );
}

const sentence = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;

/** Tables turn into cards on small screens. The roles keep them tables for screen readers. */
function Cell({
  label,
  children,
  number,
}: {
  label: string;
  children: React.ReactNode;
  number?: boolean;
}) {
  return (
    <td role="cell" data-label={label} className={number ? "number" : undefined}>
      {children}
    </td>
  );
}

function Head({ names }: { names: string[] }) {
  return (
    <thead role="rowgroup">
      <tr role="row">
        {names.map((name) => (
          <th key={name} role="columnheader" scope="col">
            {name}
          </th>
        ))}
      </tr>
    </thead>
  );
}

function Routes({ result }: { result: Result }) {
  const { routes, excluded, score } = result;
  const weekday = `${score.weekday} trips`;
  const weekend = `${score.weekend_day} trips`;
  return (
    <section aria-labelledby="routes" className="card">
      <h2 id="routes" tabIndex={-1}>
        Routes
      </h2>
      <p>This table has the same information as the map.</p>
      {routes.length > 0 && (
        <table role="table" className="cards">
          <caption>
            {plural(routes.length, "counted route")}, one stop and one direction each
          </caption>
          <Head
            names={["Agency", "Route", "Stop", "Direction", "Walk distance", weekday, weekend]}
          />
          <tbody role="rowgroup">
            {routes.map((r) => (
              <tr role="row" key={`${r.agency} ${r.route}`}>
                <Cell label="Agency">{r.agency}</Cell>
                <th role="rowheader" scope="row" data-label="Route">
                  <span className="route">
                    <ModeIcon mode={r.mode} /> {r.route}
                  </span>
                </th>
                <Cell label="Stop">
                  {r.stop}
                  {r.walk_ends_at !== "stop" && <span className="hint"> {r.walk_ends_at}</span>}
                </Cell>
                <Cell label="Direction">{r.direction}</Cell>
                <Cell label="Walk distance" number>
                  {miles(r.walk_mi)}
                </Cell>
                <Cell label={weekday} number>
                  {count(r.weekday_trips)}
                </Cell>
                <Cell label={weekend} number>
                  {count(r.weekend_trips)}
                </Cell>
              </tr>
            ))}
          </tbody>
          <tfoot role="rowgroup">
            <tr role="row">
              <th role="rowheader" scope="row" colSpan={5}>
                Total
              </th>
              <Cell label={weekday} number>
                {count(score.weekday_trips)}
              </Cell>
              <Cell label={weekend} number>
                {count(score.weekend_trips)}
              </Cell>
            </tr>
          </tfoot>
        </table>
      )}
      {excluded.length > 0 && <ExcludedStops excluded={excluded} />}
    </section>
  );
}

function ExcludedStops({ excluded }: { excluded: Excluded[] }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Nearby stops that were not counted ({count(excluded.length)})</summary>
      {open && (
        <table role="table" className="cards">
          <caption>Stops left out, with the reason</caption>
          <Head names={["Agency", "Route", "Stop", "Walk distance", "Reason"]} />
          <tbody role="rowgroup">
            {excluded.map((e, i) => (
              <tr role="row" key={i}>
                <Cell label="Agency">{e.agency}</Cell>
                <th role="rowheader" scope="row" data-label="Route">
                  <span className="route">
                    <ModeIcon mode={e.mode} /> {e.route}
                  </span>
                </th>
                <Cell label="Stop">{e.stop}</Cell>
                <Cell label="Walk distance" number>
                  {e.walk_mi === null ? "No route" : miles(e.walk_mi)}
                </Cell>
                <Cell label="Reason">{e.reason}</Cell>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </details>
  );
}

function Assumptions({ result }: { result: Result }) {
  return (
    <section aria-labelledby="assumptions" className="card">
      <h2 id="assumptions" tabIndex={-1}>
        Assumptions, warnings and data dates
      </h2>
      {result.warnings.length > 0 && (
        <>
          <h3>Warnings</h3>
          <ul>
            {result.warnings.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </>
      )}
      <h3>Assumptions</h3>
      <ul>
        {result.assumptions.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
      <h3>Data dates</h3>
      <table role="table" className="cards">
        <caption>Where the data comes from and how current it is</caption>
        <Head names={["Source", "Downloaded", "Week counted", "Schedule ends", "Published"]} />
        <tbody role="rowgroup">
          {result.data.map((d) => (
            <tr role="row" key={d.name}>
              <th role="rowheader" scope="row" data-label="Source">
                {d.name}
              </th>
              <Cell label="Downloaded">{day(d.downloaded)}</Cell>
              <Cell label="Week counted">{d.week_of ? day(d.week_of) : "Not a schedule"}</Cell>
              <Cell label="Schedule ends">{d.covers_to ? day(d.covers_to) : "Not a schedule"}</Cell>
              <Cell label="Published">{d.published ? anyDate(d.published) : "Not stated"}</Cell>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Schedules({ result }: { result: Result }) {
  return (
    <section aria-labelledby="schedules" className="card">
      <h2 id="schedules" tabIndex={-1}>
        Schedules
      </h2>
      <p>Every departure that was counted. Open a route to see its times.</p>
      {result.routes.map((route) => (
        <Schedule key={`${route.agency} ${route.route}`} route={route} result={result} />
      ))}
    </section>
  );
}

function Schedule({ route, result }: { route: Route; result: Result }) {
  const [open, setOpen] = useState(false);
  const week = result.data.find((d) => d.name === route.agency)?.week_of;
  const { weekday, weekend_day } = result.score;
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <ModeIcon mode={route.mode} /> <strong>{route.route}</strong> from {route.stop} toward{" "}
        {route.direction}
      </summary>
      {open && (
        <div className="grids">
          <Grid name={weekday} week={week} departures={route.weekday_departures} />
          <Grid name={weekend_day} week={week} departures={route.weekend_departures} />
        </div>
      )}
    </details>
  );
}

function Grid(props: { name: string; week: string | undefined; departures: number[] }) {
  const { name, week, departures } = props;
  const title = `${name}${week ? `, ${dateInWeek(week, name)}` : ""}`;
  if (!departures.length) return <p>{title}: no service.</p>;
  return (
    <table className="grid">
      <caption>
        {title}: {plural(departures.length, "trip")}
      </caption>
      <thead>
        <tr>
          <th scope="col">Hour</th>
          <th scope="col">Minutes past the hour</th>
        </tr>
      </thead>
      <tbody>
        {byHour(departures).map(({ hour, minutes }) => (
          <tr key={hour}>
            <th scope="row">{hour}</th>
            <td>{minutes.join(" ")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
