from datetime import date
import unittest

from stadium_club import ANNOUNCEMENTS_URL, apply_club_notices, fetch_club_notices, ClubNotice
from stadium_fixtures import Fixture, Schedule


class ClubAnnouncementsTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 20)
        self.schedule = Schedule(2026, (
            Fixture(self.day, "", "Α.Ε.Κ.", "15η Αγωνιστική",
                    conflicting_times=("19:00", "20:15")),
            Fixture(date(2027, 1, 10), "19:30", "Π.Α.Ο.Κ.", "16η Αγωνιστική"),
        ))

    def test_explicit_home_notice_confirms_conflict_and_does_not_create_unknown_match(self):
        article = "/el/enimerosi/anakoinoseis/123-anakoinosi.html"
        html = """
          <time itemprop="datePublished" datetime="2026-12-18T08:30:00+02:00"></time>
          <div itemprop="articleBody">
          <p>Εισιτήρια για τους εντός έδρας αγώνες με την Α.Ε.Κ. (20/12, 20:15)
          και τον Π.Α.Ο.Κ. (10/01, 19:30) καθώς και με τον Άλλο (12/01, 17:00).</p>
          </div>
        """
        pages = {ANNOUNCEMENTS_URL: f'<a href="{article}">Νέα</a><a href="{article}">Περισσότερα</a>',
                 "https://arisfc.com.gr" + article: html}
        seen = []

        def fetch(url):
            seen.append(url)
            return url, pages[url]

        notices = fetch_club_notices(fetch)
        self.assertEqual(len(notices), 1)
        self.assertEqual(len(seen), 2)
        confirmed = apply_club_notices(self.schedule, notices)
        self.assertEqual(len(confirmed.fixtures), 2)
        self.assertEqual(confirmed.fixtures[0].kickoff, "20:15")
        self.assertEqual(confirmed.fixtures[0].conflicting_times, ())
        self.assertEqual(confirmed.fixtures[1], self.schedule.fixtures[1])

    def test_away_or_training_times_not_used_and_newer_notice_wins(self):
        published = date(2026, 12, 18)
        away = ClubNotice(published, ("Ο ΑΡΗΣ θα αγωνιστεί εκτός έδρας με την ΑΕΚ (20/12, 20:15).",))
        self.assertEqual(apply_club_notices(self.schedule, (away,)), self.schedule)
        training = ClubNotice(published, ("Προπόνηση στο Κλεάνθης Βικελίδης (20/12, 20:15).",))
        self.assertEqual(apply_club_notices(self.schedule, (training,)), self.schedule)
        latest = ClubNotice(published, ("Εντός έδρας αγώνας με την ΑΕΚ (20/12, 20:15).",))
        earlier = ClubNotice(date(2026, 12, 17), ("Εντός έδρας αγώνας με την ΑΕΚ (20/12, 19:00).",))
        self.assertEqual(apply_club_notices(self.schedule, (latest, earlier)).fixtures[0].kickoff, "20:15")
        same_day = ClubNotice(published, earlier.paragraphs)
        self.assertEqual(apply_club_notices(self.schedule, (latest, same_day)).fixtures[0].conflicting_times,
                         ("19:00", "20:15"))

    def test_cup_announced_alternative_is_visible_and_does_not_silently_change_epo(self):
        schedule = Schedule(2026, (Fixture(self.day, "19:00", "ΑΕΚ", "Play offs"),))
        notice = ClubNotice(date(2026, 12, 18), ("Εντός έδρας αγώνας με την ΑΕΚ (20/12, 20:15).",))
        result = apply_club_notices(schedule, (notice,), cup=True)
        self.assertEqual(result.fixtures[0].kickoff, "19:00")
        self.assertEqual(result.fixtures[0].other_reported_times, ("20:15",))
