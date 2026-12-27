import {
  addProtocol,
  LngLatBounds,
  Map as LibreMap,
  Marker,
  NavigationControl,
  Popup,
  ScaleControl,
  setWorkerUrl,
  type StyleSpecification,
} from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import "maplibre-gl/dist/maplibre-gl.css";
import { Protocol } from "pmtiles";
import { useEffect, useRef, useState } from "react";
import type { Point, Result } from "./api";
import { miles } from "./format";
import { ModeIcon, MODES } from "./ModeIcon";
import { backgroundLayers, COLORS } from "./mapStyle";
import type { Theme } from "./theme";

setWorkerUrl(workerUrl);
addProtocol("pmtiles", new Protocol().tile);

const NUDGE_FT = 25;
const FT_PER_DEG = 364_567; // one degree of latitude
const MOVES = { north: [1, 0], south: [-1, 0], west: [0, -1], east: [0, 1] } as const;
type Move = keyof typeof MOVES;
const ARROWS: Record<string, Move> = {
  ArrowUp: "north",
  ArrowDown: "south",
  ArrowLeft: "west",
  ArrowRight: "east",
};

type Props = {
  result: Result;
  mapUrl: string | null;
  theme: Theme;
  pin: Point | null;
  onPin: (pin: Point | null) => void;
  confirmed: boolean;
  onConfirm: (confirmed: boolean) => void;
  onRecalculate: (() => void) | null;
};

type Stop = Point & { name: string; mode: string; counted: boolean; lines: string[] };

/** One mark per place. A stop that counts for any route is drawn as counted. */
function stopsOf(result: Result): Stop[] {
  const stops = new Map<string, Stop>();
  const at = (p: Point & { stop: string; mode: string }) => {
    const key = `${p.lat},${p.lon}`;
    const known = stops.get(key) ?? {
      lat: p.lat,
      lon: p.lon,
      name: p.stop,
      mode: p.mode,
      counted: false,
      lines: [],
    };
    stops.set(key, known);
    return known;
  };
  for (const r of result.routes) {
    const stop = at(r);
    stop.counted = true;
    stop.lines.push(`${r.route}: counted, ${miles(r.walk_mi)} walk`);
  }
  for (const e of result.excluded) at(e).lines.push(`${e.route}: not counted, ${e.reason}`);
  return [...stops.values()];
}

const points = (stops: Stop[]): GeoJSON.FeatureCollection => ({
  type: "FeatureCollection",
  features: stops.map((s) => ({
    type: "Feature",
    geometry: { type: "Point", coordinates: [s.lon, s.lat] },
    properties: { name: s.name, mode: s.mode, lines: s.lines.join("\n") },
  })),
});

/** Counted stops are large filled circles. Others are small hollow squares. */
function drawMark(mode: string, counted: boolean, theme: Theme): ImageData {
  const c = COLORS[theme];
  const size = counted ? 56 : 36;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d")!;
  g.beginPath();
  if (counted) g.arc(size / 2, size / 2, size / 2 - 3, 0, 2 * Math.PI);
  else g.rect(2, 2, size - 4, size - 4);
  g.fillStyle = counted ? c.accent : c.plain;
  g.fill();
  g.lineWidth = counted ? 5 : 3;
  g.strokeStyle = counted ? c.plain : c.muted;
  g.stroke();
  const icon = counted ? 32 : 24;
  g.translate((size - icon) / 2, (size - icon) / 2);
  g.scale(icon / 24, icon / 24);
  g.fillStyle = counted ? c.plain : c.muted;
  g.fill(new Path2D(MODES[mode]!.icon), "evenodd");
  return g.getImageData(0, 0, size, size);
}

