# Golden schedule

A small fixed schedule whose answers were worked out by hand from the LEED tables, not by this
project's code. If a change makes the score and the PDF agree with each other but not with these
numbers, `tests/test_golden.py` fails.

Do not update an expected number because a test fails. Work it out again by hand first.

## Trips, from `gtfs/frequencies.txt`

A row that starts at 06:00 and ends at 18:00 every 10 minutes is 12 hours x 6 = 72 trips. The end
time itself is not a trip.

| Route | Stop | Walk | Direction | Weekday | Saturday | Sunday |
|---|---|---|---|---|---|---|
| A (bus) | Near Street | 200 m, 0.124 mi | west | 12 h x 6 = 72 | 12 h x 4 = 48 | 12 h x 2 = 24 |
| A (bus) | Near Street | 200 m, 0.124 mi | east | 72 | 48 | 24 |
| R (subway) | Rail Station | 600 m, 0.373 mi | west | 10 h x 6 = 60 | 10 h x 6 = 60 | 12 h x 3 = 36 |
| R (subway) | Rail Station | 600 m, 0.373 mi | east | 11 h x 6 = 66 | 60 | 36 |
| C (bus) | Middle Street | 500 m, 0.311 mi | both | 72 | 72 | 72 |

C is past the 0.25 mile limit for buses, so it is left out. R is inside the 0.5 mile limit for rail.
R counts in the direction with fewer trips, west.

Weekday: 72 + 60 = 132. Saturday: 48 + 60 = 108. Sunday: 24 + 36 = 60.

## Scores

| Version | Weekend | Tier met | Extra point | Points |
|---|---|---|---|---|
| v4 | average of 108 and 60 = 84 | 72 / 40 = 1. The next, 144 / 108, is not met | yes, see below | 2 |
| v4.1 | higher day = 108 | 100 / 70 = 2. The next, 144 / 108, needs 12 more weekday trips | none | 2 |
| v5 | higher day = 108 | 132 / 78 = 2, met exactly on weekdays. The next is 160 / 120 | none | 2 |

The v4 extra point needs two routes and none above 60% of the trips counted.

- Weekday: A 72 / 132 = 54.5%, R 60 / 132 = 45.5%.
- Weekend: A (48 + 24) / 2 = 36 of 84 = 42.9%, R (60 + 36) / 2 = 48 of 84 = 57.1%.

Counting R eastbound instead gives 138 weekday trips and changes no score.
