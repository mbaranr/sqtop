from datetime import datetime

from sqtop import demo, fmt
from sqtop.app import DetailScreen, Snapshot, SortedTable, SqtopApp
from sqtop.slurm import SlurmError, parse_sinfo, parse_squeue


class FixedSource:
    def __init__(self, fail=False):
        self.fail = fail

    def fetch(self):
        if self.fail:
            raise SlurmError("squeue: boom")
        jobs = parse_squeue(demo.squeue_text(seed=7))
        return Snapshot(jobs, parse_sinfo(demo.sinfo_text(seed=7)), datetime.now(),
                        demo.sessions(jobs), demo.mem_used(jobs))

    def detail(self, job_id):
        return f"JobId={job_id}"


async def _loaded(pilot):
    for _ in range(50):
        await pilot.pause(0.05)
        if pilot.app.snapshot is not None:
            return


async def test_app_renders_and_filters():
    app = SqtopApp(FixedSource(), interval=60, me="alice")
    async with app.run_test(size=(180, 50)) as pilot:
        await _loaded(pilot)
        jobs = app.query_one("#jobs")
        users = app.query_one("#users")
        total_rows = jobs.row_count
        assert total_rows > 0
        assert users.row_count == len({j.user for j in app.snapshot.jobs})

        await pilot.press("a")  # expand arrays: one row per job
        assert jobs.row_count == len(app.snapshot.jobs)
        await pilot.press("a")

        await pilot.press("m")  # only mine
        assert all(r.job.user == "alice" for r in jobs.items.values())
        await pilot.press("escape")
        assert jobs.row_count == total_rows

        await pilot.press("slash", "s", "w", "e", "e", "p")  # letters go to the input
        assert app.text_filter == "sweep"
        assert app.state_filter == "all"
        assert all("sweep" in r.job.name for r in jobs.items.values())
        await pilot.press("enter", "escape")
        assert app.text_filter == "" and jobs.row_count == total_rows

        await pilot.press("s")  # running only
        assert all(r.job.is_active for r in jobs.items.values())


async def test_select_user_filters_jobs():
    app = SqtopApp(FixedSource(), interval=60, me="alice")
    async with app.run_test(size=(180, 50)) as pilot:
        await _loaded(pilot)
        users = app.query_one("#users")
        users.focus()
        await pilot.press("enter")
        first = app.user_filter
        assert first is not None
        assert {r.job.user for r in app.query_one("#jobs").items.values()} == {first}


async def test_fetch_error_is_shown():
    app = SqtopApp(FixedSource(fail=True), interval=60)
    async with app.run_test() as pilot:
        await pilot.pause(0.3)
        assert app.last_error == "squeue: boom"
        assert "boom" in app.sub_title


async def test_claude_sessions_shown_filtered_and_detailed():
    app = SqtopApp(FixedSource(), interval=60, me="alice")
    async with app.run_test(size=(200, 50)) as pilot:
        await _loaded(pilot)
        jobs = app.query_one("#jobs", SortedTable)
        title = demo.DEMO_SESSIONS[0].title
        assert any(app.session_of(r.job) for r in jobs.items.values())

        await pilot.press("slash", *"carry")
        rows = list(jobs.items.values())
        assert rows and all(app.session_of(r.job).title == title for r in rows)
        assert str(jobs.get_cell_at((0, list(jobs.columns).index("session")))) == title

        await pilot.press("enter", "enter")  # leave the filter box, open the job
        for _ in range(20):
            await pilot.pause(0.05)
            if isinstance(app.screen, DetailScreen):
                break
        body = app.screen._body
        assert f"claude --resume {demo.DEMO_SESSIONS[0].id}" in body
        assert "JobId=" in body  # the scontrol text follows


async def test_used_memory_shown_for_running_jobs_only():
    app = SqtopApp(FixedSource(), interval=60, me="alice")
    async with app.run_test(size=(200, 50)) as pilot:
        await _loaded(pilot)
        jobs = app.query_one("#jobs", SortedTable)
        col = list(jobs.columns).index("used")
        seen = 0
        for i, row in enumerate(jobs.items.values()):
            cell = str(jobs.get_cell_at((i, col)))
            if row.job.state == "R":
                assert cell == fmt.mem(app.snapshot.mem_used[row.job.job_id])
                seen += 1
            else:
                assert cell == ""
        assert seen


async def test_refresh_keeps_horizontal_scroll():
    app = SqtopApp(FixedSource(), interval=60, me="alice")
    async with app.run_test(size=(80, 40)) as pilot:  # narrower than the columns
        await _loaded(pilot)
        jobs = app.query_one("#jobs", SortedTable)
        assert jobs.max_scroll_x > 0
        jobs.scroll_to(x=30, animate=False)
        await pilot.pause()
        app._apply(app.source.fetch())  # what a timed refresh does
        await pilot.pause()
        assert jobs.scroll_x == 30
