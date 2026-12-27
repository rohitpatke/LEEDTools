import { useEffect, useRef, useState, type FormEvent } from "react";
import { AddressField } from "./AddressField";
import {
  calculate,
  Failure,
  getConfig,
  type Config,
  type Point,
  type Problem,
  type Request,
  type Result,
  type Step,
  type VersionId,
} from "./api";
import { Results } from "./Results";
import { useTheme } from "./theme";

const STEPS: [Step, string][] = [
  ["locating", "Locating the address"],
  ["finding_stops", "Finding stops within walking distance"],
  ["counting_trips", "Counting trips"],
  ["scoring", "Scoring"],
];
// Problems with the address itself, as opposed to the service.
const ADDRESS_PROBLEMS = ["address_not_found", "several_matches", "outside_nyc"];

const same = (a: Request | null, b: Request | null) => JSON.stringify(a) === JSON.stringify(b);

export function App() {
  const [config, setConfig] = useState<Config | null>(null);
  const [text, setText] = useState("");
  const [placeId, setPlaceId] = useState<string | null>(null);
  const [version, setVersion] = useState<VersionId | null>(null);
  const [pin, setPin] = useState<Point | null>(null);
  const [more, setMore] = useState<Point[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [checked, setChecked] = useState(false);
  const [step, setStep] = useState<Step | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [done, setDone] = useState<{ request: Request; result: Result } | null>(null);
  const [theme, toggleTheme] = useTheme();
  const scoreHeading = useRef<HTMLHeadingElement>(null);
  const problemBox = useRef<HTMLDivElement>(null);
  const running = step !== null;

  function loadConfig() {
    setProblem(null);
    getConfig().then(setConfig, (error: Failure) => setProblem(error.problem));
  }
  useEffect(loadConfig, []);

  const typed = text.trim();
  const request: Request | null =
    version && typed.length >= 3
      ? {
          version,
          ...(placeId ? { place_id: placeId } : { address: typed }),
          ...(pin ? { pin } : {}),
          ...(more.length ? { more_entrances: more } : {}),
          ...(confirmed ? { entrance_confirmed: true as const } : {}),
          ...(checked ? { coverage_checked: true as const } : {}),
        }
      : null;
  const stale = done !== null && !same(done.request, request);

  // Runs after the new results are on the page, and only for new results.
  const resultId = done?.result.result_id;
  useEffect(() => {
    if (!resultId) return;
    scoreHeading.current?.focus({ preventScroll: true });
    scoreHeading.current?.scrollIntoView({ block: "start" });
  }, [resultId]);

  useEffect(() => {
    if (problem) problemBox.current?.scrollIntoView({ block: "nearest" });
  }, [problem]);

  async function run(next: Request) {
    if (running) return;
    setProblem(null);
    setStep("locating");
    try {
      setDone({ request: next, result: await calculate(next, setStep) });
    } catch (error) {
      if (!(error instanceof Failure)) throw error;
      setProblem(error.problem);
    } finally {
      setStep(null);
    }
  }

  /** What a person confirmed is only good for the entrances it was given for. */
  function moveEntrances(first: Point | null, others: Point[]) {
    setPin(first);
    setMore(others);
    setConfirmed(false);
    setChecked(false);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (request) run(request);
  }

  function usePlace(place: { place_id: string; label: string }) {
    setText(place.label);
    setPlaceId(place.place_id);
    moveEntrances(null, []);
    setProblem(null);
  }

  function chooseMatch(place: { place_id: string; label: string }) {
    usePlace(place);
    if (version) run({ version, place_id: place.place_id });
  }

  return (
    <>
      <a className="skip" href="#address">
        Skip to the address form
      </a>
      <header className="page-head">
        <div>
          <h1>NYC Transit Points Estimator</h1>
          <p>Estimates LEED BD+C New Construction transit points for a New York City address.</p>
          <p className="affiliation">
            For education and demonstration only, not for commercial use. Not affiliated with USGBC.
            Estimate only.
          </p>
        </div>
        <button type="button" className="quiet" onClick={toggleTheme}>
          Use {theme === "dark" ? "light" : "dark"} theme
        </button>
      </header>

      <main>
        <form className="card" onSubmit={submit} aria-label="Address and LEED version">
          <AddressField
            text={text}
            chosen={placeId !== null}
            invalid={problem !== null && ADDRESS_PROBLEMS.includes(problem.code)}
            onType={(next) => {
              setText(next);
              setPlaceId(null);
              moveEntrances(null, []);
            }}
            onChoose={usePlace}
          />
          <fieldset>
            <legend>LEED version</legend>
            <div className="versions">
              {config?.versions.map((v) => (
                <label key={v.id} className="version">
                  <input
                    type="radio"
                    name="version"
                    value={v.id}
                    required
                    checked={version === v.id}
                    onChange={() => setVersion(v.id)}
                  />
                  <span>
                    <strong>{v.label}</strong>{" "}
                    <span className="hint">
                      Up to {v.max_points} points
                      {v.credit_max_points > v.max_points &&
                        ` for public transit, of the credit's ${v.credit_max_points}`}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
          <button
            type="submit"
            className="primary"
            disabled={!request}
            aria-disabled={running || undefined}
            aria-describedby="calculate-hint"
          >
            {running ? "Calculating" : "Calculate"}
          </button>
          <p className="hint" id="calculate-hint">
            {request ? "" : "Enter an address and choose a LEED version to continue."}
          </p>

          {step && <Progress step={step} />}
          <div role="alert" ref={problemBox}>
            {problem && (
              <div className="problem" id="problem">
                <p>
                  <strong>Problem: {problem.message}</strong>
                </p>
                <p>{problem.next_step}</p>
                {problem.matches && (
                  <ul className="matches">
                    {problem.matches.map((match) => (
                      <li key={match.place_id}>
                        <button type="button" onClick={() => chooseMatch(match)}>
                          {match.label}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {!config && (
                  <button type="button" onClick={loadConfig}>
                    Try again
                  </button>
                )}
              </div>
            )}
          </div>
          <p className="sr-only" role="status">
            {step
              ? `${STEPS.find(([id]) => id === step)![1]}.`
              : done && !stale && !problem
                ? "Results are ready."
                : ""}
          </p>
        </form>

        {done && (
          <Results
            result={done.result}
            mapUrl={config?.map ?? null}
            theme={theme}
            stale={stale}
            running={running}
            pin={pin}
            more={more}
            maxEntrances={config?.max_entrances ?? 1}
            onEntrances={moveEntrances}
            confirmed={confirmed}
            onConfirm={setConfirmed}
            checked={checked}
            onCheck={setChecked}
            onRecalculate={request ? () => run(request) : null}
            heading={scoreHeading}
          />
        )}
      </main>

      <footer>
        <p>
          Map and walking data ©{" "}
          <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>, prepared
          by <a href="https://extract.bbbike.org">BBBike</a>. Schedules from the MTA, NYC Ferry, NYC
          DOT, PATH, NICE, NY Waterway and Roosevelt Island Operating Corporation. Subway entrances
          from data.ny.gov. Address search by NYC GeoSearch.
        </p>
        <p>
          Your address goes to NYC GeoSearch to find it on the map and is not saved in our logs. No
          accounts, cookies or tracking. The{" "}
          <a href="https://github.com/rohitpatke/LEEDTools">source code</a> is available for
          noncommercial use under the PolyForm Noncommercial License 1.0.0. Each schedule also has
          its own terms, listed with the results.
        </p>
      </footer>
    </>
  );
}

function Progress({ step }: { step: Step }) {
  const now = STEPS.findIndex(([id]) => id === step);
  return (
    <ol className="progress" aria-label="Progress">
      {STEPS.map(([id, label], i) => (
        <li key={id} className={i < now ? "past" : i === now ? "now" : ""}>
          <span aria-hidden="true">{i < now ? "✓" : i === now ? "●" : "○"}</span> {label}
          <span className="hint">{i < now ? " done" : i === now ? " in progress" : ""}</span>
        </li>
      ))}
    </ol>
  );
}
