from datetime import datetime

from sqtop.slurm import (
    parse_duration,
    parse_env_var,
    parse_mem_mb,
    parse_sinfo,
    parse_squeue,
    parse_sstat,
    parse_tres,
)

SQUEUE = (
    "1001|1001|N/A|alice|R|normal|normal|4|cpu=4,mem=16G,node=1,billing=4|1:02:03|4:00:00|2026-12-08T09:00:00|node01|None|train|\n"
    "1003|1002|5|bob|PD|normal|high|1|cpu=1,mem=4G,node=1|0:00|30:00|2026-12-08T10:00:00||JobArrayTaskLimit,JobHeldUser|sweep|\n"
    "1004|1004|N/A|carol|PD|gpu|normal|2|cpu=2,mem=512M|0:00|UNLIMITED|N/A||Dependency|name|with|pipes|\n"
    "\n"
    "garbage line\n"
)


def test_parse_squeue_fields():
    jobs = parse_squeue(SQUEUE)
    assert len(jobs) == 3
    a, b, c = jobs
    assert a.key == "1001" and a.is_active and not a.is_pending
    assert (a.cpus, a.mem_mb, a.elapsed_s, a.limit_s) == (4, 16384, 3723, 14400)
    assert a.submit == datetime(2026, 12, 8, 9)
    assert a.nodelist == "node01" and a.name == "train"
    assert b.key == "1002_5" and b.is_held and not b.is_dependent
    assert c.limit_s is None and c.submit is None and c.mem_mb == 512
    assert c.is_dependent
    assert c.name == "name|with|pipes"


def test_parse_duration():
    assert parse_duration("0:00") == 0
    assert parse_duration("45:10") == 2710
    assert parse_duration("2-03:04:05") == 2 * 86400 + 3 * 3600 + 4 * 60 + 5
    assert parse_duration("30") == 1800
    assert parse_duration("UNLIMITED") is None
    assert parse_duration("INVALID") == 0


def test_parse_mem():
    assert parse_mem_mb("160G") == 160 * 1024
    assert parse_mem_mb("4000") == 4000
    assert parse_mem_mb("1.5T") == int(1.5 * 1024 * 1024)
    assert parse_mem_mb("") == 0


def test_parse_tres():
    assert parse_tres("cpu=4,mem=16G,gres/gpu=2") == {"cpu": "4", "mem": "16G", "gres/gpu": "2"}


def test_parse_sinfo_merges_partitions():
    text = (
        "n1|mixed|40/48/0/88|336750|329728|39902|normal*|\n"
        "n1|mixed|40/48/0/88|336750|329728|39902|interactive|\n"
        "n2|down*|0/0/88/88|336750|0|N/A|normal*|\n"
    )
    n1, n2 = parse_sinfo(text)
    assert n1.partitions == ("normal", "interactive")
    assert (n1.cpus_alloc, n1.cpus_idle, n1.cpus_total) == (40, 48, 88)
    assert n1.mem_alloc_mb == 329728 and n1.mem_free_mb == 39902
    assert n2.cpus_other == 88 and n2.mem_free_mb is None


# Captured from `sacct --allocations --env-vars --jobs ...`, values trimmed.
SACCT_ENV = (
    "Environment used for 2001_[0-23%12] (must be batch to display)\n"
    "--------------------------------------------------------------------------------\n"
    "HOME=/home/alice\n"
    "CLAUDE_CODE_SESSION_ID=aaaa-1111\n"
    "Environment used for 2002_1 (must be batch to display)\n"
    "--------------------------------------------------------------------------------\n"
    "XCLAUDE_CODE_SESSION_ID=not-this\n"
    "CLAUDE_CODE_SESSION_ID=bbbb-2222\n"
    "Environment used for 2002_[5-13%6] (must be batch to display)\n"
    "--------------------------------------------------------------------------------\n"
    "CLAUDE_CODE_SESSION_ID=bbbb-2222\n"
    "Environment used for 2003 (must be batch to display)\n"
    "--------------------------------------------------------------------------------\n"
    "HOME=/home/alice\n"
    "Environment used for 2004 (must be batch to display)\n"
    "--------------------------------------------------------------------------------\n"
)


def test_parse_env_var():
    got = parse_env_var(SACCT_ENV, "CLAUDE_CODE_SESSION_ID")
    assert got == {"2001": "aaaa-1111", "2002": "bbbb-2222", "2003": "", "2004": ""}
    assert parse_env_var("", "X") == {}


def test_parse_sstat_sums_steps_per_job():
    text = (
        "1167607.batch|cpu=00:06:25,energy=0,fs/disk=147,mem=9098908K,pages=0,vmem=0\n"
        "1167607.0|cpu=00:01:00,mem=1G,pages=0\n"
        "1167688.batch|cpu=00:00:27,mem=5054.50M,pages=0\n"
        "1167689.extern|cpu=00:00:00,energy=0\n"  # no mem: left out
        "garbage\n"
    )
    assert parse_sstat(text) == {"1167607": 9098908 // 1024 + 1024, "1167688": 5054}
