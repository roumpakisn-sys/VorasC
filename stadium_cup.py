"""Read the EPO cup cards and the federation's phase announcements."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.parse import urljoin, urlsplit

from stadium_fixtures import Fixture, Schedule, TEAM_NAMES, _fixture_date, season_for
from stadium_tracking import _normalized_label


TABLE_URL = "https://www.epo.gr/el/competition/5/matches"
NEWS_URL = "https://www.epo.gr/el/news"
VENUE = "ΚΛΕΑΝΘΗΣ ΒΙΚΕΛΙΔΗΣ"
PLAYOFF_NOTICE_2026 = (
    "https://www.epo.gr/el/arthra/superbet-kypello-elladas-programma-ton-play-offs"
)
CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d"
NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
PHASE_PATH = re.compile(r"/el/competition/5/stage/\d+/group/\d+/matches")
SCHEDULE_NOTICE = re.compile(r"programma|orismo|tropopoi|allagi|metathes|anavol|imeromini")
ANNOUNCED_MATCH = re.compile(
    rf"^(?P<kickoff>{CLOCK})\s*[:.]?\s*(?P<home>.+?)\s+[-–—−]\s+"
    r"(?P<away>.+?)(?:,\s*|\s+\()(?P<venue>.+)$"
)


@dataclass(frozen=True)
class CupMatch:
    day: date | None
    kickoff: str
    home: str
    away: str
    venue: str
    phase: str


# Published by the EPO on 9 December 2026. A dated snapshot remains available
# when the phase is absent from the live index or the EPO cannot be reached.
CONFIRMED_PLAYOFF_2026 = CupMatch(
    date(2026, 12, 23), "15:00", "Άρης", "Νίκη Βόλου", VENUE, "Play offs",
)


def cup_backup(club_schedule=None):
    confirmed = CONFIRMED_PLAYOFF_2026
    season = season_for(confirmed.day)
    if club_schedule and club_schedule.season > season:
        return replace(club_schedule, from_backup=True)

    dated = Fixture(confirmed.day, confirmed.kickoff, confirmed.away, confirmed.phase)
    fixtures = [dated]
    if club_schedule and club_schedule.season == season:
        fixtures.extend(
            fixture for fixture in club_schedule.fixtures
            if _team_key(fixture.opponent) != _team_key(confirmed.away)
            or (fixture.date != confirmed.day and _phase(fixture.round) != confirmed.phase)
        )
    return Schedule(season, tuple(fixtures), from_backup=True)


class EpoPage(HTMLParser):
    """Preserve match cards and article text blocks in their published order."""

    card_fields = {
        "field--name-field-match-date": "date",
        "field--name-field-stadium": "venue",
        "field--name-field-home-country": "home",
        "field--name-field-away-country": "away",
        "subtitle-2": "phase",
    }
    void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input",
                 "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, html):
        super().__init__()
        self.phases = []
        self.articles = []
        self.cards = []
        self.title = ""
        self.lines = []
        self._tags = []
        self._card_depth = 0
        self._body_depth = 0
        self._card = {}
        self._capture = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "option" and PHASE_PATH.fullmatch(attrs.get("value") or ""):
            self.phases.append(attrs["value"])
        if tag == "a":
            href = attrs.get("href") or ""
            path = urlsplit(href).path
            if (path.startswith("/el/arthra/") and "kypell" in path
                    and "erasiteh" not in path and "erasitechn" not in path and "gynaik" not in path
                    and SCHEDULE_NOTICE.search(path)):
                self.articles.append(path)
        if tag in self.void_tags:
            if tag == "br" and self._capture:
                self._capture[2].append("\n")
            return

        self._tags.append(tag)
        depth = len(self._tags)
        if "match-informations" in classes:
            self._card_depth, self._card = depth, {}
        if "field--name-field-paragraph-text" in classes:
            self._body_depth = depth
        if self._capture:
            return

        key = None
        if self._card_depth:
            key = next((self.card_fields[name] for name in classes if name in self.card_fields
                        and (name != "subtitle-2" or tag == "p")), None)
        elif self._body_depth and tag in {"p", "li", "tr"}:
            key = "line"
        elif tag == "h1" and not self.title:
            key = "title"
        if key:
            self._capture = (depth, key, [])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void_tags:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self._capture:
            self._capture[2].append(data)

    def handle_endtag(self, tag):
        if tag not in self._tags:
            return
        depth = len(self._tags) - self._tags[::-1].index(tag)
        del self._tags[depth - 1:]
        if self._capture and self._capture[0] >= depth:
            _, key, chunks = self._capture
            value = "".join(chunks)
            if key == "line":
                self.lines.extend(" ".join(line.split()) for line in value.splitlines())
            elif key == "title":
                self.title = " ".join(value.split())
            else:
                self._card[key] = " ".join(value.split())
            self._capture = None
        if self._card_depth >= depth:
            self.cards.append(self._card)
            self._card_depth = 0
        if self._body_depth >= depth:
            self._body_depth = 0


def _match_day(value):
    numeric = NUMERIC_DATE.search(value)
    if not numeric:
        return _fixture_date(value)
    try:
        return date(int(numeric[3]), int(numeric[2]), int(numeric[1]))
    except ValueError:
        return None


def _phase(value):
    text = _normalized_label(value)
    if re.search(r"PLAY[- ]?OFF", text):
        return "Play offs"
    if "LEAGUE PHASE" in text:
        return "League Phase"
    if "ΠΡΟΗΜΙΤΕΛ" in text:
        return "Προημιτελικά"
    if "ΗΜΙΤΕΛ" in text:
        return "Ημιτελικά"
    if re.search(r"\bΤΕΛΙΚ(ΟΣ|ΟΥ|Ο)\b", text):
        return "Τελικός"
    return ""


def _table_matches(page):
    for card in page.cards:
        if not (card.get("home") and card.get("away")):
            continue
        published = card.get("date", "")
        day = _match_day(published)
        kickoff = re.search(rf"\b{CLOCK}\b", published)
        yield CupMatch(day, kickoff[0].zfill(5) if day and kickoff else "",
                       card["home"], card["away"], card.get("venue", ""), _phase(card.get("phase")))


def _article_matches(page):
    day = None
    phase = _phase(page.title)
    for line in page.lines:
        day = _match_day(line) or day
        match = ANNOUNCED_MATCH.match(line)
        if day and match:
            yield CupMatch(day, match["kickoff"].zfill(5), match["home"],
                           match["away"], match["venue"], phase)


def _team_key(value):
    key = re.sub(r"\b(?:ΠΑΕ|FC|\d{4})\b", "", _normalized_label(value))
    return "".join(char for char in key if char.isalnum())


def _same_match(first, second):
    if _team_key(first.away) != _team_key(second.away):
        return False
    if first.day and first.day == second.day:
        return True
    return bool(first.phase and first.phase == second.phase)


def merge_cup_schedule(matches):
    """Prefer newer notices to cards for the same fixture in the active season."""
    season = max((season_for(match.day) for match in matches if match.day), default=None)
    if season is None or season < season_for(CONFIRMED_PLAYOFF_2026.day):
        raise ValueError("Το πρόγραμμα Κυπέλλου της ΕΠΟ δεν αναγνωρίστηκε.")
    current = []
    for match in (*matches, CONFIRMED_PLAYOFF_2026):
        if match.day and season_for(match.day) != season:
            continue
        if _normalized_label(match.home) not in TEAM_NAMES:
            continue
        duplicate = next((index for index, earlier in enumerate(current) if _same_match(match, earlier)), None)
        if duplicate is None:
            current.append(match)
            continue
        earlier = current[duplicate]
        if match.day and match.day == earlier.day:
            current[duplicate] = replace(earlier, venue=earlier.venue or match.venue,
                                         kickoff=earlier.kickoff or match.kickoff)
    kept = [Fixture(match.day, match.kickoff, match.away, match.phase)
            for match in current if VENUE in _normalized_label(match.venue)]
    return Schedule(season, tuple(sorted(kept, key=lambda match: (match.date or date.max, match.kickoff, match.opponent))))


def _read_pages(fetch, urls):
    result = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = {url: pool.submit(fetch, url) for url in dict.fromkeys(urls)}
        for url, request in pending.items():
            try:
                final_url, html = request.result()
                result[final_url] = EpoPage(html)
            except (OSError, HTTPException, ValueError, LookupError):
                continue
    return result


def fetch_cup_schedule(fetch):
    """Discover published phases and recent fixture notices on the official EPO site."""
    news = [NEWS_URL, *(f"{NEWS_URL}?page={page}" for page in range(1, 4))]
    first_pages = _read_pages(fetch, [TABLE_URL, *news, PLAYOFF_NOTICE_2026])
    phase_urls = dict.fromkeys(urljoin(TABLE_URL, phase) for page in first_pages.values() for phase in page.phases)
    article_urls = dict.fromkeys(urljoin(NEWS_URL, path) for url, page in first_pages.items()
                                if urlsplit(url).path == "/el/news" for path in page.articles)
    recent_notices = list(article_urls)[:10]
    remaining = [url for url in (*recent_notices, *phase_urls) if url not in first_pages]
    detail_pages = _read_pages(fetch, remaining)
    pages = first_pages | detail_pages
    announcements = [match for url in recent_notices if url in pages for match in _article_matches(pages[url])]
    cards = [match for page in (*first_pages.values(), *detail_pages.values()) for match in _table_matches(page)]
    playoff_page = first_pages.get(PLAYOFF_NOTICE_2026)
    confirmed = list(_article_matches(playoff_page)) if playoff_page is not None else []
    return merge_cup_schedule([*announcements, *cards, *confirmed])
