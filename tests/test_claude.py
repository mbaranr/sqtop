import json

from sqtop.claude import Session, SessionIndex
from sqtop.slurm import SlurmError, parse_squeue

SID = "ae0b6468-2d25-444d-a606-70da4974728c"
OTHER = "5100af09-6236-49fd-8439-d9246595fb1a"

SQUEUE = (
    "3001|3001|N/A|alice|R|normal|normal|1|cpu=1,mem=1G|0:10|1:00|N/A|n1|None|a|\n"
    "3005|3002|1|alice|R|normal|normal|1|cpu=1,mem=1G|0:10|1:00|N/A|n1|None|b|\n"
    "3002|3002|2|alice|PD|normal|normal|1|cpu=1,mem=1G|0:00|1:00|N/A||Priority|b|\n"
    "3003|3003|N/A|alice|R|normal|normal|1|cpu=1,mem=1G|0:10|1:00|N/A|n1|None|c|\n"
    "3004|3004|N/A|bob|R|normal|normal|1|cpu=1,mem=1G|0:10|1:00|N/A|n1|None|d|\n"
)


def _write(path, *records):
    with path.open("a") as f:
        for r in records:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


class FakeLookup:
    def __init__(self, answer, fail=False):
        self.answer, self.fail, self.calls = answer, fail, []

    def __call__(self, ids):
        self.calls.append(list(ids))
        if self.fail:
            raise SlurmError("sacct: boom")
        return {i: self.answer[i] for i in ids if i in self.answer}


def test_sessions_for_own_jobs(tmp_path):
    proj = tmp_path / "-home-alice-repos-research"
    proj.mkdir()
    t = proj / f"{SID}.jsonl"
    _write(t,
           {"type": "mode", "mode": "normal", "sessionId": SID},
           {"type": "user", "cwd": "/home/alice/repos/research", "message": "hi"},
           {"type": "ai-title", "aiTitle": "First title", "sessionId": SID})
    # 3003 is not in accounting yet; bob's job 3004 is never looked up.
    lookup = FakeLookup({"3001": SID, "3002": SID})
    idx = SessionIndex(root=tmp_path, lookup=lookup)
    jobs = parse_squeue(SQUEUE)

    got = idx.sessions_for(jobs, "alice")
    assert lookup.calls == [["3001", "3002", "3003"]]
    assert set(got) == {"3001", "3002"}
    s = got["3001"]
    assert s == Session(SID, "First title", "/home/alice/repos/research")
    assert s.project == "research"
    assert "claude --resume " + SID in s.describe()

    # Titles follow the transcript as it grows; a /rename wins over the AI title.
    _write(t, {"type": "ai-title", "aiTitle": "Second title", "sessionId": SID})
    assert idx.sessions_for(jobs, "alice")["3001"].title == "Second title"
    _write(t, {"type": "custom-title", "customTitle": "Mine", "sessionId": SID},
           {"type": "ai-title", "aiTitle": "Third title", "sessionId": SID})
    assert idx.sessions_for(jobs, "alice")["3001"].title == "Mine"
    # Known jobs are not looked up again; the unknown one is retried.
    assert lookup.calls[1:] == [["3003"], ["3003"]]


def test_session_without_transcript(tmp_path):
    lookup = FakeLookup({"3001": OTHER, "3003": ""})
    idx = SessionIndex(root=tmp_path, lookup=lookup)
    got = idx.sessions_for(parse_squeue(SQUEUE), "alice")
    assert got == {"3001": Session(OTHER)}
    assert got["3001"].label == OTHER[:8]
    assert "no transcript" in got["3001"].describe()


def test_half_written_line_is_read_later(tmp_path):
    proj = tmp_path / "p"
    proj.mkdir()
    t = proj / f"{SID}.jsonl"
    line = '{"type":"ai-title","aiTitle":"Done","sessionId":"x"}\n'
    t.write_text(line[:20])
    idx = SessionIndex(root=tmp_path, lookup=FakeLookup({}))
    assert idx.session(SID).title == ""
    t.write_text(line)
    assert idx.session(SID).title == "Done"


def test_lookup_failure_is_quiet(tmp_path):
    lookup = FakeLookup({}, fail=True)
    idx = SessionIndex(root=tmp_path, lookup=lookup)
    assert idx.sessions_for(parse_squeue(SQUEUE), "alice") == {}
    assert idx.sessions_for(parse_squeue(SQUEUE), "alice") == {}
    assert len(lookup.calls) == 2  # retried, since nothing was learned