function styleFor(result: Result, theme: Theme, mapUrl: string | null, stops: Stop[]) {
  const c = COLORS[theme];
  const sources: StyleSpecification["sources"] = {
    areas: {
      type: "geojson",
      attribution:
        '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
      data: {
        type: "FeatureCollection",
        features: result.areas.map((a) => ({
          type: "Feature",
          geometry: a.shape,
          properties: { miles: a.miles },
        })),
      },
    },
    walks: {
      type: "geojson",
      data: {
        type: "FeatureCollection",
        features: result.routes.map((r) => ({
          type: "Feature",
          geometry: { type: "LineString", coordinates: r.path.map(([lat, lon]) => [lon, lat]) },
          properties: {},
        })),
      },
    },
    counted: { type: "geojson", data: points(stops.filter((s) => s.counted)) },
    excluded: { type: "geojson", data: points(stops.filter((s) => !s.counted)) },
  };
  if (mapUrl) {
    sources.streets = {
      type: "vector",
      tiles: [`pmtiles://${location.origin}${mapUrl}/{z}/{x}/{y}`],
      bounds: [-74.359, 40.479, -73.671, 40.96],
      minzoom: 0,
      maxzoom: 14,
    };
  }
  const near = Math.min(...result.areas.map((a) => a.miles));
  return {
    version: 8,
    sources,
    layers: [
      { id: "ground", type: "background", paint: { "background-color": c.land } },
      ...(mapUrl ? backgroundLayers(theme) : []),
      {
        id: "area",
        type: "fill",
        source: "areas",
        paint: { "fill-color": c.accent, "fill-opacity": theme === "dark" ? 0.1 : 0.09 },
      },
      {
        id: "area-near",
        type: "line",
        source: "areas",
        filter: ["==", ["get", "miles"], near],
        paint: { "line-color": c.accent, "line-width": 2 },
      },
      {
        id: "area-far",
        type: "line",
        source: "areas",
        filter: ["!=", ["get", "miles"], near],
        paint: { "line-color": c.accent, "line-width": 2, "line-dasharray": [3, 2] },
      },
      {
        id: "walk-edge",
        type: "line",
        source: "walks",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": c.plain, "line-width": 7 },
      },
      {
        id: "walk",
        type: "line",
        source: "walks",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": c.ink, "line-width": 3 },
      },
      {
        id: "excluded",
        type: "symbol",
        source: "excluded",
        layout: {
          "icon-image": ["concat", "excluded ", ["get", "mode"]],
          "icon-allow-overlap": true,
        },
      },
      {
        id: "counted",
        type: "symbol",
        source: "counted",
        layout: {
          "icon-image": ["concat", "counted ", ["get", "mode"]],
          "icon-allow-overlap": true,
        },
      },
    ],
  } satisfies StyleSpecification;
}

function pinElement(): HTMLElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "site-pin";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 32 40");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", "M16 1A14 14 0 0 0 2 15c0 10 14 24 14 24s14-14 14-24A14 14 0 0 0 16 1z");
  const dot = document.createElementNS(svg.namespaceURI, "circle");
  dot.setAttribute("cx", "16");
  dot.setAttribute("cy", "15");
  dot.setAttribute("r", "5");
  svg.append(path, dot);
  button.append(svg);
  return button;
}

function popupFor(name: string, lines: string): HTMLElement {
  const box = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = name;
  const list = document.createElement("ul");
  for (const line of lines.split("\n")) {
    const item = document.createElement("li");
    item.textContent = line;
    list.append(item);
  }
  box.append(title, list);
  return box;
}

