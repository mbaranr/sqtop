from datetime import datetime

from sqtop import demo
from sqtop.slurm import parse_sinfo, parse_squeue
from sqtop.stats import cluster_stats, compress_ids, group_rows, user_stats

SQUEUE = (
    "1|1|N/A|alice|R|p|q|4|cpu=4,mem=8G|1:00|10:00|2026-12-08T09:00:00|n1|None|a|\n"
    "2|2|N/A|alice|PD|p|q|2|cpu=2,mem=2G|0:00|10:00|2026-12-08T09:30:00||Priority|b|\n"
    "3|3|N/A|bob|PD|p|q|8|cpu=8,mem=1G|0:00|10:00|2026-12-08T08:00:00||JobHeldUser|c|\n"
    "4|4|N/A|bob|CA|p|q|1|cpu=1,mem=1G|0:00|10:00|2026-12-08T08:00:00||None|d|\n"
    "10|9|1|bob|R|p|q|1|cpu=1,mem=1G|0:30|10:00|2026-12-08T08:00:00|n1|None|arr|\n"
    "9|9|2|bob|PD|p|q|1|cpu=1,mem=1G|0:00|10:00|2026-12-08T08:00:00||Resources|arr|\n"
    "9|9|3|bob|PD|p|q|1|cpu=1,mem=1G|0:00|10:00|2026-12-08T08:00:00||Resources|arr|\n"
    "9|9|5|bob|PD|p|q|1|cpu=1,mem=1G|0:00|10:00|2026-12-08T08:00:00||Resources|arr|\n"
)
NOW = datetime(2026, 12, 8, 10)


def test_user_stats():
    by = {u.user: u for u in user_stats(parse_squeue(SQUEUE), NOW)}
    a, b = by["alice"], by["bob"]
    assert (a.running, a.pending, a.held, a.cpus_run, a.cpus_pend) == (1, 1, 0, 4, 2)
    assert a.max_wait_s == 30 * 60 and a.max_run_s == 60
    # the held job counts as pending but not as demand
    assert (b.running, b.pending, b.held, b.other) == (1, 4, 1, 1)
    assert (b.cpus_pend, b.mem_pend_mb) == (3, 3 * 1024)
    assert b.max_wait_s == 2 * 3600
    assert [u.user for u in user_stats(parse_squeue(SQUEUE), NOW)] == ["alice", "bob"]


def test_cluster_stats():
    nodes = parse_sinfo("n1|mixed|5/3/0/8|1000|500|400|p|\nn2|idle|0/8/0/8|1000|0|900|p|\n")
    c = cluster_stats(parse_squeue(SQUEUE), nodes)
    assert (c.running, c.pending, c.other, c.held, c.users) == (2, 5, 1, 1, 2)
    assert (c.cpus_alloc, c.cpus_total, c.mem_alloc_mb, c.mem_total_mb) == (5, 16, 500, 2000)
    assert c.pend_cpus == 2 + 3
    assert dict(c.node_states) == {"mixed": 1, "idle": 1}


def test_group_rows():
    jobs = parse_squeue(SQUEUE)
    assert len(group_rows(jobs, collapse=False)) == len(jobs)
    rows = group_rows(jobs, collapse=True)
    grouped = [r for r in rows if r.tasks]
    assert len(rows) == len(jobs) - 2
    assert [r.key for r in grouped] == ["9_[2-3,5]"]
    assert grouped[0].count == 3 and grouped[0].cpus == 3


def test_compress_ids():
    assert compress_ids(["1", "2", "3", "5", "7", "8"]) == "1-3,5,7-8"
    assert compress_ids(["4"]) == "4"
    assert compress_ids([]) == ""


def test_demo_data_parses():
    jobs = parse_squeue(demo.squeue_text(seed=1))
    nodes = parse_sinfo(demo.sinfo_text(seed=1))
    assert jobs and len(nodes) == len(demo.NODES)
    assert len({j.key for j in jobs}) == len(jobs)
