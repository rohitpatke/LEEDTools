# Transit classifications

LEED sets the walking limit by type of service: 0.25 miles for buses, streetcars and informal transit,
and 0.5 miles for bus rapid transit, passenger rail and ferries. Some New York services do not fit a
type by name alone. This page records how each is counted, why, and what would change the answer.

These are this project's readings, not rulings from USGBC. The project team should agree them with its
LEED reviewer. A result says when one of them changes its trips or its score.

| Service | Counted as | Setting in `settings.yaml` | Confidence |
| --- | --- | --- | --- |
| Select Bus Service | Ordinary bus, 0.25 miles | `sbs_mode` | Needs review for each route |
| Roosevelt Island Tram | A service LEED does not name, 0.25 miles | `roosevelt_island_tram_is_rail` | Needs review |
| Staten Island Railway | Rapid rail, 0.5 miles, on the main table | `staten_island_railway_is_commuter_rail` | Affects v4 only |

## Select Bus Service

- **What LEED says.** Its reference guide, as quoted on the
  [LEEDuser forum](https://leeduser.buildinggreen.com/forum/bus-rapid-transit-stop), describes bus rapid
  transit as an enhanced bus system that operates on exclusive bus lanes or other transit
  rights-of-way.
- **Why it is counted as a bus.** The name covers a package of features. It does not show how much of a
  route runs in lanes that only buses may use, and the schedules do not say.
- **What would change it.** Evidence from the MTA or NYC DOT that the route runs on exclusive lanes, and
  a reviewer who accepts it. Set `sbs_mode` to `brt`, which applies to every such route.

## Roosevelt Island Tram

- **What LEED says.** The sources this project could read list bus, bus rapid transit, streetcar, rail,
  ferry and informal transit. None names an aerial tram.
- **Why the shorter limit.** With no type to point to, 0.25 miles claims less.
- **What would change it.** A reviewer who accepts the tram as passenger rail. Set
  `roosevelt_island_tram_is_rail` to `true`.

## Staten Island Railway

- **What LEED says.** v4 has a separate, easier table for sites served only by commuter rail or ferry.
- **Why it is rapid rail.** It runs all day like a subway line, so using the easier table would claim
  more. The walking limit is 0.5 miles either way.
- **What would change it.** A reviewer who accepts it as commuter rail. Set
  `staten_island_railway_is_commuter_rail` to `true`.
