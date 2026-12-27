import {
  Fragment,
  lazy,
  Suspense,
  useEffect,
  useState,
  type MouseEvent,
  type RefObject,
} from "react";
import { Failure, report } from "./api";
import type { ByDay, Excluded, Point, Problem, Result, Route } from "./api";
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
  more: Point[];
  maxEntrances: number;
  onEntrances: (first: Point | null, others: Point[]) => void;
  confirmed: boolean;
  onConfirm: (confirmed: boolean) => void;
  checked: boolean;
  onCheck: (checked: boolean) => void;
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
              <strong>Out of date.</strong> Something you entered changed after these results.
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
            more={props.more}
            maxEntrances={props.maxEntrances}
            onEntrances={props.onEntrances}
            confirmed={props.confirmed}
            onConfirm={props.onConfirm}
            onRecalculate={stale ? onRecalculate : null}
          />
        </Suspense>
      </section>
      <Routes result={result}>
        <CoverageCheck
          result={result}
          checked={props.checked}
          onCheck={props.onCheck}
          onRecalculate={stale ? onRecalculate : null}
        />
      </Routes>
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
        {result.site.pin_moved && `, with the pin moved ${count(result.site.pin_moved_ft)} feet`}
        {result.site.entrances.length > 1 &&
          `, measured from ${result.site.entrances.length} entrances`}
        . <strong>Estimate only.</strong> {result.scope}
      </p>
      <p>
        <strong>{result.standing}</strong> The Assumptions section lists them.
      </p>
      <div className={result.completeness.status === "known_missing_service" ? "problem" : "note"}>
        <p>
          <strong>{result.completeness.label}.</strong> {result.completeness.summary}
        </p>
        {result.completeness.effect && <p>{result.completeness.effect}</p>}
      </div>
      {!result.site.entrance_confirmed && (
        <div className="problem">
          <p>
            <strong>Entrance not confirmed.</strong> Walks start at the pin. In the Map section,
            move it to a functional entrance, add any others, tick the box and recalculate.
          </p>
        </div>
      )}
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
          <dd className="hint">
            {score.weekend_days.length === 1 && `${score.weekend_label}, `}
            {score.weekend_note}
          </dd>
        </div>
        <div>
          <dt>Next tier</dt>
          <dd>{next ? `${next.points} points` : "None"}</dd>
          <dd className="hint">
            {next ? `Needs ${needs.join(" and ")}` : "This is the highest tier"}
          </dd>
        </div>
      </dl>
      {score.extra_point && <p>{score.extra_point}</p>}
      {result.zero_day && (
        <div className={result.zero_day.changes_points ? "problem" : "note"}>
          <p>
            <strong>
              {result.zero_day.changes_points
                ? "Score depends on an interpretation."
                : "Interpretation, same score."}
            </strong>{" "}
            {result.zero_day.text}
          </p>
        </div>
      )}
      <Choices result={result} />
      {result.classifications.map((c) => (
        <div key={c.service} className={c.changes_points ? "problem" : "note"}>
          <p>
            <strong>
              {c.changes_points ? "Score depends on a judgment." : "Judgment, same score."}
            </strong>{" "}
            {c.text}
          </p>
        </div>
      ))}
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
      <p>
        For comparison, counting only trips that riders can board gives{" "}
        {plural(result.boarding_only.points, "point")}, with{" "}
        {count(result.boarding_only.weekday_trips)} weekday and{" "}
        {count(result.boarding_only.weekend_trips)} weekend trips.
      </p>
      <p className="hint">
        {sentence(rules.note)} Rules file {rules.version}.
      </p>
    </section>
  );
}

