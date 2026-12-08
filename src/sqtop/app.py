"""The terminal UI: a cluster summary, per-user and per-node tables, and every job."""

from __future__ import annotations

import getpass
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Header, Input, Static

from . import demo, fmt, slurm
from .claude import Session, SessionIndex
from .slurm import Job, Node, SlurmError
from .stats import ClusterStats, Row, UserStats, cluster_stats, group_rows, user_stats

# --- data sources ----------------------------------------------------------


@dataclass
class Snapshot:
    jobs: list[Job]
    nodes: list[Node]
    at: datetime
    sessions: dict[str, Session] = field(default_factory=dict)  # by array job id
    mem_used: dict[str, int] = field(default_factory=dict)  # MB, by raw job id


class SlurmSource:
    def __init__(self, partition: str | None = None, me: str | None = None,
                 sessions: SessionIndex | None = None):
        self.partition = partition
        self.me = me or getpass.getuser()
        self.sessions = sessions or SessionIndex()

    def fetch(self) -> Snapshot:
        jobs = slurm.fetch_jobs(self.partition)
        return Snapshot(
            jobs,
            slurm.fetch_nodes(self.partition),
            datetime.now(),
            self.sessions.sessions_for(jobs, self.me),
            self.mem_used(jobs),
        )

    def mem_used(self, jobs: list[Job]) -> dict[str, int]:
        # sstat answers only for our own jobs; asking about others' fails.
        ids = [j.job_id for j in jobs if j.state == "R" and j.user == self.me]
        if not ids:
            return {}
        try:
            return slurm.fetch_mem_used(ids)
        except SlurmError:
            return {}  # usage is extra: never fail the refresh over it

    def detail(self, job_id: str) -> str:
        return slurm.fetch_job_detail(job_id)