export default function ResultMap(props: Props) {
  const { result, mapUrl, theme, pin, onPin, confirmed, onConfirm, onRecalculate } = props;
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<LibreMap>(null);
  const marker = useRef<Marker>(null);
  const [failed, setFailed] = useState(false);
  const [showExcluded, setShowExcluded] = useState(true);
  const [said, setSaid] = useState("");
  const here = pin ?? { lat: result.site.address_lat, lon: result.site.address_lon };
  const now = useRef({ here, onPin });
  now.current = { here, onPin };

  function place(next: Point) {
    now.current.onPin({ lat: round(next.lat), lon: round(next.lon) });
  }

  function nudge(move: Move) {
    const { lat, lon } = now.current.here;
    const [up, right] = MOVES[move];
    const step = NUDGE_FT / FT_PER_DEG;
    place({
      lat: lat + up * step,
      lon: lon + (right * step) / Math.cos((lat * Math.PI) / 180),
    });
    setSaid(`Pin moved ${NUDGE_FT} feet ${move}.`);
  }

  useEffect(() => {
    const stops = stopsOf(result);
    let made: LibreMap;
    try {
      made = new LibreMap({
        container: box.current!,
        style: styleFor(result, theme, mapUrl, stops),
        center: [result.site.lon, result.site.lat],
        zoom: 14.5,
        minZoom: 9,
        maxZoom: 19,
        cooperativeGestures: true, // the page still scrolls when a finger or wheel is over the map
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        attributionControl: { compact: false },
        locale: { "Map.Title": "Map of the site, walking areas and stops" },
      });
    } catch {
      setFailed(true);
      return;
    }
    map.current = made;
    made.touchZoomRotate.disableRotation();
    made.keyboard.disableRotation();
    made.addControl(new NavigationControl({ showCompass: false }));
    made.addControl(new ScaleControl({ unit: "imperial" }));
    for (const mode of new Set(stops.map((s) => s.mode))) {
      made.addImage(`counted ${mode}`, drawMark(mode, true, theme), { pixelRatio: 2 });
      made.addImage(`excluded ${mode}`, drawMark(mode, false, theme), { pixelRatio: 2 });
    }

    const bounds = new LngLatBounds();
    const near = result.areas[result.areas.length - 1];
    if (near && near.shape.type === "Polygon")
      for (const [lon, lat] of near.shape.coordinates[0]!) bounds.extend([lon!, lat!]);
    for (const s of stops) if (s.counted) bounds.extend([s.lon, s.lat]);
    bounds.extend([result.site.lon, result.site.lat]);
    made.fitBounds(bounds, { padding: 36, maxZoom: 17, animate: false });

    for (const id of ["counted", "excluded"]) {
      made.on("click", id, (event) => {
        const { name, lines } = event.features![0]!.properties as { name: string; lines: string };
        new Popup({ maxWidth: "280px" })
          .setLngLat(event.lngLat)
          .setDOMContent(popupFor(name, lines))
          .addTo(made);
      });
      made.on("mouseenter", id, () => (made.getCanvas().style.cursor = "pointer"));
      made.on("mouseleave", id, () => (made.getCanvas().style.cursor = ""));
    }

    const element = pinElement();
    marker.current = new Marker({ element, draggable: true, anchor: "bottom" })
      .setLngLat([now.current.here.lon, now.current.here.lat])
      .addTo(made);
    element.setAttribute("aria-label", "Building entrance pin. Drag it, or use the arrow keys.");
    marker.current.on("dragend", () => {
      const { lat, lng } = marker.current!.getLngLat();
      place({ lat, lon: lng });
      setSaid("Pin moved.");
    });
    element.addEventListener("keydown", (event) => {
      const move = ARROWS[event.key];
      if (!move) return;
      event.preventDefault();
      event.stopPropagation(); // or the map would pan as well
      nudge(move);
    });
    return () => made.remove();
    // The parent remounts this component for a new result or theme.
  }, []);

  useEffect(() => {
    marker.current?.setLngLat([here.lon, here.lat]);
  }, [here.lat, here.lon]);

  function toggleExcluded(show: boolean) {
    setShowExcluded(show);
    map.current?.setLayoutProperty("excluded", "visibility", show ? "visible" : "none");
  }

  const [far, near] = result.areas;
  return (
    <>
      {failed ? (
        <p className="problem">
          The map can't be drawn in this browser. The Routes table below has the same information.
        </p>
      ) : (
        <div className="map" ref={box} />
      )}
      {!mapUrl && <p className="hint">The street background is not loaded on this server.</p>}
      <div className="legend">
        <ul aria-label="Map legend">
          <li>
            <svg viewBox="0 0 32 40" className="key-pin">
              <path d="M16 1A14 14 0 0 0 2 15c0 10 14 24 14 24s14-14 14-24A14 14 0 0 0 16 1z" />
              <circle cx="16" cy="15" r="5" />
            </svg>
            Site, where walks start
          </li>
          <li>
            <svg viewBox="0 0 22 22" className="key-counted">
              <circle cx="11" cy="11" r="9.5" />
            </svg>
            Counted stop, filled circle
          </li>
          <li>
            <svg viewBox="0 0 22 22" className="key-excluded">
              <rect x="4" y="4" width="14" height="14" />
            </svg>
            Stop not counted, hollow square
          </li>
          <li>
            <svg viewBox="0 0 32 12" className="key-walk">
              <path d="M2 6h28" />
            </svg>
            Walking path
          </li>
          {near && (
            <li>
              <svg viewBox="0 0 32 18" className="key-area">
                <rect x="1.5" y="1.5" width="29" height="15" />
              </svg>
              {near.miles} mile walk: {near.modes.map(mode).join(", ")}
            </li>
          )}
          {far && (
            <li>
              <svg viewBox="0 0 32 18" className="key-area far">
                <rect x="1.5" y="1.5" width="29" height="15" />
              </svg>
              {far.miles} mile walk: {far.modes.map(mode).join(", ")}
            </li>
          )}
        </ul>
        <ul aria-label="Transport types">
          {[...new Set([...result.routes, ...result.excluded].map((r) => r.mode))].map((id) => (
            <li key={id}>
              <ModeIcon mode={id} named={false} /> {MODES[id]!.label}
            </li>
          ))}
        </ul>
        <label className="check">
          <input
            type="checkbox"
            checked={showExcluded}
            onChange={(event) => toggleExcluded(event.target.checked)}
          />
          Show stops that were not counted
        </label>
      </div>

      <fieldset className="move-pin">
        <legend>Move the pin to the building entrance</legend>
        <p className="hint">Drag the pin on the map, or move it {NUDGE_FT} feet at a time.</p>
        <div className="buttons">
          {(Object.keys(MOVES) as Move[]).map((move) => (
            <button key={move} type="button" onClick={() => nudge(move)}>
              {move[0]!.toUpperCase() + move.slice(1)}
            </button>
          ))}
          <button
            type="button"
            aria-disabled={!pin || undefined}
            onClick={() => {
              if (!pin) return;
              onPin(null);
              setSaid("Pin is back at the address.");
            }}
          >
            Reset
          </button>
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(event) => {
              onConfirm(event.target.checked);
              setSaid("");
            }}
          />
          The pin is at a functional entrance of the building
        </label>
        <p role="status">
          {said} {said && onRecalculate && "Recalculate to update the results."}
        </p>
        {onRecalculate && (
          <button type="button" className="primary" onClick={onRecalculate}>
            Recalculate from the pin
          </button>
        )}
      </fieldset>
    </>
  );
}

const round = (n: number) => Math.round(n * 1e6) / 1e6;
const mode = (id: string) =>
  id === "rapid_rail" ? MODES[id]!.label : MODES[id]!.label.toLowerCase();
