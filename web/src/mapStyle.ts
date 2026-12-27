import type { ExpressionSpecification, LayerSpecification } from "maplibre-gl";
import type { Theme } from "./theme";

export const COLORS = {
  light: {
    land: "#f4f3ef", park: "#dfe9d5", water: "#c3d9e6", building: "#e6e3dc", street: "#ffffff",
    casing: "#d6d2c9", path: "#cfcabf", rail: "#a9a59c", text: "#4a4a45", halo: "#f8f7f4",
    accent: "#0b5c8a", ink: "#1c1f22", plain: "#ffffff", muted: "#5c5f63",
  },
  dark: {
    land: "#1b1e21", park: "#1f2a22", water: "#14242f", building: "#25292d", street: "#3a3f45",
    casing: "#15181a", path: "#33383d", rail: "#5c6268", text: "#c3c7cb", halo: "#16181b",
    accent: "#7cc4ee", ink: "#f0f2f4", plain: "#1b1e21", muted: "#b0b5ba",
  },
} as const satisfies Record<Theme, Record<string, string>>; // prettier-ignore

const FONT = ["system-ui", "sans-serif"];
const kind = (...kinds: string[]): ExpressionSpecification =>
  ["match", ["get", "kind"], kinds, true, false] as unknown as ExpressionSpecification;
const width = (z11: number, z14: number, z18: number): ExpressionSpecification => [
  "interpolate",
  ["exponential", 1.5],
  ["zoom"],
  11,
  z11,
  14,
  z14,
  18,
  z18,
];

const MAJOR = ["motorway", "trunk", "primary", "secondary", "tertiary"];
const MINOR = ["unclassified", "residential", "living_street", "busway", "pedestrian", "service"];

/** A quiet street map for tiles in the Shortbread schema. Text uses the device's own fonts. */
export function backgroundLayers(theme: Theme): LayerSpecification[] {
  const c = COLORS[theme];
  const base = (id: string, layer: string) => ({ id, source: "streets", "source-layer": layer });
  const label = { "text-color": c.text, "text-halo-color": c.halo, "text-halo-width": 1.5 };
  return [
    {
      ...base("park", "land"),
      type: "fill",
      filter: kind("park", "forest", "grass", "meadow", "garden", "golf_course", "cemetery",
        "recreation_ground", "village_green", "scrub", "grassland", "wood"), // prettier-ignore
      paint: { "fill-color": c.park },
    },
    { ...base("ocean", "ocean"), type: "fill", paint: { "fill-color": c.water } },
    { ...base("water", "water_polygons"), type: "fill", paint: { "fill-color": c.water } },
    { ...base("pier", "pier_polygons"), type: "fill", paint: { "fill-color": c.land } },
    { ...base("building", "buildings"), type: "fill", paint: { "fill-color": c.building } },
    { ...base("plaza", "street_polygons"), type: "fill", paint: { "fill-color": c.street } },
    {
      ...base("footpath", "streets"),
      type: "line",
      minzoom: 14,
      filter: kind("footway", "path", "steps", "cycleway", "track"),
      paint: { "line-color": c.path, "line-width": width(0.3, 0.7, 3) },
    },
    {
      ...base("minor-edge", "streets"),
      type: "line",
      filter: kind(...MINOR),
      paint: { "line-color": c.casing, "line-width": width(0.6, 3, 18) },
    },
    {
      ...base("major-edge", "streets"),
      type: "line",
      filter: kind(...MAJOR),
      paint: { "line-color": c.casing, "line-width": width(1.6, 5, 26) },
    },
    {
      ...base("minor", "streets"),
      type: "line",
      filter: kind(...MINOR),
      paint: { "line-color": c.street, "line-width": width(0.3, 2, 16) },
    },
    {
      ...base("major", "streets"),
      type: "line",
      filter: kind(...MAJOR),
      paint: { "line-color": c.street, "line-width": width(1, 4, 24) },
    },
    {
      ...base("rail", "streets"),
      type: "line",
      filter: [
        "all",
        kind("rail", "light_rail", "subway", "tram"),
        ["!=", ["get", "tunnel"], true],
      ],
      paint: { "line-color": c.rail, "line-width": 1, "line-dasharray": [4, 2] },
    },
    {
      ...base("street-name", "street_labels"),
      type: "symbol",
      minzoom: 13,
      layout: {
        "symbol-placement": "line",
        "text-field": ["get", "name"],
        "text-font": FONT,
        "text-size": 11,
      },
      paint: label,
    },
    {
      ...base("place-name", "place_labels"),
      type: "symbol",
      maxzoom: 15,
      filter: kind("city", "town", "suburb", "neighbourhood", "quarter", "borough", "village"),
      layout: { "text-field": ["get", "name"], "text-font": FONT, "text-size": 13 },
      paint: label,
    },
  ];
}
