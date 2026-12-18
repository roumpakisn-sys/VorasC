"""Read the EPO cup cards and the federation's phase announcements."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.parse import urljoin, urlsplit

from stadium_fixtures import (
    Fixture, Schedule, TEAM_NAMES, VENUE, _fixture_date, season_for,
    fixture_matches, deduplicate_fixtures, parse_schedule,
)
from stadium_tracking import _normalized_label


TABLE_URL = "https://www.epo.gr/el/competition/5/matches"
NEWS_URL = "https://www.epo.gr/el/news"
CLUB_URL = "https://arisfc.com.gr/el/season/kypello-ellados.html"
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


def _confirmed_fixture():
    confirmed = CONFIRMED_PLAYOFF_2026
    return Fixture(confirmed.day, confirmed.kickoff, confirmed.away, confirmed.phase, snapshot=True)


def _club_phase(fixture):
    phase = _phase(fixture.round)
    if not phase and "ΑΓΩΝΙΣΤΙΚΗ ΗΜΕΡΑ" in _normalized_label(fixture.round):
        phase = "League Phase"
    return replace(fixture, round=phase or fixture.round)


def _club_cup_schedule(schedule):
    return replace(schedule, fixtures=tuple(map(_club_phase, schedule.fixtures)),
                   excluded=tuple(map(_club_phase, schedule.excluded)))


def cup_backup(club_schedule=None):
    """The snapshot fills a gap, never overrules a newer official club fixture."""
    dated = _confirmed_fixture()
    season = season_for(dated.date)
    if not club_schedule or club_schedule.season < season:
        return Schedule(season, (dated,), from_backup=True)
    club = _club_cup_schedule(club_schedule)
    if club.season > season:
        return replace(club, from_backup=True, club_only=True)
    covered = (*club.fixtures, *club.excluded)
    fixtures = club.fixtures
    if not any(fixture_matches(dated, fixture) for fixture in covered):
        fixtures = (*fixtures, dated)
    return replace(club, fixtures=deduplicate_fixtures(fixtures), from_backup=True, club_only=True)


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


def _aris_match(match):
    home = _normalized_label(match.home) in TEAM_NAMES
    away = _normalized_label(match.away) in TEAM_NAMES
    if not home and not away:
        return None
    fixture = Fixture(match.day, match.kickoff, match.away if home else match.home, match.phase)
    return fixture, home and VENUE in _normalized_label(match.venue)


def _same_cup_fixture(first, second, *, opposite=False):
    # A two-legged tie can contain an away match and a legitimate home match.
    # Do not let an away leg with another date eliminate the home leg.
    same_round = not opposite or first.round in ("League Phase", "Play offs")
    return fixture_matches(first, second, same_round=same_round)


def _filter_cards(cards):
    positive = tuple(f for f, home in cards if home)
    negative = tuple(f for f, home in cards if not home)
    return tuple(f for f in positive if not any(
        _same_cup_fixture(f, n, opposite=True) for n in negative)), negative


def merge_cup_schedule(matches, *, notices=(), club_schedule=None):
    """EPO notices supersede tables; equally credible conflicting cards stay unresolved.

    Notices are ordered newest first, in separate batches per announcement.
    The club is an independent official source, not a prerequisite for EPO.
    """
    season = max((season_for(match.day) for match in (*matches, *(m for batch in notices for m in batch))
                  if match.day), default=None)
    if season is None or season < season_for(CONFIRMED_PLAYOFF_2026.day):
        raise ValueError("Το πρόγραμμα Κυπέλλου της ΕΠΟ δεν αναγνωρίστηκε.")

    def current_cards(items):
        return [card for match in items if not match.day or season_for(match.day) == season
                if (card := _aris_match(match)) is not None]

    # The first relevant announcement wins over older notices; disagreements
    # within one announcement are consolidated without choosing a time.
    announced, announced_excluded = [], []
    for batch in notices:
        positive, negative = _filter_cards(current_cards(batch))
        for fixture, home in [(f, True) for f in deduplicate_fixtures(positive)] + [(f, False) for f in negative]:
            if any(_same_cup_fixture(fixture, f, opposite=home != earlier_home)
                   for f, earlier_home in announced + announced_excluded):
                continue
            (announced if home else announced_excluded).append((fixture, home))

    all_table_cards = current_cards(matches)
    if club_schedule and club_schedule.season == season:
        club = _club_cup_schedule(club_schedule)
        all_table_cards += [(f, True) for f in club.fixtures] + [(f, False) for f in club.excluded]

    verified_announced = []
    for fixture, _ in announced:
        matching = [(f, home) for f, home in all_table_cards
                    if _same_cup_fixture(fixture, f, opposite=not home)]
        if any(not home for _, home in matching):
            # Without proof that one publication is newer, do not list a fixture
            # with disputed home/venue status.
            announced_excluded.append((fixture, False))
            continue
        times = tuple(sorted({time for f, _ in matching for time in
                              (f.kickoff, *f.conflicting_times) if time and time != fixture.kickoff}))
        dates = tuple(sorted({day for f, _ in matching for day in
                              (f.date, *f.conflicting_dates) if day and day != fixture.date}))
        verified_announced.append((replace(fixture, other_reported_times=times,
                                           other_reported_dates=dates), True))
    announced = verified_announced
    authoritative = announced + announced_excluded
    table = [(f, home) for f, home in all_table_cards if not any(
        _same_cup_fixture(f, earlier, opposite=home != earlier_home)
        for earlier, earlier_home in authoritative)]
    positive, negative = _filter_cards(table)
    dated = _confirmed_fixture()
    covered = [*authoritative, *table]
    if season == season_for(dated.date) and not any(
        _same_cup_fixture(dated, f, opposite=not home) for f, home in covered
    ):
        positive = (*positive, dated)
    return Schedule(season, deduplicate_fixtures([*(f for f, _ in announced), *positive]),
                    excluded=tuple(f for f, _ in announced_excluded) + negative)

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
    """Discover published phases, recent EPO notices, and the club Cup cards."""
    news = [NEWS_URL, *(f"{NEWS_URL}?page={page}" for page in range(1, 4))]
    with ThreadPoolExecutor(max_workers=2) as pool:
        epo_request = pool.submit(_read_pages, fetch, [TABLE_URL, *news, PLAYOFF_NOTICE_2026])
        club_request = pool.submit(fetch, CLUB_URL)
        first_pages = epo_request.result()
        try:
            _, html = club_request.result()
            club = parse_schedule(html)
        except (OSError, HTTPException, ValueError, LookupError):
            club = None
    phase_urls = dict.fromkeys(urljoin(TABLE_URL, phase) for page in first_pages.values() for phase in page.phases)
    article_urls = dict.fromkeys(urljoin(NEWS_URL, path) for url, page in first_pages.items()
                                if urlsplit(url).path == "/el/news" for path in page.articles)
    recent_notices = list(article_urls)[:10]
    remaining = [url for url in (*recent_notices, *phase_urls) if url not in first_pages]
    detail_pages = _read_pages(fetch, remaining)
    pages = first_pages | detail_pages
    announcements = [list(_article_matches(pages[url])) for url in recent_notices if url in pages]
    cards = [match for page in (*first_pages.values(), *detail_pages.values()) for match in _table_matches(page)]
    if PLAYOFF_NOTICE_2026 not in recent_notices and PLAYOFF_NOTICE_2026 in first_pages:
        announcements.append(list(_article_matches(first_pages[PLAYOFF_NOTICE_2026])))
    try:
        # If the club already has a newer season, do not resurrect last season's EPO calendar.
        if club and club.season > max((season_for(m.day) for m in
                                      (*cards, *(m for batch in announcements for m in batch))
                                      if m.day), default=0):
            return cup_backup(club)
        return merge_cup_schedule(cards, notices=announcements, club_schedule=club)
    except ValueError:
        return cup_backup(club)