/** What other stops and directions would give, since LEED leaves the pick to the project team. */
function Choices({ result }: { result: Result }) {
  const { summary, every_combination, lowest, best } = result.choices;
  const others = [
    { title: "Highest", ...best },
    { title: "Lowest", ...lowest },
  ].filter((o) => o.changes.length > 0);
  return (
    <>
      <p>
        <strong>Other stops and directions.</strong> {summary}
      </p>
      {others.map((o) => (
        <details key={o.title}>
          <summary>
            {o.title} score{every_combination ? "" : " the search found"}:{" "}
            {plural(o.points, "point")}
          </summary>
          <p>
            {count(o.weekday_trips)} weekday and {count(o.weekend_trips)} weekend trips
            {o.bonus_points > 0 && ", with the extra point for route diversity"}. The other routes
            stay as counted, and these change:
          </p>
          <ul>
            {o.changes.map((c) => (
              <li key={`${c.agency} ${c.route}`}>
                {c.route} from {c.stop} toward {c.direction}
                {c.walk_mi !== null && `, ${miles(c.walk_mi)} walk`}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </>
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

/** Only a person can say that the list of services is complete. */
function CoverageCheck({
  result,
  checked,
  onCheck,
  onRecalculate,
}: Pick<Props, "result" | "checked" | "onCheck" | "onRecalculate">) {
  const missing = result.completeness.status === "known_missing_service";
  return (
    <fieldset className="move-pin">
      <legend>Check that no service is missing</legend>
      <p className="hint">
        Compare the counted and not counted stops above with the transit maps and signs around the
        site. {missing && "This result stays incomplete, because a known service is not loaded."}
      </p>
      <label className="check">
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => onCheck(event.target.checked)}
        />
        I compared nearby transit with local transit maps, and found nothing else missing
      </label>
      {onRecalculate && (
        <button type="button" className="primary" onClick={onRecalculate}>
          Recalculate with this answer
        </button>
      )}
    </fieldset>
  );
}

function Routes({ result, children }: { result: Result; children: React.ReactNode }) {
  const { routes, excluded, score } = result;
  const weekday = `${score.weekday} trips`;
  const weekend = `${score.weekend_label} trips`;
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
                  {result.site.entrances.length > 1 && (
                    <span className="hint"> from entrance {r.entrance}</span>
                  )}
                  {r.checks.length > 0 && (
                    <span className="hint">
                      {" "}
                      <strong>Check on site.</strong> {r.checks.join(" ")}
                    </span>
                  )}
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
      {routes.length > 0 && <Ledger routes={routes} />}
      {excluded.length > 0 && <ExcludedStops excluded={excluded} />}
      {children}
    </section>
  );
}

const percent = (share: number) => `${(share * 100).toFixed(1)}%`;

/** How each route's trips were counted, so the totals can be checked by hand. */
function Ledger({ routes }: { routes: Route[] }) {
  const [open, setOpen] = useState(false);
  const days = Object.keys(routes[0]!.by_day);
  const cells = (trips: ByDay) =>
    days.map((name) => (
      <Cell key={name} label={name} number>
        {count(trips[name]!)}
      </Cell>
    ));
  const shares = (values: string[]) =>
    ["Weekday share", "Weekend share"].map((label, i) => (
      <Cell key={label} label={label} number>
        {values[i]}
      </Cell>
    ));
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Trips by route, day and direction</summary>
      {open && (
        <table role="table" className="cards ledger">
          <caption>
            The counted direction is the one used in the totals. Shares are of all counted trips at
            the site.
          </caption>
          <Head
            names={[
              "Route",
              "Direction",
              ...days.map((name) => name.slice(0, 3)),
              "Weekday share",
              "Weekend share",
            ]}
          />
          <tbody role="rowgroup">
            {routes.map((r) => (
              <Fragment key={`${r.agency} ${r.route}`}>
                <tr role="row">
                  <LedgerRoute route={r} />
                  <Cell label="Direction">{r.direction}, counted</Cell>
                  {cells(r.by_day)}
                  {shares([percent(r.share.weekday), percent(r.share.weekend)])}
                </tr>
                {Object.values(r.drop_off_only).some(Boolean) && (
                  <tr role="row">
                    <LedgerRoute route={r} />
                    <Cell label="Direction">{r.direction}, of those drop-off only</Cell>
                    {cells(r.drop_off_only)}
                    {shares(["", ""])}
                  </tr>
                )}
                {r.other_direction && (
                  <tr role="row">
                    <LedgerRoute route={r} />
                    <Cell label="Direction">{r.other_direction.direction}, not counted</Cell>
                    {cells(r.other_direction.by_day)}
                    {shares(["", ""])}
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </details>
  );
}

function LedgerRoute({ route }: { route: Route }) {
  return (
    <th role="rowheader" scope="row" data-label="Route">
      <span className="route">
        <ModeIcon mode={route.mode} /> {route.route}
      </span>
    </th>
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
      <h3>Before using this in a LEED submission</h3>
      <p>{result.standing}</p>
      <ul>
        {result.checklist.map(({ done, text }) => (
          <li key={text}>
            <strong>{done ? "Done:" : "To do:"}</strong> {text}
          </li>
        ))}
      </ul>
      <h3>Not evaluated</h3>
      <ul>
        {result.not_evaluated.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
      <h3>USGBC sources</h3>
      <p>
        This project's author could not open USGBC's documents directly, so its rules come from
        published copies and guides. Compare them with these sources and the addenda that govern
        your project.
      </p>
      <ul>
        {result.rules.references.map(({ title, url }) => (
          <li key={title}>{url ? <a href={url}>{title}</a> : title}</li>
        ))}
      </ul>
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
      <details>
        <summary>Schedule files used, and their terms</summary>
        <p>
          The SHA-256 code identifies the exact file, so the same data can be found again. Each
          source's terms apply to its data.
        </p>
        <ul className="files">
          {result.data
            .filter((d) => d.sha256)
            .map((d) => (
              <li key={d.name}>
                {d.name}: {d.url}
                <br />
                SHA-256 {d.sha256}
                {d.terms && (
                  <>
                    <br />
                    {d.terms.url ? <a href={d.terms.url}>Terms</a> : "Terms"} ({d.terms.version},
                    read {day(d.terms.reviewed)}):{" "}
                    {!d.terms.confirmed && <strong>Permission not confirmed. </strong>}
                    {d.terms.summary}
                  </>
                )}
              </li>
            ))}
        </ul>
      </details>
    </section>
  );
}

function Schedules({ result }: { result: Result }) {
  return (
    <section aria-labelledby="schedules" className="card">
      <h2 id="schedules" tabIndex={-1}>
        Schedules
      </h2>
      <p>Every trip that was counted. Open a route to see its times.</p>
      {result.routes.map((route) => (
        <Schedule key={`${route.agency} ${route.route}`} route={route} result={result} />
      ))}
    </section>
  );
}

function Schedule({ route, result }: { route: Route; result: Result }) {
  const [open, setOpen] = useState(false);
  const week = result.data.find((d) => d.name === route.agency)?.week_of;
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <ModeIcon mode={route.mode} /> <strong>{route.route}</strong> from {route.stop} toward{" "}
        {route.direction}
      </summary>
      {open && (
        <div className="grids">
          {route.schedules.map(({ day: name, departures }) => (
            <Grid key={name} name={name} week={week} departures={departures} />
          ))}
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
