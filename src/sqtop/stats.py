"""Cluster and per-user summaries, and grouping of array tasks for display."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .slurm import Job, Node


@dataclass
class ClusterStats:
    nodes: int = 0
    node_states: Counter = field(default_factory=Counter)
    cpus_alloc: int = 0
    cpus_idle: int = 0
    cpus_other: int = 0
    cpus_total: int = 0
    mem_alloc_mb: int = 0
    mem_total_mb: int = 0
    running: int = 0
    pending: int = 0
    other: int = 0
    held: int = 0
    dependent: int = 0
    pend_cpus: int = 0
    pend_mem_mb: int = 0
    users: int = 0


@dataclass
class UserStats:
    user: str
    running: int = 0
    pending: int = 0
    held: int = 0
    other: int = 0
    cpus_run: int = 0
    mem_run_mb: int = 0
    cpus_pend: int = 0
    mem_pend_mb: int = 0
    max_wait_s: int = 0  # longest time a pending job has waited
    max_run_s: int = 0  # longest-running active job


def _wait_s(job: Job, now: datetime) -> int:
    if job.submit is None:
        return 0
    return max(0, int((now - job.submit).total_seconds()))


def cluster_stats(jobs: list[Job], nodes: list[Node]) -> ClusterStats:
    s = ClusterStats()
    s.nodes = len(nodes)
    for n in nodes:
        # "mixed-", "down*" etc: keep the base state for counting.
        s.node_states[n.state.rstrip("*~#!%$@^-+")] += 1
        s.cpus_alloc += n.cpus_alloc
        s.cpus_idle += n.cpus_idle
        s.cpus_other += n.cpus_other
        s.cpus_total += n.cpus_total
        s.mem_alloc_mb += n.mem_alloc_mb
        s.mem_total_mb += n.mem_total_mb
    users = set()
    for j in jobs:
        users.add(j.user)
        if j.is_active:
            s.running += 1
        elif j.is_pending:
            s.pending += 1
            s.held += j.is_held
            s.dependent += j.is_dependent
            if not j.is_held:
                s.pend_cpus += j.cpus
                s.pend_mem_mb += j.mem_mb
        else:
            s.other += 1
    s.users = len(users)
    return s


def user_stats(jobs: list[Job], now: datetime | None = None) -> list[UserStats]:
    """Per-user totals, heaviest users (by CPUs in use) first.

    Pending CPU/memory demand leaves out held jobs: they cannot start
    until someone releases them.
    """
    now = now or datetime.now()
    by_user: dict[str, UserStats] = {}
    for j in jobs:
        u = by_user.setdefault(j.user, UserStats(j.user))
        if j.is_active:
            u.running += 1
            u.cpus_run += j.cpus
            u.mem_run_mb += j.mem_mb
            u.max_run_s = max(u.max_run_s, j.elapsed_s)
        elif j.is_pending:
            u.pending += 1
            if j.is_held:
                u.held += 1
            else:
                u.cpus_pend += j.cpus
                u.mem_pend_mb += j.mem_mb
            u.max_wait_s = max(u.max_wait_s, _wait_s(j, now))
        else:
            u.other += 1
    return sorted(by_user.values(), key=lambda u: (-u.cpus_run, -u.pending, u.user))


# --- array grouping --------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One line of the jobs table: a job, or several pending tasks of one
    array that are alike and shown together."""

    job: Job  # the first job; the source of the shared fields
    tasks: tuple[str, ...] = ()  # task ids when grouped

    @property
    def count(self) -> int:
        return len(self.tasks) or 1

    @property
    def key(self) -> str:
        if self.tasks:
            return f"{self.job.array_job_id}_[{compress_ids(self.tasks)}]"
        return self.job.key

    @property
    def cpus(self) -> int:
        return self.job.cpus * self.count

    @property
    def mem_mb(self) -> int:
        return self.job.mem_mb * self.count


def compress_ids(ids) -> str:
    """('1','2','3','5','7','8') -> '1-3,5,7-8'. Non-numeric ids pass through."""
    nums, other = [], []
    for i in ids:
        (nums if str(i).isdigit() else other).append(str(i))
    vals = sorted(set(int(n) for n in nums))
    out = []
    k = 0
    while k < len(vals):
        start = end = vals[k]
        while k + 1 < len(vals) and vals[k + 1] == end + 1:
            k += 1
            end = vals[k]
        out.append(str(start) if start == end else f"{start}-{end}")
        k += 1
    return ",".join(out + other)


def group_rows(jobs: list[Job], collapse: bool) -> list[Row]:
    """With collapse, pending tasks of one array that share state and reason
    become one row. Running tasks always get a row each."""
    if not collapse:
        return [Row(j) for j in jobs]
    rows: list[Row] = []
    groups: dict[tuple, list[Job]] = {}
    order: list[tuple] = []
    for j in jobs:
        if j.is_pending and j.array_task_id:
            gk = (j.array_job_id, j.state, j.reason)
            if gk not in groups:
                groups[gk] = []
                order.append(("g", gk))
            groups[gk].append(j)
        else:
            order.append(("j", j))
    for kind, item in order:
        if kind == "j":
            rows.append(Row(item))
        else:
            members = groups[item]
            if len(members) == 1:
                rows.append(Row(members[0]))
            else:
                rows.append(Row(members[0], tuple(m.array_task_id for m in members)))
    return rows
