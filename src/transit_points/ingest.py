"""Validates one unpacked GTFS feed and reduces it to a week of dated departures."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb

from .config import Feed
from .slot import InvalidData
from .weeks import (
    WEEKDAY_FIELDS,
    CalendarException,
    CalendarRow,
    active_services,
    choose_week,
)

REQUIRED = {
    "routes.txt": {"route_id", "route_type"},
    "stop_times.txt": {"trip_id", "departure_time", "stop_id", "stop_sequence"},
    "stops.txt": {"stop_id", "stop_name", "stop_lat", "stop_lon"},
    "trips.txt": {"route_id", "service_id", "trip_id"},
}
OPTIONAL_FILES = {
    "calendar.txt": {"service_id", "start_date", "end_date", *WEEKDAY_FIELDS},
    "calendar_dates.txt": {"service_id", "date", "exception_type"},
    "frequencies.txt": {"trip_id", "start_time", "end_time", "headway_secs"},
}
# Columns used if present, and created empty if not.
OPTIONAL_COLUMNS = {
    "routes.txt": ("route_short_name", "route_long_name"),
    "stop_times.txt": ("pickup_type", "drop_off_type"),
    "stops.txt": ("parent_station",),
    "trips.txt": ("direction_id", "trip_headsign", "block_id", "trip_short_name"),
    "frequencies.txt": ("exact_times",),
}
SAFE_COLUMN = re.compile(r"[A-Za-z0-9_]{1,64}")
MAX_CALENDAR_DAYS = 3 * 366
MAX_FREQUENCY_TRIPS = 2_000_000


class InvalidFeed(InvalidData):
    pass


@dataclass(frozen=True)
class Ingested:
    week_start: date
    coverage_start: date
    coverage_end: date
    trips_in_week: int
    departures: int
    warnings: list[str]


def _header(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        names = next(csv.reader(f), [])
    names = [n.strip() for n in names]
    # Unusable names cannot reach SQL. The column is read and ignored.
    safe = [n if SAFE_COLUMN.fullmatch(n) else f"_ignored_{i}" for i, n in enumerate(names)]
    if len({n.lower() for n in safe}) != len(safe):
        raise InvalidFeed(f"{path.name} has a repeated column")
    return safe


def _load(con: duckdb.DuckDBPyConnection, folder: Path, name: str, required: set[str]) -> None:
    path = folder / name
    columns = _header(path)
    missing = required - set(columns)
    if missing:
        raise InvalidFeed(f"{name} is missing {', '.join(sorted(missing))}")
    spec = ", ".join(f"'{c}': 'VARCHAR'" for c in columns)
    wanted = [*sorted(required), *OPTIONAL_COLUMNS.get(name, ())]
    select = ", ".join(
        f"nullif(trim({c}), '') AS {c}" if c in columns else f"NULL::VARCHAR AS {c}" for c in wanted
    )
    table = name.removesuffix(".txt")
    try:
        con.execute(
            f"""CREATE TABLE {table} AS SELECT {select} FROM read_csv(?, columns={{{spec}}},
                header=true, auto_detect=false, delim=',', quote='"', escape='"',
                null_padding=false, strict_mode=true)""",
            [str(path)],
        )
    except duckdb.Error as error:
        raise InvalidFeed(f"{name} could not be read: {str(error).splitlines()[0]}") from error


def _count(con: duckdb.DuckDBPyConnection, query: str) -> int:
    return con.execute(query).fetchall()[0][0]


def _gtfs_date(text: str | None) -> date:
    try:
        return datetime.strptime(text or "", "%Y%m%d").date()
    except ValueError as error:
        raise InvalidFeed(f"bad date {text!r}") from error


def _calendar(con: duckdb.DuckDBPyConnection, present: set[str]) -> dict[date, frozenset[str]]:
    rows, exceptions = [], []
    if "calendar.txt" in present:
        fields = ", ".join(WEEKDAY_FIELDS)
        for service_id, start, end, *flags in con.execute(
            f"SELECT service_id, start_date, end_date, {fields} FROM calendar"
        ).fetchall():
            if any(flag not in ("0", "1") for flag in flags):
                raise InvalidFeed(f"calendar.txt has a bad weekday flag for {service_id!r}")
            row = CalendarRow(
                service_id, tuple(f == "1" for f in flags), _gtfs_date(start), _gtfs_date(end)
            )
            if (row.end - row.start).days > MAX_CALENDAR_DAYS:
                raise InvalidFeed(f"calendar.txt range is too long for {service_id!r}")
            rows.append(row)
    if "calendar_dates.txt" in present:
        for service_id, day, kind in con.execute(
            "SELECT service_id, date, exception_type FROM calendar_dates"
        ).fetchall():
            if kind not in ("1", "2"):
                raise InvalidFeed(f"calendar_dates.txt has a bad exception_type {kind!r}")
            exceptions.append(CalendarException(service_id, _gtfs_date(day), kind == "1"))
    return active_services(rows, exceptions)


def _seconds(column: str) -> str:
    return (
        f"(split_part({column}, ':', 1)::INT * 3600 + split_part({column}, ':', 2)::INT * 60"
        f" + split_part({column}, ':', 3)::INT)"
    )


TIME = r"^[0-9]{1,2}:[0-5][0-9]:[0-5][0-9]$"


def _check(con: duckdb.DuckDBPyConnection, present: set[str]) -> list[str]:
    problems = {
        "trips.txt has a missing or repeated trip_id": """
            SELECT count(*) - count(DISTINCT trip_id) FROM trips""",
        "stops.txt has a missing or repeated stop_id": """
            SELECT count(*) - count(DISTINCT stop_id) FROM stops""",
        "routes.txt has a missing or repeated route_id": """
            SELECT count(*) - count(DISTINCT route_id) FROM routes""",
        "stop_times.txt has a missing trip, stop or sequence": """
            SELECT count(*) FROM stop_times WHERE trip_id IS NULL OR stop_id IS NULL
            OR try_cast(stop_sequence AS INT) IS NULL""",
        "stop_times.txt has a bad departure_time": f"""
            SELECT count(*) FROM stop_times WHERE departure_time IS NOT NULL
            AND NOT regexp_matches(departure_time, '{TIME}')""",
        "stop_times.txt refers to an unknown trip": """
            SELECT count(*) FROM stop_times ANTI JOIN trips USING (trip_id)""",
        "stop_times.txt refers to an unknown stop": """
            SELECT count(*) FROM stop_times ANTI JOIN stops USING (stop_id)""",
        "trips.txt refers to an unknown route": """
            SELECT count(*) FROM trips ANTI JOIN routes USING (route_id)""",
        "trips.txt has a bad direction_id": """
            SELECT count(*) FROM trips WHERE direction_id NOT IN ('0', '1')""",
        "stops.txt has bad coordinates": """
            SELECT count(*) FROM stops JOIN (SELECT DISTINCT stop_id FROM stop_times)
            USING (stop_id) WHERE coalesce(try_cast(stop_lat AS DOUBLE)
            NOT BETWEEN 38 AND 44, true) OR coalesce(try_cast(stop_lon AS DOUBLE)
            NOT BETWEEN -77 AND -70, true)""",
    }
    if "frequencies.txt" in present:
        problems["frequencies.txt has a bad row"] = f"""
            SELECT count(*) FROM frequencies WHERE NOT coalesce(
            regexp_matches(start_time, '{TIME}') AND regexp_matches(end_time, '{TIME}')
            AND try_cast(headway_secs AS INT) > 0, false)"""
    for table in ("stop_times", "trips", "stops", "routes"):
        if not _count(con, f"SELECT count(*) FROM {table}"):
            raise InvalidFeed(f"{table}.txt is empty")
    for message, query in problems.items():
        if bad := _count(con, query):
            raise InvalidFeed(f"{message} ({bad} rows)")

    warnings = []
    if untimed := _count(con, "SELECT count(*) FROM stop_times WHERE departure_time IS NULL"):
        warnings.append(f"{untimed} stop times have no departure time and are not counted.")
    return warnings


def _infer_directions(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Fill in direction_id where a feed leaves it out, if the endpoints make it certain.

    Only trips that run in the representative week matter. When every such trip on a route runs
    between the same two stations, A to B and B to A are the two directions. Anything less clear
    stays unknown and is treated as a single direction.
    """
    missing = """SELECT count(*) FROM trips WHERE direction_id IS NULL
        AND service_id IN (SELECT service_id FROM service_days)"""
    before = _count(con, missing)
    if not before:
        return []
    con.execute("""
        CREATE TABLE ends AS
        SELECT t.route_id, t.trip_id,
               arg_min(coalesce(s.parent_station, s.stop_id), st.stop_sequence::INT) AS first_id,
               arg_max(coalesce(s.parent_station, s.stop_id), st.stop_sequence::INT) AS last_id
        FROM trips AS t JOIN stop_times AS st ON st.trip_id = t.trip_id
        JOIN stops AS s ON s.stop_id = st.stop_id
        WHERE t.direction_id IS NULL
          AND t.service_id IN (SELECT service_id FROM service_days)
        GROUP BY t.route_id, t.trip_id""")
    con.execute("""
        UPDATE trips SET direction_id = CASE WHEN e.first_id < e.last_id THEN '0' ELSE '1' END
        FROM ends AS e
        WHERE e.trip_id = trips.trip_id AND e.route_id IN (
            SELECT route_id FROM ends GROUP BY route_id
            HAVING count(DISTINCT least(first_id, last_id)) = 1
               AND count(DISTINCT greatest(first_id, last_id)) = 1
               AND bool_and(first_id <> last_id))""")
    after = _count(con, missing)
    warnings = []
    if before > after:
        warnings.append(
            "This feed does not state trip directions, so they come from each trip's first and "
            "last stop."
        )
    if after:
        warnings.append(f"{after} trips have no clear direction and are treated as one direction.")
    return warnings