class DemoSource:
    def fetch(self) -> Snapshot:
        seed = int(time.time() // 30)  # change every 30s, steady in between
        jobs = slurm.parse_squeue(demo.squeue_text(seed))
        return Snapshot(
            jobs,
            slurm.parse_sinfo(demo.sinfo_text(seed)),
            datetime.now(),
            demo.sessions(jobs),
            demo.mem_used(jobs),
        )

    def detail(self, job_id: str) -> str:
        return demo.DETAIL.format(job=job_id)


# --- a sortable table ------------------------------------------------------


@dataclass(frozen=True)
class Col:
    key: str
    label: str
    cell: Callable[[Any], Any]
    sort: Callable[[Any], Any]
    numeric: bool = False  # right-aligned; first click sorts largest first


def _right(value: Any) -> Text:
    return value if isinstance(value, Text) else Text(str(value), justify="right")


class SortedTable(DataTable):
    """A DataTable that sorts on header click and keeps the cursor on the
    same row across refreshes."""

    def __init__(self, cols: list[Col], key_fn: Callable[[Any], str],
                 sort_key: str, reverse: bool = False, **kw):
        super().__init__(cursor_type="row", zebra_stripes=True, **kw)
        self.cols = cols
        self.by_key = {c.key: c for c in cols}
        self.key_fn = key_fn
        self.sort_key = sort_key
        self.reverse = reverse
        self.items: dict[str, Any] = {}
        self._last: list[Any] = []

    def on_mount(self) -> None:
        for c in self.cols:
            self.add_column(self._label(c), key=c.key)

    def _label(self, c: Col) -> Text:
        arrow = (" ▼" if self.reverse else " ▲") if c.key == self.sort_key else ""
        return Text(c.label + arrow, justify="right" if c.numeric else "left")

    def current_item(self) -> Any | None:
        if not self.row_count:
            return None
        key = self.coordinate_to_cell_key(self.cursor_coordinate).row_key.value
        return self.items.get(key)

    def set_items(self, items: list[Any]) -> None:
        self._last = items
        col = self.by_key[self.sort_key]
        items = sorted(items, key=col.sort, reverse=self.reverse)
        prev = self.current_item()
        prev_key = self.key_fn(prev) if prev is not None else None
        # clear() scrolls to the top-left corner; put the view back after.
        scroll_x, scroll_y = self.scroll_x, self.scroll_y

        self.clear()
        self.items = {}
        for it in items:
            k = self.key_fn(it)
            while k in self.items:  # keys must be unique
                k += "'"
            self.items[k] = it
            cells = [_right(c.cell(it)) if c.numeric else c.cell(it) for c in self.cols]
            self.add_row(*cells, key=k)

        if prev_key in self.items:
            self.move_cursor(row=self.get_row_index(prev_key), scroll=False)
        self.scroll_to(x=scroll_x, y=scroll_y, animate=False)

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        event.stop()
        key = event.column_key.value
        if key == self.sort_key:
            self.reverse = not self.reverse
        else:
            self.sort_key, self.reverse = key, self.by_key[key].numeric
        for c in self.cols:
            self.columns[c.key].label = self._label(c)
        self.set_items(self._last)


# --- screens ---------------------------------------------------------------


class DetailScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,enter", "app.pop_screen", "Close")]
    DEFAULT_CSS = """
    DetailScreen { align: center middle; }
    DetailScreen > VerticalScroll {
        width: 90%; height: 80%;
        border: round $accent; background: $surface; padding: 0 1;
    }
    """

    def __init__(self, title: str, body: str):
        super().__init__()
        self._title, self._body = title, body

    def compose(self) -> ComposeResult:
        box = VerticalScroll(Static(Text(self._body)))
        box.border_title = self._title
        box.border_subtitle = "esc to close"
        yield box


# --- the app ---------------------------------------------------------------

STATE_FILTERS = ("all", "running", "pending", "other")
STATE_RANK = {"R": 0, "CG": 1, "PD": 3}


class SqtopApp(App):
    TITLE = "sqtop"
    CSS = """
    #summary { height: auto; border: round $accent; padding: 0 1; }
    #mid { height: auto; max-height: 40%; }
    #users { width: 3fr; height: auto; max-height: 100%; border: round $primary; }
    #nodes { width: 2fr; height: auto; max-height: 100%; border: round $primary; }
    #filter { display: none; }
    #filter.visible { display: block; }
    #jobs { height: 1fr; border: round $primary; }
    DataTable:focus { border: round $accent; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh_now", "Refresh"),
        Binding("slash", "start_filter", "Filter"),
        Binding("escape", "clear_filters", "Clear filters"),
        Binding("s", "cycle_state", "State"),
        Binding("m", "toggle_mine", "Mine"),
        Binding("a", "toggle_arrays", "Arrays"),
        Binding("p", "toggle_pause", "Pause"),
        Binding("plus,equals_sign", "faster", "Faster", show=False),
        Binding("minus", "slower", "Slower", show=False),
    ]

    def __init__(self, source, interval: float = 5.0, user: str | None = None,
                 me: str | None = None):
        super().__init__()
        self.source = source
        self.interval = interval
        self.me = me or getpass.getuser()
        self.user_filter = user
        self.state_filter = "all"
        self.text_filter = ""
        self.mine = False
        self.expand_arrays = False
        self.paused = False
        self.snapshot: Snapshot | None = None
        self.cluster = ClusterStats()
        self.last_error: str | None = None
        self._timer = None

    # -- layout --

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Loading…", id="summary")
        with Horizontal(id="mid"):
            yield SortedTable(self._user_cols(), lambda u: u.user, "cpus", True, id="users")
            yield SortedTable(self._node_cols(), lambda n: n.name, "name", id="nodes")
        yield Input(placeholder="filter jobs: words match id, user, name, partition, "
                    "state, reason, nodes, Claude session (enter to keep, esc to clear)", id="filter")
        yield SortedTable(self._job_cols(), lambda r: r.key, "state", id="jobs")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#summary").border_title = "Cluster"
        self.query_one("#users").border_title = "Users"
        self.query_one("#nodes").border_title = "Nodes"
        self.query_one("#jobs").focus()
        self._reschedule()
        self.action_refresh_now()

    # -- columns --

    def _user_cols(self) -> list[Col]:
        def name(u: UserStats) -> Text:
            style = "bold" if u.user == self.me else ""
            if u.user == self.user_filter:
                style += " reverse"
            return Text(u.user, style=style.strip())

        def cpu_pct(u: UserStats) -> Text:
            p = fmt.pct(u.cpus_run, self.cluster.cpus_total)
            return Text(f"{p:.0f}%", style=fmt.level_style(p) if p else "dim", justify="right")

        def mem_pct(u: UserStats) -> Text:
            p = fmt.pct(u.mem_run_mb, self.cluster.mem_total_mb)
            return Text(f"{p:.0f}%", style=fmt.level_style(p) if p else "dim", justify="right")

        return [
            Col("user", "User", name, lambda u: u.user),
            Col("run", "Run", lambda u: u.running, lambda u: u.running, True),
            Col("pend", "Pend", lambda u: u.pending, lambda u: u.pending, True),
            Col("held", "Held", lambda u: u.held or "", lambda u: u.held, True),
            Col("cpus", "CPUs", lambda u: u.cpus_run, lambda u: u.cpus_run, True),
            Col("cpupct", "CPU%", cpu_pct, lambda u: u.cpus_run, True),
            Col("mem", "Mem", lambda u: fmt.mem(u.mem_run_mb), lambda u: u.mem_run_mb, True),
            Col("mempct", "Mem%", mem_pct, lambda u: u.mem_run_mb, True),
            Col("pcpus", "Wait CPUs", lambda u: u.cpus_pend or "", lambda u: u.cpus_pend, True),
            Col("pmem", "Wait Mem", lambda u: fmt.mem(u.mem_pend_mb) if u.mem_pend_mb else "",
                lambda u: u.mem_pend_mb, True),
            Col("wait", "Max wait", lambda u: fmt.dur(u.max_wait_s) if u.pending else "",
                lambda u: u.max_wait_s, True),
            Col("maxrun", "Max run", lambda u: fmt.dur(u.max_run_s) if u.running else "",
                lambda u: u.max_run_s, True),
        ]

    def _node_cols(self) -> list[Col]:
        def cpu(n: Node) -> Text:
            p = fmt.pct(n.cpus_alloc, n.cpus_total)
            return fmt.bar(p, 8).append(f" {n.cpus_alloc}/{n.cpus_total}")

        def mem(n: Node) -> Text:
            p = fmt.pct(n.mem_alloc_mb, n.mem_total_mb)
            return fmt.bar(p, 8).append(f" {fmt.mem(n.mem_alloc_mb)}/{fmt.mem(n.mem_total_mb)}")

        def state(n: Node) -> Text:
            s = n.state
            bad = any(w in s for w in ("down", "drain", "fail", "not_responding"))
            return Text(s, style="bold red" if bad else ("dim" if s.startswith("idle") else ""))

        return [
            Col("name", "Node", lambda n: n.name, lambda n: n.name),
            Col("state", "State", state, lambda n: n.state),
            Col("cpu", "CPUs alloc", cpu, lambda n: fmt.pct(n.cpus_alloc, n.cpus_total)),
            Col("mem", "Mem alloc", mem, lambda n: fmt.pct(n.mem_alloc_mb, n.mem_total_mb)),
            Col("free", "Free", lambda n: fmt.mem(n.mem_free_mb),
                lambda n: n.mem_free_mb or 0, True),
        ]

    def _job_cols(self) -> list[Col]:
        def jid_sort(r: Row):
            j = r.job
            a = int(j.array_job_id) if j.array_job_id.isdigit() else 0
            t = int(j.array_task_id) if j.array_task_id.isdigit() else -1
            return (a, t)

        def age(r: Row) -> int:
            if r.job.submit is None or self.snapshot is None:
                return 0
            return max(0, int((self.snapshot.at - r.job.submit).total_seconds()))

        def where(r: Row) -> Text:
            j = r.job
            if j.is_active or not j.reason:
                return Text(j.nodelist)
            return Text(f"({j.reason})", style="magenta" if j.is_held else "dim")

        def session(r: Row) -> Text:
            s = self.session_of(r.job)
            return Text(fmt.clip(s.label, 32), style="" if s.title else "dim") if s else Text("")

        def used(r: Row) -> Text:
            mb = self.mem_used_of(r)
            if mb is None:
                return Text("")
            p = fmt.pct(mb, r.mem_mb)
            return Text(fmt.mem(mb), style=fmt.level_style(p) if p >= 70 else "",
                        justify="right")

        def elapsed(r: Row) -> Text:
            j = r.job
            if not j.is_active:
                return Text("")
            style = ""
            if j.limit_s and j.elapsed_s > 0.9 * j.limit_s:
                style = "yellow"
            return Text(fmt.dur(j.elapsed_s), style=style, justify="right")

        return [
            Col("id", "JobID", lambda r: fmt.clip(r.key, 24), jid_sort),
            Col("user", "User",
                lambda r: Text(r.job.user, style="bold" if r.job.user == self.me else ""),
                lambda r: r.job.user),
            Col("state", "St", lambda r: fmt.state(r.job.state, r.job.is_held),
                lambda r: (STATE_RANK.get(r.job.state, 2) + r.job.is_held,) + jid_sort(r)),
            Col("partition", "Partition", lambda r: r.job.partition, lambda r: r.job.partition),
            Col("qos", "QOS", lambda r: r.job.qos, lambda r: r.job.qos),
            Col("name", "Name", lambda r: fmt.clip(r.job.name, 40), lambda r: r.job.name.lower()),
            Col("session", "Claude session", session,
                lambda r: (s.label.lower() if (s := self.session_of(r.job)) else "~")),
            Col("tasks", "Tasks", lambda r: r.count if r.count > 1 else "",
                lambda r: r.count, True),
            Col("cpus", "CPUs", lambda r: r.cpus, lambda r: r.cpus, True),
            Col("mem", "Mem", lambda r: fmt.mem(r.mem_mb), lambda r: r.mem_mb, True),
            Col("used", "Used", used, lambda r: self.mem_used_of(r) or -1, True),
            Col("elapsed", "Elapsed", elapsed, lambda r: r.job.elapsed_s, True),
            Col("limit", "Limit", lambda r: fmt.dur(r.job.limit_s),
                lambda r: r.job.limit_s if r.job.limit_s is not None else float("inf"), True),
            Col("age", "Age", lambda r: fmt.dur(age(r)), age, True),
            Col("where", "Nodes / (Reason)", where,
                lambda r: r.job.nodelist if r.job.is_active else "~" + r.job.reason),
        ]

    def mem_used_of(self, r: Row) -> int | None:
        """Current memory use of a running job, if sstat reported it.
        Only for running jobs: a pending array shares its raw id with
        one of its tasks."""
        if r.job.state != "R" or not self.snapshot:
            return None
        return self.snapshot.mem_used.get(r.job.job_id)

    def session_of(self, job: Job) -> Session | None:
        return self.snapshot.sessions.get(job.array_job_id) if self.snapshot else None

    # -- data --

    def _reschedule(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.set_interval(self.interval, self._tick)

    def _tick(self) -> None:
        if not self.paused:
            self.fetch()

    def action_refresh_now(self) -> None:
        self.fetch()

    @work(thread=True, exclusive=True, group="fetch")
    def fetch(self) -> None:
        try:
            snap = self.source.fetch()
        except SlurmError as e:
            self.call_from_thread(self._fetch_failed, str(e))
            return
        self.call_from_thread(self._apply, snap)

    def _fetch_failed(self, msg: str) -> None:
        if msg != self.last_error:
            self.notify(msg, title="refresh failed", severity="error")
        self.last_error = msg
        self._update_subtitle()

    def _apply(self, snap: Snapshot) -> None:
        self.snapshot = snap
        self.last_error = None
        self.cluster = cluster_stats(snap.jobs, snap.nodes)
        self._render_summary()
        users = self.query_one("#users", SortedTable)
        users.set_items(user_stats(snap.jobs, snap.at))
        users.border_title = f"Users ({self.cluster.users})"
        nodes = self.query_one("#nodes", SortedTable)
        nodes.set_items(snap.nodes)
        nodes.border_title = f"Nodes ({self.cluster.nodes})"
        self._render_jobs()
        self._update_subtitle()

    # -- rendering --

    def _update_subtitle(self) -> None:
        parts = []
        if self.snapshot:
            parts.append(f"updated {self.snapshot.at:%H:%M:%S}")
        parts.append("PAUSED" if self.paused else f"every {self.interval:g}s")
        if self.last_error:
            parts.append(f"error: {self.last_error}")
        self.sub_title = " · ".join(parts)

    def _render_summary(self) -> None:
        c = self.cluster
        cpu_p = fmt.pct(c.cpus_alloc, c.cpus_total)
        mem_p = fmt.pct(c.mem_alloc_mb, c.mem_total_mb)
        t = Text()
        t.append("CPU ", style="bold").append_text(fmt.bar(cpu_p, 30))
        t.append(f" {c.cpus_alloc}/{c.cpus_total} ({cpu_p:.0f}%)")
        t.append(f"  idle {c.cpus_idle}", style="dim")
        if c.cpus_other:
            t.append(f"  unavailable {c.cpus_other}", style="red")
        t.append("\n")
        t.append("MEM ", style="bold").append_text(fmt.bar(mem_p, 30))
        t.append(f" {fmt.mem(c.mem_alloc_mb)}/{fmt.mem(c.mem_total_mb)} ({mem_p:.0f}%)")
        t.append(f"  free {fmt.mem(c.mem_total_mb - c.mem_alloc_mb)}", style="dim")
        t.append("\n")
        states = ", ".join(f"{n} {s}" for s, n in c.node_states.most_common())
        t.append("Nodes ", style="bold").append(f"{c.nodes} ({states})")
        t.append("   Jobs ", style="bold")
        t.append(f"{c.running} running", style="green").append(" · ")
        t.append(f"{c.pending} pending", style="yellow")
        if c.held or c.dependent:
            t.append(f" ({c.held} held, {c.dependent} on dependency)", style="dim")
        if c.other:
            t.append(f" · {c.other} other")
        t.append("   Waiting for resources ", style="bold")
        t.append(f"{c.pend_cpus} CPUs, {fmt.mem(c.pend_mem_mb)}")
        t.append("   Users ", style="bold").append(str(c.users))
        self.query_one("#summary", Static).update(t)

    def _visible_jobs(self) -> list[Job]:
        if self.snapshot is None:
            return []
        jobs = self.snapshot.jobs
        sf = self.state_filter
        if sf == "running":
            jobs = [j for j in jobs if j.is_active]
        elif sf == "pending":
            jobs = [j for j in jobs if j.is_pending]
        elif sf == "other":
            jobs = [j for j in jobs if not j.is_active and not j.is_pending]
        if self.mine:
            jobs = [j for j in jobs if j.user == self.me]
        if self.user_filter:
            jobs = [j for j in jobs if j.user == self.user_filter]
        terms = self.text_filter.lower().split()
        if terms:
            def hay(j: Job) -> str:
                s = self.session_of(j)
                extra = (s.id, s.title, s.project) if s else ()
                return " ".join((j.key, j.user, j.name, j.partition, j.qos,
                                 j.state, j.reason, j.nodelist) + extra).lower()
            jobs = [j for j in jobs if all(t in hay(j) for t in terms)]
        return jobs

    def _render_jobs(self) -> None:
        table = self.query_one("#jobs", SortedTable)
        jobs = self._visible_jobs()
        table.set_items(group_rows(jobs, collapse=not self.expand_arrays))
        total = len(self.snapshot.jobs) if self.snapshot else 0
        title = f"Jobs ({len(jobs)}/{total})" if len(jobs) != total else f"Jobs ({total})"
        tags = []
        if self.state_filter != "all":
            tags.append(self.state_filter)
        if self.mine:
            tags.append(f"mine ({self.me})")
        if self.user_filter:
            tags.append(f"user {self.user_filter}")
        if self.text_filter:
            tags.append(f'"{self.text_filter}"')
        if tags:
            title += " · " + " · ".join(tags)
        table.border_title = title
        table.border_subtitle = ("arrays expanded" if self.expand_arrays
                                 else "pending array tasks grouped") + " (a)"

    # -- actions --

    def action_start_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.add_class("visible")
        box.value = self.text_filter
        box.focus()

    @on(Input.Changed, "#filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        self.text_filter = event.value.strip()
        self._render_jobs()

    @on(Input.Submitted, "#filter")
    def _filter_done(self) -> None:
        box = self.query_one("#filter", Input)
        if not box.value.strip():
            box.remove_class("visible")
        self.query_one("#jobs").focus()

    def action_clear_filters(self) -> None:
        box = self.query_one("#filter", Input)
        box.value = ""
        box.remove_class("visible")
        self.text_filter = ""
        self.user_filter = None
        self.state_filter = "all"
        self.mine = False
        self.query_one("#jobs").focus()
        self._refresh_views()

    def action_cycle_state(self) -> None:
        i = STATE_FILTERS.index(self.state_filter)
        self.state_filter = STATE_FILTERS[(i + 1) % len(STATE_FILTERS)]
        self._render_jobs()

    def action_toggle_mine(self) -> None:
        self.mine = not self.mine
        self._render_jobs()

    def action_toggle_arrays(self) -> None:
        self.expand_arrays = not self.expand_arrays
        self._render_jobs()

    def action_toggle_pause(self) -> None:
        self.paused = not self.paused
        self._update_subtitle()

    def action_faster(self) -> None:
        self.interval = max(1.0, self.interval / 2)
        self._reschedule()
        self._update_subtitle()

    def action_slower(self) -> None:
        self.interval = min(300.0, self.interval * 2)
        self._reschedule()
        self._update_subtitle()

    def _refresh_views(self) -> None:
        if self.snapshot:
            self._apply(self.snapshot)

    @on(DataTable.RowSelected, "#users")
    def _user_selected(self, event: DataTable.RowSelected) -> None:
        user = event.row_key.value
        self.user_filter = None if user == self.user_filter else user
        self._refresh_views()  # re-render users too, to mark the selection

    @on(DataTable.RowSelected, "#jobs")
    def _job_selected(self, event: DataTable.RowSelected) -> None:
        row = self.query_one("#jobs", SortedTable).items.get(event.row_key.value)
        if row is not None:
            job_id = row.job.array_job_id if row.tasks else row.job.key
            self.show_detail(job_id, self.session_of(row.job))

    @work(thread=True, group="detail")
    def show_detail(self, job_id: str, session: Session | None = None) -> None:
        try:
            body = self.source.detail(job_id)
        except SlurmError as e:
            body = str(e)
        if session is not None:
            body = session.describe() + "\n\n" + body
        self.call_from_thread(self.push_screen, DetailScreen(f"job {job_id}", body))
