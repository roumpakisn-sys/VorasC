import asyncio
from datetime import date
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import gantt_live_sync
from placement_hours import monthly_employee_hours


OLD = "2026-11-19T11:00:00Z"
CHANGED = "2026-11-19T13:01:01+02:00"
CURRENT = "2026-11-19T11:01:02Z"


class AppRerun(Exception):
    pass


class GanttLiveSyncTests(unittest.TestCase):
    def setUp(self):
        self.marker = gantt_live_sync.ChangeMarker()
        marker_patch = patch.object(gantt_live_sync, "_marker", self.marker)
        marker_patch.start()
        self.addCleanup(marker_patch.stop)
        self.rest_jobs = []
        worker_patch = patch.object(
            gantt_live_sync, "Thread",
            side_effect=lambda *, target, args, daemon: SimpleNamespace(
                start=lambda: self.rest_jobs.append((target, args)),
            ),
        )
        worker_patch.start()
        self.addCleanup(worker_patch.stop)

    def finish_rest_check(self):
        target, args = self.rest_jobs.pop(0)
        target(*args)

    def client(self, changed_at):
        client = Mock()
        self.query = client.table.return_value.select.return_value.eq.return_value.limit.return_value
        self.query.execute.return_value.data = [{"last_changed_at": changed_at}]
        return client

    def view(self, synced_through):
        fragments = []

        def fragment(**_):
            def register(function):
                fragments.append(function)
                return function
            return register

        return SimpleNamespace(
            session_state={"last_sync_time": synced_through, "skip_remote_sync_once": True},
            fragment=fragment,
            fragments=fragments,
            caption=Mock(),
            button=Mock(return_value=False),
            rerun=Mock(side_effect=AppRerun),
        )

    def change(self, stamp=CHANGED, row_id="global"):
        self.marker.receive({"data": {"record": {"id": row_id, "last_changed_at": stamp}}})

    def test_realtime_signal_reaches_sessions_before_next_shared_rest_check(self):
        client = self.client(OLD)
        self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
        self.change(row_id="other")
        self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
        self.change()
        self.change(stamp=OLD)
        self.assertIsNotNone(gantt_live_sync.pending_revision(client, OLD))
        self.assertIsNone(gantt_live_sync.pending_revision(client, CURRENT))
        self.query.execute.assert_not_called()
        self.assertEqual(len(self.rest_jobs), 1)
        self.finish_rest_check()
        self.query.execute.assert_called_once()

    def test_rest_check_recovers_without_blocking_or_overlapping(self):
        client = self.client(OLD)
        with patch.object(gantt_live_sync, "monotonic", side_effect=[100, 109, 110, 111, 112]):
            self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
            self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
            self.assertEqual(len(self.rest_jobs), 1)
            self.query.execute.assert_not_called()
            self.finish_rest_check()

            self.query.execute.return_value.data = [{"last_changed_at": CHANGED}]
            self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
            self.assertIsNone(gantt_live_sync.pending_revision(client, OLD))
            self.assertEqual(len(self.rest_jobs), 1)
            self.finish_rest_check()
            self.assertIsNotNone(gantt_live_sync.pending_revision(client, OLD))
        self.assertEqual(self.query.execute.call_count, 2)

    def test_healthy_socket_reduces_shared_reads_and_disconnect_restores_fallback(self):
        client = self.client(OLD)
        with patch.object(gantt_live_sync, "monotonic", return_value=100) as clock:
            self.marker._set_subscribed(True)
            for tick in range(100, 160, 3):
                clock.return_value = tick
                for _ in range(2):
                    self.marker.latest(client)
                if self.rest_jobs:
                    self.finish_rest_check()
            self.assertEqual(self.query.execute.call_count, 2)
            self.change()
            self.assertIsNotNone(gantt_live_sync.pending_revision(client, OLD))
            self.marker._set_subscribed(False)
            self.marker.latest(client)
            self.finish_rest_check()
            clock.return_value += 9
            self.marker.latest(client)
            self.finish_rest_check()
            self.assertEqual(self.query.execute.call_count, 4)

    def test_subscribes_to_sync_row_and_closes_on_channel_error(self):
        realtime = Mock()
        channel = realtime.channel.return_value
        channel.on_postgres_changes.return_value = channel
        realtime.close = AsyncMock()
        realtime.set_auth = AsyncMock()

        async def subscribe(status):
            status("SUBSCRIBED", None)
            self.assertTrue(self.marker._subscribed)
            self.change()
            status("CHANNEL_ERROR", None)

        channel.subscribe = AsyncMock(side_effect=subscribe)
        factory = AsyncMock(return_value=SimpleNamespace(realtime=realtime))
        with patch.dict(sys.modules, supabase=SimpleNamespace(acreate_client=factory)):
            with patch.object(gantt_live_sync.asyncio, "sleep", side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(self.marker._listen_with_retry("https://example.test", "sb_secret_test"))
        channel.on_postgres_changes.assert_called_once_with(
            "*", schema="public", table="app_sync_state", filter="id=eq.global",
            callback=self.marker.receive,
        )
        realtime.set_auth.assert_awaited_once_with(None)
        realtime.close.assert_awaited_once()
        self.assertFalse(self.marker._subscribed)

    def test_open_hours_report_refreshes_after_a_remote_save_with_filters_intact(self):
        st = self.view(OLD)
        work_date = date(2026, 11, 9)
        selection = ("worker", 2026, 11)
        assignment = dict(id="a", employeeId="worker", projectId="p", date=work_date,
                          startTime="08:00", endTime="10:00")
        st.session_state["selection"] = selection
        st.session_state["assignments"] = [assignment]
        display = []

        def build(*, first_render):
            employee, year, month = st.session_state["selection"]
            totals, _ = monthly_employee_hours(st.session_state["assignments"], (employee,), year, month)
            return lambda: display.append((employee, year, month, totals[employee]))

        def sync(*, silent):
            self.assertTrue(silent)
            st.session_state["assignments"] = [dict(assignment, endTime="11:00")]
            st.session_state["last_sync_time"] = CURRENT

        rebuild = Mock()
        with patch.dict(sys.modules, streamlit=st, database=SimpleNamespace(sync_data_incremental=sync),
                        utils=SimpleNamespace(rebuild_schedule_indexes=rebuild)):
            gantt_live_sync.render_live_view(self.client(OLD), build=build, refresh=gantt_live_sync.refresh_schedule)
            self.change()
            st.fragments[0]()
            st.fragments[0]()
        self.assertEqual(display, [(*selection, 2.0), (*selection, 3.0), (*selection, 3.0)])
        self.assertEqual(st.session_state["selection"], selection)
        rebuild.assert_called_once()
        st.rerun.assert_not_called()

    def test_viewer_rebuilds_snapshot_once_without_reloading_page(self):
        client = self.client(OLD)
        viewer = self.view(OLD)
        before, after = Mock(), Mock()
        build = Mock(side_effect=[before, after])

        def refresh():
            viewer.session_state["last_sync_time"] = CURRENT

        with patch.dict(sys.modules, streamlit=viewer):
            gantt_live_sync.render_live_view(client, build=build, refresh=refresh)
            self.change()
            viewer.fragments[0]()
            viewer.fragments[0]()
        self.assertEqual(build.call_count, 2)
        before.assert_called_once()
        self.assertEqual(after.call_count, 2)
        viewer.rerun.assert_not_called()
        viewer.button.assert_not_called()

    def test_failed_viewer_update_preserves_chart_and_offers_refresh(self):
        client = self.client(CHANGED)
        self.change()
        viewer = self.view(OLD)
        chart = Mock()
        build = Mock(return_value=chart)
        refresh = Mock()
        with patch.dict(sys.modules, streamlit=viewer):
            gantt_live_sync.render_live_view(client, build=build, refresh=refresh)
            refresh.assert_not_called()
            viewer.fragments[0]()
            viewer.fragments[0]()
        build.assert_called_once_with(first_render=True)
        refresh.assert_called_once()
        self.assertEqual(chart.call_count, 3)
        viewer.rerun.assert_not_called()
        self.assertEqual(viewer.button.call_count, 2)

    def test_editor_keeps_selected_bar_then_applies_pending_revision_when_idle(self):
        client = self.client(OLD)
        editor = self.view(OLD)
        editor.session_state["selected_bar"] = "bar-a"
        before, after = Mock(), Mock()
        build = Mock(side_effect=[before, after])
        refresh = Mock(side_effect=lambda: editor.session_state.update(last_sync_time=CURRENT))

        with patch.dict(sys.modules, streamlit=editor):
            gantt_live_sync.render_live_view(
                client, build=build, refresh=refresh,
                can_refresh=lambda: not editor.session_state.get("selected_bar"),
            )
            self.change()
            editor.fragments[0]()
            refresh.assert_not_called()
            self.assertEqual(editor.button.call_count, 1)
            self.assertEqual(before.call_count, 2)

            editor.session_state.pop("selected_bar")
            editor.fragments[0]()
            editor.fragments[0]()

        refresh.assert_called_once()
        self.assertEqual(after.call_count, 2)
        editor.rerun.assert_not_called()
        self.assertEqual(editor.button.call_count, 1)

    def test_commit_after_cursor_is_delivered_even_if_write_started_before_it(self):
        self.marker.receive({"data": {
            "commit_timestamp": CURRENT,
            "record": {"id": "global", "last_changed_at": OLD},
        }})
        client = self.client(OLD)
        self.assertIsNotNone(gantt_live_sync.pending_revision(client, CHANGED))
        self.assertIsNotNone(gantt_live_sync.pending_revision(client, None))

    def test_two_open_views_apply_changes_in_both_directions(self):
        client = self.client(OLD)
        viewer, editor = self.view(OLD), self.view(OLD)
        builds = [Mock(return_value=Mock()), Mock(return_value=Mock())]
        sessions = (viewer, editor)

        for st, build in zip(sessions, builds):
            def refresh(st=st):
                st.session_state["last_sync_time"] = self.marker.latest(client).isoformat()

            with patch.dict(sys.modules, streamlit=st):
                gantt_live_sync.render_live_view(client, build=build, refresh=refresh)

        self.change(CHANGED)
        editor.session_state["last_sync_time"] = CHANGED
        viewer.fragments[0]()
        editor.fragments[0]()
        self.change(CURRENT)
        viewer.session_state["last_sync_time"] = CURRENT
        viewer.fragments[0]()
        editor.fragments[0]()

        for st, build in zip(sessions, builds):
            self.assertEqual(
                gantt_live_sync._parse_timestamp(st.session_state["last_sync_time"]),
                gantt_live_sync._parse_timestamp(CURRENT),
            )
            self.assertEqual(build.call_count, 2)
            st.rerun.assert_not_called()

    def test_maintenance_review_follows_the_confirmed_live_chart_snapshot(self):
        try:
            import gantt_live_view as live_view
        except ModuleNotFoundError as exc:
            if exc.name not in ("streamlit", "st_click_detector", "pandas"):
                raise
            self.skipTest("Install the Gantt UI test dependencies")
        from contextlib import nullcontext
        from copy import deepcopy
        from test_ui_storage import State

        client = self.client(OLD)
        monday = date(2026, 11, 16)
        # Finding outside the selected week must still be visible, just as
        # in Management. Filters must never hide a data integrity finding.
        shift = {"id": "one", "date": date(2026, 12, 18), "projectId": "p1",
                 "employeeId": "e", "startTime": "09:00", "endTime": "12:00", "notes": ""}
        projects = [{"id": "p1", "name": "EVEREST"}, {"id": "p2", "name": "EVEREST"}]
        assignments = [shift, {**shift, "id": "two"}]
        st = self.view(OLD)
        st.session_state = State(st.session_state, assignments=assignments, projects=projects,
                                 employees=[{"id": "e", "name": "Δοκιμή"}], recurring_patterns=[],
                                 clicked_key="editing")
        st.expander = Mock(side_effect=lambda *a, **k: nullcontext())
        st.dataframe = Mock()
        original = deepcopy((assignments, projects))

        def complete_sync():
            st.session_state.assignments = [shift]
            st.session_state.projects = [projects[0]]
            st.session_state.last_sync_time = CURRENT
            return True

        refresh = Mock(side_effect=complete_sync)
        with (
            patch.object(live_view, "st", st),
            patch.object(live_view.utils, "supabase", client),
            patch.object(live_view, "week_data", return_value=({}, {}, [])) as week_data,
            patch.object(live_view, "stadium_absences", return_value=()),
            patch.object(live_view.gantt_notes, "chart_notes", return_value={}),
            patch.object(live_view, "render_desktop_chart", return_value=None) as chart,
            patch.object(live_view.gantt_html, "build_html_gantt", return_value="<div>chart</div>"),
            patch.object(live_view.gantt_export, "render_gantt_exports"),
            patch.object(live_view.maintenance, "build_review", wraps=live_view.maintenance.build_review) as build_review,
            patch.object(live_view.maintenance, "draw_review", wraps=live_view.maintenance.draw_review) as draw_review,
            patch.object(gantt_live_sync, "refresh_schedule", refresh),
            patch.dict(sys.modules, streamlit=st),
        ):
            live_view.render(monday, 1, 700, None, search_prefix="gantt", detector_key="chart",
                             desktop=True, initial_week=({}, {}, []), maintenance_review=True,
                             can_refresh=lambda: not st.session_state.get("clicked_key"))
            self.assertEqual(st.expander.call_count, 2)
            self.assertEqual(draw_review.call_args.args[0]["shift_rows"][0]["Ημερομηνία"], "18/12/2026")
            self.assertEqual(draw_review.call_args.args[0]["project_groups"], 1)
            self.assertEqual((assignments, projects), original)

            # An idle fragment tick reuses the already built review.
            st.fragments[0]()
            build_review.assert_called_once()

            # An incoming revision waits while the edit form is open.
            self.change()
            st.fragments[0]()
            refresh.assert_not_called()
            self.assertEqual(draw_review.call_args.args[0]["project_groups"], 1)
            st.session_state.clicked_key = None
            before = st.expander.call_count
            st.fragments[0]()
            st.fragments[0]()
            refresh.assert_called_once()
            self.assertEqual(build_review.call_count, 2)
            self.assertEqual(draw_review.call_args.args[0]["shift_rows"], [])
            self.assertEqual(draw_review.call_args.args[0]["project_rows"], [])
            self.assertEqual(st.expander.call_count, before)
            week_data.assert_called_once()
            self.assertEqual(chart.call_count, 5)
            self.assertEqual(st.session_state.assignments, [shift])
            st.rerun.assert_not_called()

    def test_maintenance_review_not_rendered_for_viewer_or_presentation_mode(self):
        try:
            import gantt_live_view as live_view
        except ModuleNotFoundError as exc:
            if exc.name not in ("streamlit", "st_click_detector", "pandas"):
                raise
            self.skipTest("Install the Gantt UI test dependencies")
        from test_ui_storage import State

        monday = date(2026, 11, 16)
        for enabled, presentation in ((False, False), (True, True)):
            with self.subTest(enabled=enabled, presentation=presentation):
                st = self.view(OLD)
                st.session_state = State(st.session_state, assignments=[], projects=[], employees=[])
                with (
                    patch.object(live_view, "st", st),
                    patch.object(live_view.utils, "supabase", None),
                    patch.object(live_view, "stadium_absences", return_value=()),
                    patch.object(live_view.gantt_notes, "chart_notes", return_value={}),
                    patch.object(live_view, "render_desktop_chart", return_value=None),
                    patch.object(live_view.gantt_html, "build_html_gantt", return_value="<div>chart</div>"),
                    patch.object(live_view.gantt_export, "render_gantt_exports"),
                    patch.object(live_view.maintenance, "build_review") as build_review,
                    patch.object(live_view.maintenance, "draw_review") as draw_review,
                    patch.dict(sys.modules, streamlit=st),
                ):
                    live_view.render(monday, 1, 700, None, search_prefix="gantt", detector_key="chart",
                                     desktop=True, initial_week=({}, {}, []), maintenance_review=enabled,
                                     presentation_mode=presentation)
                build_review.assert_not_called()
                draw_review.assert_not_called()

    def test_drag_modes_rebuild_using_the_latest_week_and_clear_chart_caches(self):
        try:
            import gantt_live_view as live_view
        except ModuleNotFoundError as exc:
            if exc.name not in ("streamlit", "st_click_detector", "pandas"):
                raise
            self.skipTest("Install the Gantt UI test dependencies")
        from test_ui_storage import State

        client = self.client(OLD)
        monday = date(2026, 11, 16)
        old_groups, new_groups = {"old": {}}, {"new": {}}
        for token in ("staff_drag_token", "time_drag_token"):
            with self.subTest(token=token):
                st = self.view(OLD)
                st.session_state = State(
                    st.session_state, assignments=[], employees=[],
                    gantt_stadium_absences=(monday, ()),
                )
                note_cache = live_view.gantt_notes.CACHE_KEY
                st.session_state[note_cache] = (monday, [])
                clicked = Mock()

                def complete_sync():
                    st.session_state["last_sync_time"] = CURRENT
                    return True

                refresh = Mock(side_effect=complete_sync)
                with (
                    patch.object(live_view, "st", st),
                    patch.object(live_view.utils, "supabase", client),
                    patch.object(live_view, "week_data", return_value=({}, new_groups, [])) as week_data,
                    patch.object(live_view, "stadium_absences", return_value=()),
                    patch.object(live_view.gantt_notes, "chart_notes", return_value={}),
                    patch.object(live_view, "render_desktop_chart", return_value="bar-click"),
                    patch.object(live_view.gantt_html, "build_html_gantt", return_value="<div>chart</div>") as html,
                    patch.object(live_view.gantt_export, "render_gantt_exports"),
                    patch.object(live_view.gantt_staff_transfer, "render_transfer"),
                    patch.object(gantt_live_sync, "refresh_schedule", refresh),
                    patch.dict(sys.modules, streamlit=st),
                ):
                    live_view.render(
                        monday, 1, 700, None, search_prefix="gantt", detector_key="chart",
                        desktop=True, initial_week=({}, old_groups, []), on_click=clicked,
                        **{token: "drag-token"},
                    )
                    self.change()
                    st.fragments[0]()
                    st.fragments[0]()

                week_data.assert_called_once()
                refresh.assert_called_once()
                self.assertEqual([call.args[0] for call in html.call_args_list], [old_groups, new_groups])
                self.assertEqual(clicked.call_args.args[2], new_groups)
                self.assertNotIn(note_cache, st.session_state)
                self.assertNotIn("gantt_stadium_absences", st.session_state)
                st.rerun.assert_not_called()
