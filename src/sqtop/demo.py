"""Synthetic squeue/sinfo output, for --demo and tests. No cluster needed."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from .claude import Session
from .slurm import SEP, Job

USERS = ["alice", "bob", "carol", "dave", "erin"]
NAMES = ["train", "sim-grid", "backtest", "etl", "notebook", "sweep", "merge"]
NODES = [f"node{i:02d}" for i in range(1, 7)]
CPUS_PER_NODE = 64
MEM_PER_NODE_MB = 256 * 1024


def _dur(secs: int) -> str:
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    return f"{d}-{h:02d}:{m:02d}:{s:02d}" if d else f"{h}:{m:02d}:{s:02d}"


def squeue_text(seed: int | None = None, now: datetime | None = None) -> str:
    rng = random.Random(seed)
    now = now or datetime.now().replace(microsecond=0)
    lines = []
    jid = 500000
    for _ in range(40):
        jid += rng.randint(1, 30)
        user = rng.choice(USERS)
        name = rng.choice(NAMES)
        cpus = rng.choice([1, 2, 4, 8, 16])
        mem = rng.choice([2, 4, 8, 16, 32, 64])
        limit = rng.choice([30, 60, 240, 1440]) * 60
        submit = now - timedelta(seconds=rng.randint(60, 3 * 86400))
        tasks = range(1, rng.randint(2, 60)) if rng.random() < 0.3 else [None]
        for t in tasks:
            running = rng.random() < 0.45
            state = "R" if running else "PD"
            used = rng.randint(0, limit) if running else 0
            reason = "None" if running else rng.choice(
                ["Priority", "Resources", "JobHeldUser", "Dependency", "JobArrayTaskLimit"])
            nodes = rng.choice(NODES) if running else ""
            this_id = jid + (t or 0) if running and t else jid
            lines.append(SEP.join([
                str(this_id), str(jid), str(t) if t else "N/A", user, state,
                "normal", "normal", str(cpus), f"cpu={cpus},mem={mem}G,node=1,billing={cpus}",
                _dur(used), _dur(limit), submit.isoformat(), nodes, reason, f"{name}-{jid % 1000}",
            ]) + SEP)
    return "\n".join(lines) + "\n"


def sinfo_text(seed: int | None = None) -> str:
    rng = random.Random(seed)
    lines = []
    for n in NODES:
        state = rng.choice(["mixed", "mixed", "allocated", "idle", "drained"])
        if state == "idle":
            a = 0
        elif state == "allocated":
            a = CPUS_PER_NODE
        elif state == "drained":
            a = 0
        else:
            a = rng.randint(8, CPUS_PER_NODE - 8)
        o = CPUS_PER_NODE if state == "drained" else 0
        i = CPUS_PER_NODE - a - o
        alloc_mem = a * 3 * 1024
        free = MEM_PER_NODE_MB - alloc_mem - rng.randint(0, 20000)
        for part in ("normal*", "interactive"):
            lines.append(SEP.join([
                n, state, f"{a}/{i}/{o}/{CPUS_PER_NODE}", str(MEM_PER_NODE_MB),
                str(alloc_mem), str(max(free, 0)), part,
            ]) + SEP)
    return "\n".join(lines) + "\n"


DEMO_SESSIONS = [
    Session("3f9c2a10-5b7e-4d21-9a0c-1e2f3a4b5c6d", "Funding carry backtest grid",
            "/home/alice/repos/research"),
    Session("8d41e7b2-0c9a-4f3e-b812-6a7b8c9d0e1f", "Retrain model after OOM",
            "/home/alice/repos/models"),
    Session("c0ffee00-1111-4222-8333-444455556666", "", "/home/bob/repos/etl"),
]


def sessions(jobs: list[Job]) -> dict[str, Session]:
    """Made-up Claude sessions for about a third of the jobs."""
    out = {}
    for j in jobs:
        n = int(j.array_job_id) if j.array_job_id.isdigit() else 0
        if n % 3 == 0:
            out[j.array_job_id] = DEMO_SESSIONS[n // 3 % len(DEMO_SESSIONS)]
    return out


def mem_used(jobs: list[Job]) -> dict[str, int]:
    """Made-up current memory use for running jobs, 5-110% of the request."""
    rng = random.Random(len(jobs))
    return {j.job_id: int(j.mem_mb * rng.uniform(0.05, 1.1))
            for j in jobs if j.state == "R"}


DETAIL = """JobId={job} JobName=demo
   UserId=alice(1000) GroupId=alice(1000)
   JobState=RUNNING Reason=None Dependency=(null)
   (demo mode: no scontrol output)
"""
