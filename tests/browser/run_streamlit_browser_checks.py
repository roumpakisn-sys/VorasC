"""Real Chromium tests, using only synthetic local Streamlit fixtures.

Run with Playwright's installed Chromium, or set VORASC_TEST_BROWSER to an
existing Chromium executable (local development only).
"""
from contextlib import contextmanager
from pathlib import Path
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader
import streamlit


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


@contextmanager
def serve(filename):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    # Fixtures never import the live database/application entrypoint.
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(FIXTURES / filename),
             "--server.address=127.0.0.1", f"--server.port={port}",
             "--server.headless=true", "--browser.gatherUsageStats=false"],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    raise RuntimeError("The synthetic Streamlit app exited early")
                try:
                    with urlopen(f"{url}/_stcore/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.5)
            else:
                raise RuntimeError("The synthetic Streamlit app did not start")
            yield url
        except BaseException:
            log.seek(0)
            print(log.read()[-12000:], file=sys.stderr)
            raise
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def check_directory(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url)
        directory = page.locator(".directory")
        query = directory.locator("#employee-query")
        results = directory.locator("#employee-results")
        expect(query).to_be_visible(timeout=20000)
        expect(results.locator("li")).to_have_count(1)
        query.fill("αννα")
        results.get_by_text("Άννα Δοκιμή").click()
        remove = directory.get_by_role("button", name="Διαγραφή από ευρετήριο")
        remove.click()
        expect(directory.locator(".status-confirm")).to_contain_text("Άννα Δοκιμή")
        directory.get_by_role("button", name="Ακύρωση").click()
        expect(page.get_by_text("Μεταβολές 0 · Καρτέλες 2 · Προτάσεις 1")).to_be_visible()
        remove.click()
        directory.get_by_role("button", name="Απενεργοποίηση", exact=True).click()
        expect(directory.locator("#employee-notice")).to_contain_text("Το ιστορικό διατηρήθηκε")
        expect(results.locator("li")).to_have_count(0)
        expect(page.get_by_text("Μεταβολές 1 · Καρτέλες 2 · Προτάσεις 0")).to_be_visible()
        directory.get_by_role("button", name="Ανενεργοί", exact=True).click()
        expect(query).to_have_value("αννα")
        results.get_by_text("Άννα Δοκιμή").click()
        directory.get_by_role("button", name="Επαναφορά στο ευρετήριο").click()
        directory.get_by_role("button", name="Επιβεβαίωση επαναφοράς").click()
        expect(page.get_by_text("Μεταβολές 2 · Καρτέλες 2 · Προτάσεις 1")).to_be_visible()
        expect(directory.locator("#employee-active")).to_have_attribute("aria-pressed", "true")
        expect(directory.locator("#employee-profile")).to_contain_text("Άννα Δοκιμή")
        directory.get_by_role("button", name="Επεξεργασία στοιχείων").click()
        expect(directory.locator('input[name="phone"]')).to_have_value("6900000001")
    finally:
        page.close()


def check_messages(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url + "/?crew=large&message=1")
        launch = page.get_by_role("button", name=re.compile("Προγραμματισμός από μήνυμα"))
        launch.click(timeout=20000)
        planner = page.locator("dialog.planner")
        expect(planner).to_be_visible(timeout=15000)
        assert planner.evaluate("d => d.matches(':modal') && getComputedStyle(d).animationName === 'planner-in'")
        assert planner.evaluate("d => getComputedStyle(d, '::backdrop').animationName === 'planner-in'")
        assert planner.locator("#analyze").evaluate(
            """button => {
                const actual = getComputedStyle(button);
                const app = getComputedStyle(document.querySelector(".st-key-message_planner_open button"));
                return actual.fontFamily === app.fontFamily && actual.borderRadius === app.borderRadius;
            }"""
        )
        message = planner.locator("#msg")
        message.fill("Αύριο στις 8:20 θέλουμε τρία άτομα στα Γραφεία για 1 ώρα και 20 λεπτά. "
                     "Διεύθυνση: Οδός Δείγματος 12, Πυλαία | Υπεύθυνη: Ελένη | Τηλ: +30 2310 000000")
        planner.locator("#analyze").click()
        expect(planner.locator("#existing")).to_have_value("1")
        expect(planner.locator("#first")).to_have_value("12/01/2027")
        expect(planner.locator("#count")).to_have_value("3")
        expect(planner.locator("#from")).to_have_value("08:20")
        expect(planner.locator("#until")).to_have_value("09:40")
        expect(planner.locator("#shift-length")).to_contain_text("1 ώρα και 20 λεπτά")
        expect(planner.locator("#hours")).to_have_count(0)
        expect(planner.locator("#address")).to_have_value("Οδός Δείγματος 12, Πυλαία")
        expect(planner.locator("#phone")).to_have_value("+30 2310 000000")
        expect(planner.locator("#size")).to_have_text("Ομάδα 3/3", timeout=15000)
        planner.locator("#contact").fill("Άννα")
        planner.locator("#analyze").click()
        expect(planner.locator("#size")).to_have_text("Ομάδα 3/3")
        expect(planner.locator("#contact")).to_have_value("Άννα")
        planner.locator("#clear").click()
        message.fill("Έργο: Νέο Κτίριο | Προσωπικό: 2–3 άτομα | Ημερομηνία: 15 Ιανουαρίου 2027 | Ώρα: 7 πμ με 3 μμ")
        planner.locator("#analyze").click()
        expect(planner.locator("#first")).to_have_value("15/01/2027")
        expect(planner.locator("#from")).to_have_value("07:00")
        expect(planner.locator("#until")).to_have_value("15:00")
        expect(planner.locator("#count")).to_have_value("")
        expect(planner.locator("#review")).to_be_hidden()
        message.fill("Αύριο το πρωί 5 άτομα για καθαρισμό αποθήκης.")
        planner.locator("#analyze").click()
        expect(planner.locator("#feedback")).to_contain_text("ώρα λήξης")
        expect(planner.locator("#review")).to_be_hidden()
        message.fill("Σήμερα 09:00–13:00, 5 άτομα.\nΈργο: Γραφεία\n"
                     "Διεύθυνση: Οδός Δείγματος 12\nΥπεύθυνη: Ελένη\nΤηλ. 6900000000")
        planner.locator("#analyze").click()
        expect(planner.locator("#existing")).to_have_value("1")
        expect(planner.locator("#size")).to_have_text("Ομάδα 5/5", timeout=15000)
        expect(planner.locator("#members span")).to_have_count(5)
        expect(planner.locator("#other .grey")).to_have_count(4)
        expect(planner.locator("#save")).to_be_hidden()
        planner.locator("#later").click()
        expect(planner.locator("#reply")).to_have_value(re.compile("09:15–13:15"))
        expect(planner.locator("#from")).to_have_value("09:15")
        expect(planner.locator("#until")).to_have_value("13:15")
        planner.locator("#review").click()
        expect(planner.locator("#summary")).to_contain_text("Υπάρχον έργο · Γραφεία")
        planner.locator("#contact").fill("Άννα")
        expect(planner.locator("#save")).to_be_hidden()
        planner.locator("#review").click()
        expect(planner.locator("#summary")).to_contain_text("Άννα")
        planner.locator("#save").click()
        expect(planner.locator("#status")).to_contain_text("καταχωρήθηκε στο Gantt", timeout=15000)
        expect(planner.locator("#save")).to_be_hidden()
        page.get_by_role("button", name="Επιστροφή στο Gantt").click()
        expect(page.get_by_role("dialog")).to_be_hidden()
        expect(page.get_by_text("Δοκιμή · 5 · 09:15 · Υπεύθυνος έργου — Άννα")).to_have_count(1)
        launch.click()
        expect(message).to_have_value("")
        expect(planner.locator("#confirmation")).to_be_hidden()
        planner.evaluate("""d => {
            d.addEventListener('animationend', e => {
                if (e.animationName === 'planner-out' && !e.pseudoElement) window.plannerFaded = true;
            });
        }""")
        planner.get_by_role("button", name="Κλείσιμο παραθύρου").click()
        expect(planner).to_have_count(0)
        assert page.evaluate("window.plannerFaded")
        launch.click()
        expect(message).to_be_visible()
        page.keyboard.press("Escape")
        expect(planner).to_have_count(0)
        page.emulate_media(reduced_motion="reduce")
        launch.click()
        expect(planner).to_be_visible()
        assert planner.evaluate("d => getComputedStyle(d).animationName === 'none'")
        page.mouse.click(2, 2)
        expect(planner).to_have_count(0)
        expect(page.get_by_text("Δοκιμή · 5 · 09:15")).to_have_count(1)
    finally:
        page.close()


def check_fixed_start_message(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url + "/?crew=large&message=past")
        page.get_by_role("button", name=re.compile("Προγραμματισμός από μήνυμα")).click(timeout=20000)
        planner = page.locator("dialog.planner")
        planner.locator("#msg").fill(
            "Θα θέλαμε να σας ενημερώσουμε ,ότι την Δευτέρα 21/12 έχει προγραμματιστεί "
            "καθαριότητα υαλοπινάκων της ΕΚΟ Γεωργικής Σχολής ,με ώρα έναρξης 10:30."
        )
        planner.locator("#analyze").click()
        expect(planner.locator("#project")).to_have_value("ΕΚΟ Γεωργικής Σχολής")
        expect(planner.locator("#first")).to_have_value("21/12/2026")
        expect(planner.locator("#from")).to_have_value("10:30")
        expect(planner.locator("#feedback")).to_contain_text("ημερομηνία του μηνύματος έχει περάσει")
        for field in ("count", "until"):
            expect(planner.locator(f"#{field}")).to_have_value("")
        expect(planner.locator("#review")).to_be_hidden()
        planner.locator("#open-calendar").click()
        expect(planner.locator("#calendar")).to_be_visible()
        expect(planner.locator('[data-date="2026-12-21"]')).to_be_disabled()
        planner.locator('[data-date="2026-12-28"]').click()
        expect(planner.locator("#calendar")).to_be_hidden()
        expect(planner.locator("#first")).to_have_value("28/12/2026")
        planner.locator("#analyze").click()
        expect(planner.locator("#first")).to_have_value("28/12/2026")

        planner.locator("#msg").fill(
            "Θα θέλαμε να σας ενημερώσουμε ,ότι την Δευτέρα 25/12 έχει προγραμματιστεί "
            "καθαριότητα υαλοπινάκων της ΕΚΟ Γεωργικής Σχολής ,με ώρα έναρξης 10:30."
        )
        planner.locator("#analyze").click()
        expect(planner.locator("#first")).to_have_value("25/12/2026")
        expect(planner.locator("#feedback")).to_contain_text("Παρασκευή")
        planner.locator("#open-calendar").click()
        expect(planner.locator('[data-date="2026-12-25"]')).to_have_attribute("aria-pressed", "true")
        planner.locator("#next-month").click()
        expect(planner.locator("#calendar-year")).to_have_value("2027")
        planner.locator('[data-date="2027-01-04"]').click()
        expect(planner.locator("#first")).to_have_value("04/01/2027")
        planner.locator("#count").fill("3")
        planner.locator("#until").fill("09:30")
        planner.locator("#find").click()
        expect(planner.locator("#feedback")).to_contain_text("ωράριο της ίδιας ημέρας")
        expect(planner.locator("#review")).to_be_hidden()
        planner.locator("#until").fill("13:00")
        expect(planner.locator("#shift-length")).to_contain_text("2 ώρες και 30 λεπτά")
        planner.locator("#from").fill("11:00")
        expect(planner.locator("#shift-length")).to_contain_text("2 ώρες")
        planner.locator("#find").click()
        expect(planner.locator("#size")).to_have_text("Ομάδα 3/3", timeout=15000)
    finally:
        page.close()


def check_finder(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url)
        search = page.locator(".finder .search")
        expect(search).to_be_visible(timeout=20000)
        search.click()
        expect(page.locator(".finder .summary")).to_contain_text("Δοκιμαστικό έργο", timeout=15000)
        page.locator(".finder .newMode").click()
        page.locator('input[name="custom_project"]').fill("Κτίριο Β")
        page.locator('input[name="address"]').fill("Οδός Δοκιμής 2")
        page.locator('input[name="contact_name"]').fill("Δοκιμή")
        page.locator('input[name="contact_phone"]').fill("001 234")
        page.locator(".finder .existingMode").click()
        page.locator(".finder .newMode").click()
        expect(page.locator('input[name="custom_project"]')).to_have_value("Κτίριο Β")
        search.click()
        expect(page.locator(".weekrow")).to_have_count(5, timeout=15000)
        expect(page.locator(".finder .summary")).to_contain_text("Νέο έργο · Κτίριο Β")
        project = page.locator(".chart .project-bar")
        workers = page.locator(".chart .worker-row .new")
        team = page.locator(".chart .team-bar")
        members = team.locator(".members button")
        expect(team).to_have_count(1)
        expect(team).to_contain_text("Κτίριο Β")
        expect(team).to_contain_text("08:00–12:00")
        expect(members).to_have_count(3)
        expect(workers).to_have_count(0)
        shifts = page.locator(".chart .day-shift")
        expect(shifts).to_have_count(4)
        expect(page.locator(".chart .day-track")).to_have_count(2)
        expect(page.locator(".shift-info")).to_contain_text("Στο προτεινόμενο ωράριο: 1")
        office = shifts.filter(has_text="Γραφεία")
        office.click()
        expect(page.locator(".shift-info")).to_contain_text("14:00–16:00 · Γραφεία · Άτομο 3")
        expect(members).to_have_count(3)
        page.locator(".weekrow .day").nth(1).click()
        expect(shifts).to_have_count(0)
        expect(page.locator(".shift-info")).to_contain_text("Δεν υπάρχουν άλλες βάρδιες")
        page.locator(".weekrow .day").first.click()
        expect(shifts).to_have_count(4)
        page.locator(".gantt-modes .individual").click()
        expect(shifts).to_have_count(0)
        expect(page.locator(".chart .project-row")).to_contain_text("Κτίριο Β")
        expect(project).to_have_attribute("title", re.compile("08:00–12:00"))
        expect(workers).to_have_count(3)
        expect(page.locator(".gantt-steps .earlier")).to_be_disabled()
        page.locator(".gantt-steps .later").click()
        expect(project).to_have_attribute("title", re.compile("08:15–12:15"))
        expect(workers.first).to_have_attribute("title", re.compile("08:15–12:15"))
        page.locator(".gantt-steps .earlier").click()
        chips = page.locator(".picked")
        expect(chips).to_contain_text("Άτομο 4")
        expect(chips).not_to_contain_text("Άτομο 3")
        page.locator(".weekrow .day").nth(1).click()
        expect(page.locator(".picked button")).to_have_count(2)
        expect(page.locator(".chart .incomplete")).to_contain_text("2/3")
        expect(workers).to_have_count(2)
        send = page.locator(".finder .transfer")
        expect(send).to_be_disabled()
        page.locator(".weekrow .day").first.click()
        chips.get_by_text("Άτομο 4", exact=False).click()
        page.locator(".candidates label").filter(has_text="Άτομο 3").click()
        expect(page.locator(".chart .busy")).to_have_attribute("title", re.compile("14:00–16:00"))
        page.locator(".gantt-steps .whole-day").click()
        expect(page.locator(".chart .ticks")).to_contain_text("24:00")
        for item in workers.all():
            bar, worker = project.bounding_box(), item.bounding_box()
            assert abs(bar["x"] - worker["x"]) < 1 and abs(bar["width"] - worker["width"]) < 1
            track = page.locator(".chart .project-row .track").bounding_box()
            assert abs(bar["width"] / track["width"] - 4/24) < .005
        expect(send).to_be_enabled()
        page.locator(".slots").select_option("630")
        expect(chips).to_contain_text("μη διαθέσιμος")
        expect(send).to_be_disabled()
        page.locator(".slots").select_option("480")
        expect(send).to_be_enabled()
        page.locator('.finder input[name="from"]').fill("09:00")
        expect(chips).to_contain_text("Άτομο 3")
        expect(send).to_be_disabled()
        search.click()
        expect(page.locator(".teamTitle")).to_contain_text("09:00–13:00")
        expect(page.locator('input[name="address"]')).to_have_value("Οδός Δοκιμής 2")
        page.locator('.finder input[name="notes"]').fill("Πίσω είσοδος")
        expect(send).to_be_enabled()
        expect(chips).to_contain_text("Άτομο 3")
        expect(chips).not_to_contain_text("Άτομο 4")
        send.click()
        expect(page.get_by_text("Μεταφορά 09:00–13:00 · e1, e2, e3")).to_be_visible()
        expect(page.get_by_text("Κτίριο Β | Οδός Δοκιμής 2 | 001 234 | Υπεύθυνος έργου — Δοκιμή · Πίσω είσοδος")).to_be_visible()
        page.goto(url + "/?crew=large")
        expect(search).to_be_visible(timeout=20000)
        search.click()
        expect(members).to_have_count(3)
        team.get_by_text("Άτομο 4", exact=False).click()
        expect(page.locator(".chart .incomplete")).to_contain_text("2/3")
        expect(send).to_be_disabled()
        page.locator(".candidates label").filter(has_text="Άτομο 3").click()
        page.locator('.finder input[name="count"]').fill("5")
        search.click()
        expect(members).to_have_count(5, timeout=15000)
        page.locator(".slots").select_option("750")
        expect(chips).to_contain_text("μη διαθέσιμος")
        expect(team).not_to_contain_text("Άτομο 3")
        expect(send).to_be_disabled()
        page.locator(".finder .reset").click()
        expect(team).to_contain_text("12:30–16:30")
        expect(members).to_have_count(5)
        expect(page.locator(".chart .ticks")).to_contain_text("06:00")
        expect(page.locator(".chart .ticks")).to_contain_text("22:00")
        expect(page.locator(".shift-info")).to_contain_text("Στο προτεινόμενο ωράριο: 2")
        page.locator(".gantt-steps .whole-day").click()
        expect(page.locator(".chart .ticks")).to_contain_text("24:00")

        def verify_bar():
            lane = page.locator(".team-lane").bounding_box()
            stripe = team.locator(".team-time").bounding_box()
            assert abs(stripe["x"] - lane["x"] - lane["width"] * 12.5/24) < 1
            assert abs(stripe["width"] - lane["width"] * 4/24) < 1
            grey = office.bounding_box()
            assert abs(grey["x"] - lane["x"] - lane["width"] * 14/24) < 1
            assert abs(grey["width"] - lane["width"] * 2/24) < 1
            assert all(member.is_visible() for member in members.all())
            assert page.locator(".chart").evaluate("el => el.scrollWidth <= el.clientWidth")

        verify_bar()
        page.set_viewport_size({"width": 390, "height": 844})
        verify_bar()
        page.locator(".gantt-steps .later").click()
        expect(team).to_contain_text("12:45–16:45")
        page.locator(".slots").select_option("480")
        team.get_by_text("Άτομο 4", exact=False).click()
        page.locator(".candidates label").filter(has_text="Άτομο 3").click()
        page.locator('.finder input[name="count"]').fill("7")
        search.click()
        expect(members).to_have_count(7, timeout=15000)
        expect(team).to_contain_text("Άτομο 3")
        expect(team).not_to_contain_text("Άτομο 4")
        page.locator(".gantt-modes .individual").click()
        expect(workers).to_have_count(7, timeout=15000)
        expect(chips).to_contain_text("Άτομο 3")
        expect(chips).not_to_contain_text("Άτομο 4")
        expect(page.locator(".chart .project-row")).to_contain_text("7/7")
        expect(project).to_be_visible()
        assert page.locator(".schedule").bounding_box()["width"] <= 390
        page.locator(".gantt-modes .together").click()
        expect(team).to_have_count(1)
        expect(members).to_have_count(7)
        expect(workers).to_have_count(0)
        expect(send).to_be_enabled()
        page.locator(".weekrow .day").last.click()
        expect(team).to_have_count(0)
        expect(shifts).to_have_count(1)
        expect(send).not_to_be_visible()
        page.locator(".weekrow .day").first.click()
        expect(members).to_have_count(7)
        expect(shifts).to_have_count(4)
        expect(send).to_be_enabled()
    finally:
        page.close()


def check_clock_and_scroll(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    try:
        page.goto(url + "/?case=scripts")
        clock = page.locator("#staff_pro_clock")
        expect(clock).to_be_visible(timeout=20000)
        first = clock.inner_text()
        expect(clock).not_to_have_text(first, timeout=5000)
        expect(page.locator("html")).to_have_attribute("data-staff-theme", re.compile(r"light|dark"))
        page.get_by_role("button", name="Επανεκτέλεση").click()
        expect(clock).to_have_count(1)
        first = clock.inner_text()
        expect(clock).not_to_have_text(first, timeout=5000)
        heading = page.locator("#gantt-edit-placement")
        expect(heading).not_to_be_in_viewport()
        page.get_by_role("button", name="Μετάβαση στη φόρμα").click()
        expect(heading).to_be_in_viewport(timeout=10000)
        assert heading.evaluate("(e) => parseFloat(e.style.scrollMarginBlockStart) > 0")
        if hasattr(streamlit, "iframe"):
            for title in ("vorasc_internal_clock", "vorasc_internal_placement_scroll"):
                frame = page.locator(f'iframe[title="{title}"]')
                expect(frame).to_have_count(1)
                assert frame.evaluate("(e) => e.closest('[data-testid=stElementContainer]').getBoundingClientRect().height") == 0
        print("PASS clock keeps ticking across rerun; theme bridge; real scroll; hidden embeds have no visible layout")
    finally:
        page.close()


def check_search_and_download(browser, url):
    page = browser.new_page(accept_downloads=True)
    try:
        page.goto(url + "/?case=search")
        page.get_by_text("Αναζήτηση βάρδιας", exact=True).click(timeout=20000)
        field = page.get_by_placeholder("π.χ. Μαρία ή ISOMAT")
        field.fill("μαρια δοκιμη")
        field.press("Enter")
        result = page.get_by_role("button", name=re.compile("Δοκιμή · Μαρία"))
        expect(result).to_be_visible(timeout=10000)
        expect(page.get_by_text("Full renders 1", exact=True)).to_be_visible()
        result.click()
        expect(page.get_by_text("Selected a", exact=True)).to_be_visible(timeout=10000)
        with page.expect_download(timeout=15000) as download:
            page.get_by_text("🌐 Εξαγωγή Gantt σε HTML", exact=True).click()
        html = download.value.path().read_text(encoding="utf-8")
        assert "Test chart" in html and "Private note" not in html
        print("PASS search runs in isolation, result opens on full page and deferred HTML excludes notes")
    finally:
        page.close()


def check_dee(browser, url, variant):
    page = browser.new_page(accept_downloads=True, viewport={"width": 1280, "height": 1000})
    try:
        page.goto(url + f"/?case=dee&variant={variant}")
        page.get_by_role("button", name="Άνοιγμα ΔΕΕ").click(timeout=20000)
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible(timeout=15000)
        frame = dialog.frame_locator("iframe")
        address = frame.locator('[data-bind="shop-address"]').first
        expect(address).to_have_value("Εγνατία 10", timeout=20000)
        expect(frame.locator('[data-bind="customer"]').first).to_have_value(
            "ΜΑΣΟΥΤΗΣ (259)" if variant == "masoutis" else "Δοκιμή"
        )
        address.fill("Εγνατία 12")
        for linked in frame.locator('[data-bind="shop-address"]').all():
            expect(linked).to_have_value("Εγνατία 12")

        if variant == "manifest":
            expect(frame.locator('[data-bind="manifest-time"]')).to_have_value("07:00")
        if variant == "nextstep":
            # Keep the existing crew/start-time defaults, but leave worked hours
            # (including the total) empty until the user enters actual values.
            names = frame.get_by_role("textbox", name="Ονοματεπώνυμο εργαζομένου", exact=True)
            starts = frame.get_by_role("textbox", name="Ώρα έναρξης", exact=True)
            hours = frame.get_by_role("textbox", name="Ώρες εργασίας", exact=True)
            total = frame.locator(".nextstep-hours output")
            expect(names.nth(0)).to_have_value("Δοκιμή Α")
            expect(names.nth(1)).to_have_value("Δοκιμή Β")
            expect(starts.nth(0)).to_have_value("07:00")
            for field in hours.all():
                expect(field).to_have_value("")
            expect(total).to_have_text("")
            hours.nth(0).fill("2,5")
            hours.nth(1).fill("1,75")
            expect(total).to_have_text("4,25")
            hours.nth(0).fill("")
            hours.nth(1).fill("")
            expect(total).to_have_text("")
            hours.nth(0).fill("2,5")
            hours.nth(1).fill("1,75")
            print("PASS NEXT STEP empty worked hours, manual entries and automatic total")
        if variant == "truework":
            expect(frame.locator('[data-bind="truework-time"]')).to_have_value("07:00")
            names = frame.locator('[data-bind="truework-supervisor"]')
            expect(names).to_have_value("Δοκιμή Α\nΔοκιμή Β")
            # Add an unassigned active employee through the real directory:
            # accent-insensitive lookup, no inactive suggestions, previous lines kept.
            names.fill("Δοκιμή Α\nΔοκιμή Β\nγαμμα")
            suggestions = frame.locator("#staff-suggestions [role=option]")
            expect(suggestions).to_have_count(1)
            expect(suggestions.first).to_have_text("Δοκιμή Γάμμα")
            suggestions.first.click()
            expect(names).to_have_value("Δοκιμή Α\nΔοκιμή Β\nΔοκιμή Γάμμα\n")
            # Manual edits and names selected from the directory must both survive PDF export.
            names.fill("Δοκιμή Α\nΧειροκίνητο Β\nΔοκιμή Γάμμα")
            with tempfile.TemporaryDirectory() as folder:
                with page.expect_download(timeout=20000) as downloaded:
                    frame.locator("#fillable-pdf-button").click()
                target = Path(folder) / "synthetic.pdf"
                downloaded.value.save_as(target)
                fields = PdfReader(target).get_fields()
                assert len(fields) == 15
                values = [field.get("/V") for field in fields.values()]
                name_field = fields["Ονοματεπώνυμο υπευθύνου"]
                assert name_field["/V"] == "Δοκιμή Α\nΧειροκίνητο Β\nΔοκιμή Γάμμα"
                assert name_field["/Ff"] & (1 << 12)  # AcroForm multiline flag
                assert not name_field["/Ff"] & 1  # not read-only
                assert "Εγνατία 12" in values
                assert "07:00" in values
            print("PASS TRUEWORK bar crew, active directory suggestions, manual edits and 15 editable PDF fields")

        # Verify the real print handler without sending anything to a printer.
        body = frame.locator("body")
        body.evaluate("(e) => { e.ownerDocument.defaultView.print = () => { e.dataset.printChecked = 'yes'; }; }")
        frame.locator("#print-button").click()
        expect(body).to_have_attribute("data-print-checked", "yes", timeout=10000)
        height = dialog.locator("iframe").evaluate("(e) => e.getBoundingClientRect().height")
        assert height == 680, height
        print(f"PASS {variant}: dialog, editable linked address, printable fields, iframe height 680")
    finally:
        page.close()


def check_gantt(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url)
        # This is the existing click_detector component, not a mock HTML bridge.
        frame = page.frame_locator("iframe").first
        frame.get_by_text("bar-a · Έργο · Α, Β", exact=True).click(timeout=20000)
        expect(page.get_by_text("Αλλαγή Ημερομηνίας", exact=True)).to_be_visible(timeout=20000)
        page.get_by_role("textbox", name="Παρατηρήσεις (Προαιρετικό)", exact=True).fill("Δοκιμή συμβατότητας")
        page.get_by_role("button", name="💾 Αποθήκευση", exact=True).click()
        expect(page.get_by_text("Δοκιμαστικές αποθηκεύσεις: 1", exact=True)).to_be_visible(timeout=15000)
        print("PASS real Gantt click detector opens edit form and calls in-memory save exactly once")
    finally:
        page.close()


def check_gantt_daily_availability(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url)
        frame = page.frame_locator("iframe").first
        first = frame.locator("[data-gantt-day='2026-11-16']")
        second = frame.locator("[data-gantt-day='2026-11-17']")
        first_switch = first.get_by_role("switch", name="Επεξεργασία διαθεσιμότητας, 16/11/2026")
        second_switch = second.get_by_role("switch", name="Επεξεργασία διαθεσιμότητας, 17/11/2026")
        first_button = first.locator("[data-gantt-daily]")
        second_button = second.locator("[data-gantt-daily]")
        expect(first_switch).to_have_attribute("aria-checked", "false", timeout=20000)
        expect(first_button).to_be_hidden()
        expect(second_button).to_be_hidden()
        first_switch.click()
        expect(first_button).to_be_visible()
        expect(first_switch).to_have_css("outline-style", "none")
        expect(second_button).to_be_hidden()
        first.locator(".gantt-day-heading time").click()
        expect(first_switch).to_have_attribute("aria-checked", "false")
        expect(first_button).to_be_hidden()
        first_switch.press("Space")
        expect(first_switch).to_have_css("outline-style", "solid")
        expect(first_button).to_be_visible()
        first_switch.press("Escape")
        expect(first_button).to_be_hidden()
        first_switch.click()
        second_switch.click()
        expect(second_button).to_be_visible()
        expect(first_switch).to_have_attribute("aria-checked", "false")
        expect(first_button).to_be_hidden()
        first_switch.click()
        first_button.click()
        dialog = page.locator("dialog.daily-availability-dialog")
        expect(dialog.get_by_text("Άννα · 16/11/2026")).to_be_visible(timeout=20000)
        assert dialog.evaluate("d => d.matches(':modal') && getComputedStyle(d).animationName === 'daily-availability-in'")
        expect(dialog.get_by_text("Έργο δοκιμής · 16/11 · 13:00–17:00")).to_be_visible()
        dialog.evaluate("""d => d.addEventListener('animationstart', e => {
            if (e.animationName === 'daily-availability-out') window.dailyAvailabilityFadedOut = true;
        })""")
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        assert page.evaluate("window.dailyAvailabilityFadedOut === true")
        expect(first.locator(".mygantt-bar")).to_contain_text("Άννα", ignore_case=True)
        first_button.click()
        reason = dialog.get_by_role("textbox", name="Λόγος (μία λέξη)")
        remove = dialog.get_by_role("button", name="Δήλωση και αφαίρεση", exact=True)
        reason.fill("Δύο λέξεις")
        remove.click()
        expect(dialog.get_by_text("Γράψε τον λόγο με μία λέξη.")).to_be_visible()
        reason.fill("Ραντεβού")
        remove.click()
        expect(first.locator(".gantt-staff-unavailable")).to_contain_text("(Ραντεβού)", timeout=15000)
        expect(first.locator(".mygantt-bar")).to_contain_text("ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ")
        expect(first.locator(".mygantt-bar")).to_contain_text("Έργο δοκιμής", ignore_case=True)
        expect(second.locator(".gantt-staff-available")).to_contain_text("Άννα")
        expect(second.get_by_text("(Ραντεβού)", exact=True)).to_have_count(0)
        expect(first_switch).to_have_attribute("aria-checked", "true")
        page.get_by_text("Δοκιμή έξω από το διάγραμμα", exact=True).click()
        expect(first_button).to_be_hidden()
        expect(first_switch).to_have_attribute("aria-checked", "false")
        expect(first.get_by_text("(Ραντεβού)", exact=True)).to_be_visible()
        first_switch.press("Space")
        first_button.click()
        expect(reason).to_have_value("Ραντεβού")
        reason.fill("Κώλυμα")
        submit = dialog.get_by_role("button", name="Αποθήκευση", exact=True)
        submit.click()
        expect(first.locator(".gantt-staff-unavailable")).to_contain_text("(Κώλυμα)")
        first_button.click()
        label = "Δεν μπορεί να δουλέψει αυτή την ημέρα"
        dialog.get_by_role("checkbox", name=label).uncheck()
        expect(dialog.get_by_role("checkbox", name=label)).not_to_be_checked()
        submit.click()
        expect(first.locator(".gantt-staff-available")).to_contain_text("Άννα")
        expect(first.get_by_text("(Κώλυμα)", exact=True)).to_have_count(0)
        expect(first.locator(".mygantt-bar")).to_contain_text("ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ")
        print("PASS HTML availability dialog fades, previews released shifts and keeps the work bar unassigned")
    finally:
        page.close()


def check_gantt_shift_badges(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        page.goto(url + "/?shift_badges=1")
        frame = page.frame_locator("iframe").first
        lead = frame.locator("#bar-morning1 .gantt-shift-strip")
        expect(lead.get_by_text("=2", exact=True)).to_be_visible(timeout=20000)
        for bar_id, kind in (
            ("morning1", "Πρωινή"),
            ("noon", "Μεσημεριανή"),
            ("evening", "Βραδινή"),
        ):
            badge = frame.locator(f"#bar-{bar_id} .gantt-shift-badge[data-kind='{kind}']").first
            icon = badge.locator(".gantt-shift-icon")
            expect(icon).to_be_visible()
            expect(icon).to_have_css("border-radius", "50%")
            expect(icon.locator("svg")).to_have_css("fill", "none")
            assert icon.evaluate("""icon => {
                const logo = icon.getBoundingClientRect();
                const bar = icon.closest('.mygantt-bar').getBoundingClientRect();
                return logo.top >= bar.top && logo.top - bar.top < 6
                    && logo.left >= bar.left && logo.left - bar.left < 8
                    && logo.right <= bar.right && logo.bottom <= bar.bottom
                    && icon.querySelector('svg').getBBox().width > 0;
            }""")
        expect(lead.locator(".gantt-shift-icon").first).to_have_css("width", "26px")
        other_site = frame.locator("#bar-other-site")
        expect(other_site.locator(".gantt-shift-icon")).to_be_visible()
        expect(other_site.locator(".gantt-shift-badge")).to_have_count(1)
        assert other_site.locator(".gantt-preview-template").evaluate(
            """preview => [...preview.content.querySelectorAll('dt')].map(term => term.textContent)"""
        ) == ["Κοινό έργο", "Διεύθυνση", "Βάρδια", "Προσωπικό"]
        expect(lead).not_to_contain_text("Κοινές")
        expect(lead).not_to_contain_text("Μεσημεριανή")
        assert lead.evaluate("""strip => Math.abs(strip.firstElementChild.getBoundingClientRect().left
                                                  - strip.getBoundingClientRect().left) < 1
                                      && strip.getBoundingClientRect().left
                                         - strip.parentElement.getBoundingClientRect().left < 8""")
        expect(frame.locator("#bar-morning1 .gantt-bar-content")).to_have_css("text-align", "center")
        assert lead.evaluate("""strip => {
            const content = strip.parentElement.querySelector('.gantt-bar-content');
            const range = document.createRange();
            range.selectNodeContents(content);
            const boxes = () => [content.getBoundingClientRect(), ...range.getClientRects()]
                .map(rect => [rect.x, rect.y, rect.width, rect.height]);
            const withShift = boxes();
            strip.style.display = 'none';
            const withoutShift = boxes();
            strip.style.removeProperty('display');
            return JSON.stringify(withShift) === JSON.stringify(withoutShift);
        }""")
        short = frame.locator("#bar-short .gantt-shift-strip")
        expect(short.locator(".gantt-shift-icon").or_(
            short.locator(".gantt-shift-edge")
        ).filter(visible=True)).to_be_visible()
        manual = frame.locator("#bar-manual")
        expect(manual).to_contain_text("ΈΡΓΟ ΠΡΩΙΝΟ")
        expect(manual.locator(".gantt-shift-strip")).to_have_count(0)
        print("PASS Gantt linked shift icons sit inside the top-left corner and keep the bar text centered")
    finally:
        page.close()


def main():
    with sync_playwright() as playwright:
        executable = os.environ.get("VORASC_TEST_BROWSER")
        launch = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if executable:
            launch["executable_path"] = executable
        browser = playwright.chromium.launch(**launch)
        try:
            with serve("streamlit_embed_app.py") as url:
                check_clock_and_scroll(browser, url)
                check_search_and_download(browser, url)
                for variant in ("masoutis", "general", "manifest", "nextstep", "truework"):
                    check_dee(browser, url, variant)
            with serve("gantt_forms_app.py") as url:
                check_gantt(browser, url)
            with serve("gantt_daily_availability_app.py") as url:
                check_gantt_daily_availability(browser, url)
                check_gantt_shift_badges(browser, url)
            with serve("directory_app.py") as url:
                check_directory(browser, url)
            with serve("finder_app.py") as url:
                check_finder(browser, url)
                check_messages(browser, url)
                check_fixed_start_message(browser, url)
        finally:
            browser.close()
    print(f"Streamlit {streamlit.__version__}: all browser compatibility checks passed")


if __name__ == "__main__":
    main()
