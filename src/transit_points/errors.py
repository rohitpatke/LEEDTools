"""Every problem a person can run into, in plain words, each with a next step."""

from __future__ import annotations

MESSAGES = {
    "address_not_found": (
        "We couldn't find that address.",
        "Check the house number and street, add the borough, or pick a suggestion from the list.",
    ),
    "several_matches": (
        "That address exists in more than one place.",
        "Choose the right one from the list.",
    ),
    "outside_nyc": (
        "That location is outside New York City.",
        "Enter an address in the Bronx, Brooklyn, Manhattan, Queens or Staten Island.",
    ),
    "pin_too_far": (
        "A pin is too far from the address.",
        "Move every pin back near the building, or search for the address where the pin is.",
    ),
    "no_walking_path": (
        "We couldn't find a street or path near that point.",
        "Move the pin to the building entrance, next to a street or sidewalk.",
    ),
    "no_qualifying_stops": (
        "No transit stop counts for this address.",
        "Check that the pin is at the building entrance. The excluded stops show what is nearby.",
    ),
    "data_unavailable": (
        "Transit data isn't available right now.",
        "Try again later. If you run this site, update the data and check the update log.",
    ),
    "address_search_down": (
        "The city's address search isn't answering.",
        "Wait a minute and try again.",
    ),
    "rate_limited": (
        "Too many requests from your connection.",
        "Wait a minute and try again.",
    ),
    "busy": (
        "Many people are using this site right now.",
        "Wait a minute and try again.",
    ),
    "result_expired": (
        "These results have expired.",
        "Press Calculate again, then download the report.",
    ),
    "report_busy": (
        "Several reports are being made right now.",
        "Wait a minute and try again.",
    ),
    "report_failed": (
        "We couldn't make the PDF.",
        "Try again. If it keeps happening, report it to the person who runs this site.",
    ),
    "invalid_request": (
        "Something in the request isn't valid.",
        "Enter an address, choose a LEED version, and try again.",
    ),
    "unexpected": (
        "Something went wrong on our side.",
        "Try again. If it keeps happening, report it to the person who runs this site.",
    ),
}  # fmt: skip


def describe(code: str, **extra) -> dict:
    message, next_step = MESSAGES[code]
    return {"code": code, "message": message, "next_step": next_step, **extra}
