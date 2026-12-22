#!/usr/bin/env python3
"""Show active and queued market/news events in a Probably Stolen save without modifying it."""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from inventory_finder import readable_label
from upgrade_water import DEFAULT_SAVE, parse_save

COSMETIC_EVENT_TYPE = 2


@dataclass(frozen=True)
class SavedEvent:
    name: str
    start_day: int
    end_day: int | None
    price_effects: tuple[str, ...]
    visibility: str
    description: str


def event_name(event):
    return event.get("displayName") or event.get("newsName") or event["identifier"]


def price_effects(event):
    return tuple(
        f"{readable_label(effect['itemType'])} {effect['value']:+d}%"
        for effect in event.get("negociationDatas") or []
    )


def active_visibility(event):
    places = []
    if not event.get("isHiddenFromNewsPaper"):
        places.append("News")
    if event.get("eventType") != COSMETIC_EVENT_TYPE:
        places.append("Calendar")
    return ", ".join(places) or "nowhere (hidden)"


def upcoming_visibility(event):
    if event.get("IsKnown") and event.get("eventType") != COSMETIC_EVENT_TYPE:
        return "Calendar"
    return "not yet (secret until it starts)"


def to_saved_event(event, start_day, visibility):
    duration = event.get("totalDuration") or event.get("duration") or 1
    end_day = None if event.get("isPermanent") else start_day + duration - 1
    return SavedEvent(event_name(event), start_day, end_day, price_effects(event), visibility,
                      event.get("newsDescription") or "")


def load_events(path):
    station = parse_save(path.read_text(encoding="utf-8"))["storeStation"]["value"]
    if not isinstance(station, dict) or not isinstance(station.get("storeEventManager"), dict):
        raise ValueError("The save does not contain store events.")
    manager = station["storeEventManager"]
    today = station["dayCounter"]

    active = [to_saved_event(event, event["startDay"], active_visibility(event)) for event in manager["activeEvents"]]
    queued, days_until = manager["futurEvents"], manager["futurEventsDay"]
    if len(queued) != len(days_until):
        raise ValueError("The save's queued events and their start days do not match.")
    upcoming = [
        to_saved_event(event, today + days, upcoming_visibility(event))
        for event, days in zip(queued, days_until)
    ]
    upcoming.sort(key=lambda event: (event.start_day, event.name.casefold()))
    cooldowns = dict(sorted(manager.get("eventTracker", {}).items(), key=lambda item: (item[1], item[0])))
    return today, active, upcoming, cooldowns


def day_range(event):
    if event.end_day is None:
        return f"{event.start_day}+"
    if event.end_day == event.start_day:
        return str(event.start_day)
    return f"{event.start_day}-{event.end_day}"


def print_events(title, events, today, show_descriptions):
    print(f"\n{title}")
    if not events:
        print("  (none)")
        return
    for event in events:
        when = f"day {day_range(event)}"
        if event.start_day > today:
            days = event.start_day - today
            when += f" (in {days} day{'s' if days != 1 else ''})"
        effects = ", ".join(event.price_effects) or "no price change"
        print(f"  {event.name}")
        print(f"    {when} | {effects} | shown: {event.visibility}")
        if show_descriptions and event.description:
            print(f"    {event.description}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, default=DEFAULT_SAVE, help="save file to read (default: save_0.es3)")
    parser.add_argument("--descriptions", action="store_true", help="also print each event's news text")
    parser.add_argument("--cooldowns", action="store_true",
                        help="also list days until each event can be rolled again")
    args = parser.parse_args()

    try:
        today, active, upcoming, cooldowns = load_events(args.save)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Could not read events from {args.save}: {error}")

    print(f"{args.save}\nToday is day {today}.")
    print_events("Active today", active, today, args.descriptions)
    print_events("Queued for later days", upcoming, today, args.descriptions)
    if args.cooldowns:
        print("\nCooldowns (days until the event can occur again)")
        for identifier, days in cooldowns.items():
            print(f"  {identifier}: {days}")
    print("\nRandom events are rolled each morning, so they cannot be seen before they start.")


if __name__ == "__main__":
    main()
