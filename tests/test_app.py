from datetime import datetime

from sqtop import demo
from sqtop.app import Snapshot, SqtopApp
from sqtop.slurm import SlurmError, parse_sinfo, parse_squeue


class FixedSource:
    def __init__(self, fail=False):
        self.fail = fail

    def fetch(self):
        if self.fail:
            raise SlurmError("squeue: boom")
        return Snapshot(parse_squeue(demo.squeue_text(seed=7)),
                        parse_sinfo(demo.sinfo_text(seed=7)), datetime.now())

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
