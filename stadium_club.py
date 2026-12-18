"""Conservatively confirm published home fixtures with official club announcements."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.parse import urljoin, urlsplit

from stadium_fixtures import team_key
from stadium_tracking import _normalized_label


ANNOUNCEMENTS_URL = "https://arisfc.com.gr/el/enimerosi/anakoinoseis.html"
ARTICLE_PATH = re.compile(r"/el/enimerosi/anakoinoseis/\d+-[^/]+\.html")
MATCH_TIME = re.compile(r"\(\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*,\s*((?:[01]?\d|2[0-3]):[0-5]\d)\s*\)")


@dataclass(frozen=True)
class ClubNotice:
    published: date
    paragraphs: tuple[str, ...]


class ClubPage(HTMLParser):
    void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input",
                 "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, html):
        super().__init__()
        self.links = []
        self.published = None
        self.paragraphs = []
        self._tags = []
        self._article = 0
        self._paragraph = 0
        self._text = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            href = urlsplit(attrs.get("href") or "")
            if href.netloc in ("", "arisfc.com.gr", "www.arisfc.com.gr") and ARTICLE_PATH.fullmatch(href.path):
                self.links.append(urljoin(ANNOUNCEMENTS_URL, href.path))
        if tag == "time" and attrs.get("itemprop") == "datePublished":
            try:
                self.published = date.fromisoformat(attrs["datetime"][:10])
            except (KeyError, ValueError):
                pass
        if tag in self.void_tags:
            return
        self._tags.append(tag)
        depth = len(self._tags)
        if attrs.get("itemprop") == "articleBody":
            self._article = depth
        if self._article and tag == "p":
            self._paragraph, self._text = depth, []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void_tags:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self._paragraph:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag not in self._tags:
            return
        depth = len(self._tags) - self._tags[::-1].index(tag)
        del self._tags[depth - 1:]
        if self._paragraph >= depth:
            self.paragraphs.append(" ".join("".join(self._text).split()))
            self._paragraph = 0
        if self._article >= depth:
            self._article = 0


def fetch_club_notices(fetch):
    """Check only the latest official announcements, tolerating individual outages."""
    def read(url):
        try:
            _, html = fetch(url)
            return ClubPage(html)
        except (OSError, HTTPException, ValueError, LookupError):
            return None

    listing = read(ANNOUNCEMENTS_URL)
    if not listing:
        return ()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = pool.map(read, list(dict.fromkeys(listing.links))[:6])
        notices = [ClubNotice(page.published, tuple(page.paragraphs))
                   for page in pages if page and page.published and page.paragraphs]
    return tuple(sorted(notices, key=lambda notice: notice.published, reverse=True))


def _reported_times(fixture, notice):
    # Only an explicitly home-match paragraph, a known opponent immediately
    # before (day/month, time), and a matching full date can confirm the card.
    # Training/away reports and ticket-office opening hours cannot create games.
    if not fixture.date or not fixture.opponent or not 0 <= (fixture.date - notice.published).days <= 60:
        return ()
    target = team_key(fixture.opponent)
    times = set()
    for paragraph in notice.paragraphs:
        if "ΕΝΤΟΣ ΕΔΡΑΣ" not in _normalized_label(paragraph):
            continue
        previous_end = 0
        for match in MATCH_TIME.finditer(paragraph):
            prefix = paragraph[previous_end:match.start()].strip()
            previous_end = match.end()
            if (int(match[1]), int(match[2])) != (fixture.date.day, fixture.date.month):
                continue
            if match[3] and int(match[3]) != fixture.date.year:
                continue
            if team_key(prefix).endswith(target):
                times.add(match[4].zfill(5))
    return times


def apply_club_notices(schedule, notices, *, cup=False):
    """Use only dated confirmations of games already verified at the stadium."""
    result = []
    confirmed_any = False
    for fixture in schedule.fixtures:
        latest = None
        times = set()
        for notice in notices:
            reported = _reported_times(fixture, notice)
            if reported:
                if latest is not None and latest != notice.published:
                    break
                latest = notice.published
                times.update(reported)
        if not times:
            result.append(fixture)
            continue
        confirmed_any = True
        fixture = replace(fixture, snapshot=False)
        published = set(fixture.conflicting_times) | ({fixture.kickoff} if fixture.kickoff else set())
        if cup and fixture.kickoff and not fixture.conflicting_times:
            # EPO's competition schedule/announcement remains authoritative.
            # Expose a differing official club announcement, not a silent override.
            result.append(replace(fixture, other_reported_times=tuple(sorted(
                set(fixture.other_reported_times) | (times - {fixture.kickoff})))))
        elif len(times) == 1 and (not published or times <= published):
            result.append(replace(fixture, kickoff=next(iter(times)), conflicting_times=()))
        else:
            result.append(replace(fixture, kickoff="", conflicting_times=tuple(sorted(published | times))))
    return replace(schedule, fixtures=tuple(result),
                   club_only=schedule.club_only or (schedule.from_backup and confirmed_any))