def _mode_table(con: duckdb.DuckDBPyConnection, feed: Feed) -> None:
    con.execute("CREATE TABLE modes (route_type VARCHAR, mode VARCHAR)")
    con.executemany("INSERT INTO modes VALUES (?, ?)", list(feed.route_types.items()))


def ingest(
    folder: Path, present: set[str], feed: Feed, out: Path, reference: date, max_deviation: float
) -> Ingested:
    """Check the feed in folder and write departures, routes and stops as Parquet into out.

    A departure belongs to the calendar day it happens on: a 25:10:00 trip on Friday's service
    is a Saturday 01:10 departure.
    """
    if missing := set(REQUIRED) - present:
        raise InvalidFeed(f"missing {', '.join(sorted(missing))}")
    if not present & {"calendar.txt", "calendar_dates.txt"}:
        raise InvalidFeed("missing both calendar.txt and calendar_dates.txt")

    con = duckdb.connect()
    try:
        # Only these two folders are readable or writable from SQL, and that cannot be undone.
        con.execute("SET allowed_directories = ?", [[f"{folder}/", f"{out}/"]])
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")

        for name, columns in (REQUIRED | OPTIONAL_FILES).items():
            if name in present:
                _load(con, folder, name, columns)
        warnings = _check(con, present)
        _mode_table(con, feed)
        if feed.merge_same_name_stops:
            con.execute("""
                UPDATE stops SET parent_station = n.first_id
                FROM (SELECT stop_name, min(stop_id) AS first_id FROM stops GROUP BY stop_name) AS n
                WHERE n.stop_name = stops.stop_name AND stops.parent_station IS NULL""")

        active = _calendar(con, present)
        per_service = dict(
            con.execute("SELECT service_id, count(*) FROM trips GROUP BY service_id").fetchall()
        )
        trips_by_day = {
            day: sum(per_service.get(s, 0) for s in services) for day, services in active.items()
        }
        latest = _count(
            con, f"SELECT coalesce(max({_seconds('departure_time')}), 0) FROM stop_times"
        )
        lookback = max(1, latest // 86400)
        monday = choose_week(trips_by_day, reference, lookback, max_deviation)

        service_days = [
            (service, monday + timedelta(days=offset), offset)
            for offset in range(-lookback, 7)
            for service in active.get(monday + timedelta(days=offset), ())
        ]
        con.execute("CREATE TABLE service_days (service_id VARCHAR, service_date DATE, d INT)")
        con.executemany("INSERT INTO service_days VALUES (?, ?, ?)", service_days)

        warnings += _infer_directions(con)
        _write(con, out, "frequencies.txt" in present)
        departures = _count(con, "SELECT count(*) FROM departures")
        if not departures:
            raise InvalidFeed("no departures in the representative week")
        return Ingested(
            week_start=monday,
            coverage_start=min(trips_by_day),
            coverage_end=max(trips_by_day),
            trips_in_week=sum(trips_by_day.get(monday + timedelta(days=i), 0) for i in range(7)),
            departures=departures,
            warnings=warnings,
        )
    except duckdb.Error as error:
        raise InvalidFeed(f"could not process the feed: {str(error).splitlines()[0]}") from error
    finally:
        con.close()


def _write(con: duckdb.DuckDBPyConnection, out: Path, has_frequencies: bool) -> None:
    con.execute(f"""
        CREATE TABLE events AS
        SELECT t.route_id, coalesce(t.direction_id, '0') AS direction_id, t.service_id,
               coalesce(t.trip_headsign, last_value(s.stop_name) OVER (PARTITION BY st.trip_id
                   ORDER BY st.stop_sequence::INT
                   ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)) AS heading,
               st.trip_id, coalesce(t.trip_short_name, t.block_id) AS vehicle,
               st.stop_id, coalesce(s.parent_station, s.stop_id) AS station_id,
               {_seconds("st.departure_time")} AS secs,
               -- pickup_type 1 = no pickup, 2 = must phone the agency first
               coalesce(st.pickup_type, '0') NOT IN ('1', '2') AS pickup,
               coalesce(st.drop_off_type, '0') NOT IN ('1', '2') AS drop_off,
               st.stop_sequence::INT = max(st.stop_sequence::INT) OVER (PARTITION BY st.trip_id)
                   AS is_last,
               st.stop_sequence::INT = min(st.stop_sequence::INT) OVER (PARTITION BY st.trip_id)
                   AS is_first,
               st.departure_time IS NOT NULL AS timed
        FROM stop_times AS st
        JOIN trips AS t ON t.trip_id = st.trip_id
        JOIN routes AS r ON r.route_id = t.route_id
        JOIN modes AS m ON m.route_type = r.route_type
        JOIN stops AS s ON s.stop_id = st.stop_id""")
    if has_frequencies:
        # Trips in frequencies.txt repeat: stop_times gives only the offsets between stops.
        expected = _count(
            con,
            f"""
            SELECT coalesce(sum(greatest(0, ceil(({_seconds("end_time")} -
            {_seconds("start_time")}) / headway_secs::INT))), 0)::BIGINT FROM frequencies""",
        )
        if expected > MAX_FREQUENCY_TRIPS:
            raise InvalidFeed("frequencies.txt describes too many trips")
        con.execute(f"""
            CREATE TABLE runs AS
            SELECT trip_id, unnest(range({_seconds("start_time")}, {_seconds("end_time")},
                   headway_secs::INT)) AS run_start FROM frequencies""")
        con.execute("""
            CREATE TABLE expanded AS
            SELECT e.* REPLACE (e.trip_id || '@' || r.run_start AS trip_id,
                                (e.secs - f.first_secs + r.run_start)::INT AS secs)
            FROM events AS e JOIN runs AS r ON r.trip_id = e.trip_id
            JOIN (SELECT trip_id, min(secs) AS first_secs FROM events GROUP BY trip_id) AS f
              ON f.trip_id = e.trip_id
            UNION ALL
            SELECT e.* FROM events AS e ANTI JOIN frequencies AS q ON q.trip_id = e.trip_id""")
        con.execute("DROP TABLE events")
        con.execute("ALTER TABLE expanded RENAME TO events")
    # A genuine duplicate is one vehicle or train listed twice: same day, route, train number or
    # vehicle block, and the same time at every stop. Two buses that leave together are two trips.
    # Where a feed names no vehicle, trips that match at every stop cannot be told apart, so they
    # are taken to be one.
    con.execute("""
        CREATE TABLE repeats AS
        SELECT service_date, trip_id FROM (
            SELECT d.service_date, e.trip_id, row_number() OVER (
                PARTITION BY d.service_date, e.route_id, e.direction_id, e.vehicle, e.calls
                ORDER BY e.trip_id) AS n
            FROM (SELECT trip_id, any_value(service_id) AS service_id, route_id, direction_id,
                         vehicle, list((stop_id, secs) ORDER BY secs, stop_id) AS calls
                  FROM events
                  GROUP BY trip_id, route_id, direction_id, vehicle) AS e
            JOIN service_days AS d ON d.service_id = e.service_id)
        WHERE n > 1""")
    con.execute("""
        CREATE TABLE departures AS
        SELECT e.route_id, e.direction_id, e.station_id, e.stop_id, e.trip_id,
               e.heading, d.service_date,
               (d.d + e.secs // 86400)::TINYINT AS dow,      -- 0 = Monday, calendar day
               (e.secs % 86400)::INT AS secs,
               e.pickup AND NOT e.is_last AS boardable,
               (e.pickup AND NOT e.is_last) OR (e.drop_off AND NOT e.is_first) AS serves_riders
        FROM events AS e JOIN service_days AS d ON d.service_id = e.service_id
        ANTI JOIN repeats AS x ON x.service_date = d.service_date AND x.trip_id = e.trip_id
        WHERE e.timed AND d.d + e.secs // 86400 BETWEEN 0 AND 6
        -- A loop that starts and ends at one stop is still one trip there.
        QUALIFY row_number() OVER (PARTITION BY e.trip_id, d.service_date, e.station_id
            ORDER BY serves_riders DESC, boardable DESC, d.d, e.secs) = 1""")
    # Where most trips from each stop are headed, for people to read.
    _copy(
        con,
        """
        SELECT station_id, route_id, direction_id, arg_max(heading, n) AS heading
        FROM (SELECT station_id, route_id, direction_id, heading, count(*) AS n
              FROM departures GROUP BY ALL ORDER BY heading)
        GROUP BY ALL ORDER BY ALL""",
        out / "headings.parquet",
    )
    _copy(
        con,
        """SELECT * EXCLUDE (heading) FROM departures
        ORDER BY station_id, route_id, direction_id, dow, secs""",
        out / "departures.parquet",
    )
    _copy(
        con,
        """
        SELECT r.route_id, coalesce(r.route_short_name, r.route_long_name, r.route_id)
               AS route_name, coalesce(r.route_long_name, '') AS route_long_name, m.mode
        FROM routes AS r JOIN modes AS m ON m.route_type = r.route_type
        WHERE r.route_id IN (SELECT route_id FROM departures) ORDER BY r.route_id""",
        out / "routes.parquet",
    )
    _copy(
        con,
        """
        SELECT station_id, any_value(coalesce(p.stop_name, s.stop_name)) AS stop_name,
               avg(coalesce(p.stop_lat, s.stop_lat)::DOUBLE) AS lat,
               avg(coalesce(p.stop_lon, s.stop_lon)::DOUBLE) AS lon
        FROM (SELECT DISTINCT station_id, stop_id FROM departures) AS d
        JOIN stops AS s ON s.stop_id = d.stop_id
        LEFT JOIN stops AS p ON p.stop_id = d.station_id
        GROUP BY station_id ORDER BY station_id""",
        out / "stops.parquet",
    )


def _copy(con: duckdb.DuckDBPyConnection, query: str, target: Path) -> None:
    quoted = str(target).replace("'", "''")
    con.execute(f"COPY ({query}) TO '{quoted}' (FORMAT parquet, COMPRESSION zstd)")
