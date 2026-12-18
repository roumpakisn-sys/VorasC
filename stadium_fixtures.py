"""Published Aris football fixtures from the official club and EPO schedules."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPException
from threading import Lock
from time import monotonic
from urllib.request import Request, urlopen
import re

from stadium_tracking import _normalized_label


SOURCES = {
    "Πρωτάθλημα": "https://arisfc.com.gr/el/season/stoiximan-super-league.html",
    "Κύπελλο": "https://www.epo.gr/el/competition/5/matches",
}
MONTHS = (
    "ΙΑΝΟΥΑΡΙΟΥ", "ΦΕΒΡΟΥΑΡΙΟΥ", "ΜΑΡΤΙΟΥ", "ΑΠΡΙΛΙΟΥ", "ΜΑΙΟΥ", "ΙΟΥΝΙΟΥ",
    "ΙΟΥΛΙΟΥ", "ΑΥΓΟΥΣΤΟΥ", "ΣΕΠΤΕΜΒΡΙΟΥ", "ΟΚΤΩΒΡΙΟΥ", "ΝΟΕΜΒΡΙΟΥ", "ΔΕΚΕΜΒΡΙΟΥ",
)
TEAM_NAMES = {"ΑΡΗΣ", "ΠΑΕ ΑΡΗΣ", "ARIS", "ARIS FC"}
VENUE = "ΚΛΕΑΝΘΗΣ ΒΙΚΕΛΙΔΗΣ"
LIVE_REFRESH_INTERVAL = 15 * 60


@dataclass(frozen=True)
class Fixture:
    date: date | None
    kickoff: str
    opponent: str
    round: str
    conflicting_times: tuple[str, ...] = ()
    conflicting_dates: tuple[date, ...] = ()
    snapshot: bool = False
    other_reported_times: tuple[str, ...] = ()
    other_reported_dates: tuple[date, ...] = ()


@dataclass(frozen=True)
class Schedule:
    season: int
    fixtures: tuple[Fixture, ...]
    from_backup: bool = False
    club_only: bool = False
    # Fresh official club rows about a fixture that is away or at another ground.
    excluded: tuple[Fixture, ...] = ()


def is_current_schedule(schedule):
    """Reject pre-upgrade in-memory objects, not just missing optional values.

    Older league cards were accepted by venue alone. Filling in new attributes
    on those cards would silently label potentially away fixtures as verified.
    Check the actual dataclass fields rather than class identity, because a
    Streamlit hot reload can leave instances of an equivalent old class alive.
    """
    def has_schema(value, model):
        return (is_dataclass(value) and not isinstance(value, type)
                and {field.name for field in fields(model)} <=
                    {field.name for field in fields(value)}
                and all(hasattr(value, field.name) for field in fields(model)))

    return (has_schema(schedule, Schedule)
            and all(has_schema(fixture, Fixture)
                    for fixture in (*schedule.fixtures, *schedule.excluded)))


class FixtureParser(HTMLParser):
    """Read the fixture card fields without relying on translated page headings."""
    fields = {
        "game_fixture_date": "date",
        "game_fixture_loc": "venue",
        "game_fixture_org": "round",
        "teamname": "team",
    }

    def __init__(self):
        super().__init__()
        self.cards = []
        self.card = None
        self.depth = 0
        self.capture = None
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if self.card is None:
            if tag == "div" and "game_fixture" in classes:
                self.card = {"team": []}
                self.depth = 1
            return
        if tag == "div":
            self.depth += 1
        if self.capture:
            if tag == "br":
                self.chunks.append(" ")
            return
        field = next((self.fields[name] for name in classes if name in self.fields), None)
        if field:
            self.capture = (tag, self.depth, field)
            self.chunks = []

    def handle_data(self, data):
        if self.capture:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if self.card is None:
            return
        if self.capture and self.capture[:2] == (tag, self.depth):
            field = self.capture[2]
            value = " ".join("".join(self.chunks).split())
            if field == "team":
                self.card["team"].append(value)
            else:
                self.card[field] = value
            self.capture = None
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.cards.append(self.card)
                self.card = None


def season_for(day):
    return day.year - (day.month < 7)


def _fixture_date(value):
    match = re.search(r"\b(\d{1,2}) ([Α-Ω]+) (\d{4})\b", _normalized_label(value))
    if not match or match[2] not in MONTHS:
        return None
    try:
        return date(int(match[3]), MONTHS.index(match[2]) + 1, int(match[1]))
    except ValueError:
        return None


def team_key(value):
    key = re.sub(r"\b(?:ΠΑΕ|FC|\d{4})\b", "", _normalized_label(value))
    return "".join(char for char in key if char.isalnum())


def fixture_matches(first, second, *, same_round=True):
    """Match the opponent and published date, or the same identified round."""
    if team_key(first.opponent) != team_key(second.opponent):
        return False
    first_dates = set(first.conflicting_dates) | ({first.date} if first.date else set())
    second_dates = set(second.conflicting_dates) | ({second.date} if second.date else set())
    if first_dates & second_dates:
        return True
    return bool(same_round and first.round and
                _normalized_label(first.round) == _normalized_label(second.round))


def merge_fixture(first, second):
    """Do not decide between contradictory, equally authoritative times/dates."""
    dates = tuple(sorted(set(first.conflicting_dates + second.conflicting_dates)
                         | {day for day in (first.date, second.date) if day}))
    times = tuple(sorted(set(first.conflicting_times + second.conflicting_times)
                         | {time for time in (first.kickoff, second.kickoff) if time}))
    return replace(first, date=dates[0] if len(dates) == 1 else None,
                   kickoff=times[0] if len(dates) == 1 and len(times) == 1 else "",
                   round=first.round or second.round,
                   conflicting_dates=dates if len(dates) > 1 else (),
                   conflicting_times=times if len(times) > 1 else (),
                   snapshot=first.snapshot and second.snapshot,
                   other_reported_times=tuple(sorted(set(first.other_reported_times + second.other_reported_times))),
                   other_reported_dates=tuple(sorted(set(first.other_reported_dates + second.other_reported_dates))))


def deduplicate_fixtures(fixtures):
    current = []
    for fixture in fixtures:
        duplicate = next((i for i, existing in enumerate(current)
                          if fixture_matches(existing, fixture) or existing == fixture), None)
        if duplicate is None:
            current.append(fixture)
        else:
            current[duplicate] = merge_fixture(current[duplicate], fixture)
    dated = sorted((f for f in current if f.date), key=lambda f: (f.date, f.kickoff, f.round, f.opponent))
    return tuple(dated + [f for f in current if f.date is None])


def club_match_cards(html):
    """Return all Aris cards, including explicit away/other-ground evidence."""
    parser = FixtureParser()
    parser.feed(html)
    parser.close()
    seasons = Counter()
    matches = []
    for card in parser.cards:
        teams = card["team"]
        if len(teams) != 2:
            continue
        our_team = next((index for index, name in enumerate(teams) if _normalized_label(name) in TEAM_NAMES), None)
        if our_team is None:
            continue
        published = card.get("date", "")
        day = _fixture_date(published)
        if day:
            seasons[season_for(day)] += 1
        kickoff = re.search(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b", published)
        fixture = Fixture(day, kickoff[0].zfill(5) if day and kickoff else "",
                          teams[1 - our_team], card.get("round", ""))
        matches.append((fixture, our_team == 0 and VENUE in _normalized_label(card.get("venue"))))
    if not seasons:
        raise ValueError("Το πρόγραμμα της ΠΑΕ ΑΡΗΣ δεν αναγνωρίστηκε.")
    season = seasons.most_common(1)[0][0]
    return season, tuple((fixture, is_home) for fixture, is_home in matches
                         if not fixture.date or season_for(fixture.date) == season)


def parse_schedule(html):
    season, cards = club_match_cards(html)
    excluded = tuple(f for f, home in cards if not home)
    # A contradictory away card must never be treated as confirmation of home status.
    home = (f for f, is_home in cards if is_home and not any(
        fixture_matches(f, away, same_round=bool(re.search(r"\d", f.round))
                        or _normalized_label(f.round) == "PLAY OFFS") for away in excluded))
    return Schedule(season, deduplicate_fixtures(home), excluded=excluded)


def retain_verified(previous, new):
    """Keep earlier verified dates during an outage, admitting fresh club evidence."""
    if not previous or previous.season > new.season:
        return previous if previous and new.from_backup else new
    if not new.from_backup or previous.season < new.season:
        return new
    if not new.club_only:
        return previous if not previous.from_backup or previous.club_only else new
    # The club's Cup table can lag the EPO. Preserve verified matches absent from
    # it, flag contradictory times, and remove explicit same-match away evidence.
    old = [f for f in previous.fixtures if not any(
        fixture_matches(f, excluded, same_round=f.round in ("League Phase", "Play offs"))
        for excluded in new.excluded) and not (
        f.snapshot and any(fixture_matches(f, fresh) and not fresh.snapshot for fresh in new.fixtures))]
    fresh = [f for f in new.fixtures if not (f.snapshot and any(
        fixture_matches(f, verified) for verified in old))]
    return replace(new, fixtures=deduplicate_fixtures((*old, *fresh)))

def _read_document(url):
    request = Request(url, headers={"User-Agent": "VorasC Stadium Calendar/1.0"})
    with urlopen(request, timeout=8) as response:
        html = response.read(2_000_001)
        if len(html) > 2_000_000:
            raise ValueError("Το πρόγραμμα ξεπέρασε το μέγεθος ανάγνωσης.")
        return response.geturl(), html.decode(response.headers.get_content_charset() or "utf-8", errors="replace")


def _fetch_schedule_cards(url):
    if url == SOURCES["Κύπελλο"]:
        from stadium_cup import cup_backup, fetch_cup_schedule

        try:
            return fetch_cup_schedule(_read_document)
        except (OSError, HTTPException, ValueError, LookupError):
            try:
                _, html = _read_document("https://arisfc.com.gr/el/season/kypello-ellados.html")
                club_schedule = parse_schedule(html)
            except (OSError, HTTPException, ValueError, LookupError):
                return cup_backup()
            return cup_backup(club_schedule)
    _, html = _read_document(url)
    return parse_schedule(html)


def fetch_schedule(url):
    from stadium_club import fetch_club_notices, apply_club_notices

    # Schedule sources are independent of the additional announcement check.
    # A missing announcement never erases a valid official schedule.
    with ThreadPoolExecutor(max_workers=2) as pool:
        cards = pool.submit(_fetch_schedule_cards, url)
        notices = pool.submit(fetch_club_notices, _read_document)
        schedule = cards.result()
        return apply_club_notices(schedule, notices.result(), cup=url == SOURCES["Κύπελλο"])


class ScheduleCache:
    """Retain each successful source independently across Streamlit reruns."""
    def __init__(self):
        self._lock = Lock()
        self._schedules = {}
        self._failed = ()
        self._valid_until = 0

    def get(self, *, refresh=False):
        with self._lock:
            # A hot upgrade may leave an older ScheduleCache instance alive.
            outdated = [kind for kind, schedule in self._schedules.items()
                        if not is_current_schedule(schedule)]
            for kind in outdated:
                del self._schedules[kind]
            if refresh or outdated or monotonic() >= self._valid_until:
                failures = []
                with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
                    requests = {kind: pool.submit(fetch_schedule, url) for kind, url in SOURCES.items()}
                    for kind, request in requests.items():
                        try:
                            schedule = request.result()
                        except (OSError, HTTPException, ValueError, LookupError):
                            failures.append(kind)
                            continue
                        if not is_current_schedule(schedule):
                            failures.append(kind)
                            continue
                        if schedule.from_backup:
                            failures.append(kind)
                        self._schedules[kind] = retain_verified(self._schedules.get(kind), schedule)
                self._failed = tuple(failures)
                self._valid_until = monotonic() + (300 if failures else LIVE_REFRESH_INTERVAL)
            return dict(self._schedules), self._failed


def match_rows(saved, schedules, start, end):
    """Use published dates for each covered season, with saved dates outside that coverage."""
    schedules = {kind: schedule for kind, schedule in schedules.items()
                 if is_current_schedule(schedule)}
    rows = []
    for row in saved:
        day = date.fromisoformat(str(row["match_date"]))
        schedule = schedules.get(row["competition"])
        if start <= day < end and (not schedule or schedule.season != season_for(day)):
            rows.append({**row, "manual_home_date": True})
    for kind, schedule in schedules.items():
        for fixture in deduplicate_fixtures(schedule.fixtures):
            if fixture.date and start <= fixture.date < end:
                row = {"match_date": fixture.date.isoformat(), "competition": kind,
                       "kickoff": fixture.kickoff, "opponent": fixture.opponent}
                if fixture.conflicting_times:
                    row["conflicting_times"] = fixture.conflicting_times
                if fixture.other_reported_times:
                    row["other_reported_times"] = fixture.other_reported_times
                if fixture.other_reported_dates:
                    row["other_reported_dates"] = tuple(day.isoformat() for day in fixture.other_reported_dates)
                rows.append(row)
    return sorted(rows, key=lambda row: (row["match_date"], row["competition"], row.get("kickoff", "")))


def pending_match_rows(schedules):
    """Return announced home fixtures that do not yet have a date."""
    rows = []
    for kind, schedule in schedules.items():
        if not is_current_schedule(schedule):
            continue
        for fixture in deduplicate_fixtures(schedule.fixtures):
            if fixture.date is None:
                row = {"match_date": None, "competition": kind, "opponent": fixture.opponent, "round": fixture.round}
                if fixture.conflicting_dates:
                    row["conflicting_dates"] = tuple(day.isoformat() for day in fixture.conflicting_dates)
                rows.append(row)
    return rows
