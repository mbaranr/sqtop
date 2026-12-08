"""Find the Claude Code session that submitted a job.

Claude Code sets CLAUDE_CODE_SESSION_ID in the shells it runs, and sbatch
copies the environment into the job. When the cluster stores job
environments (AccountingStoreFlags=job_env), `sacct --env-vars` gives the
id back. The session's transcript, ~/.claude/projects/<dir>/<id>.jsonl,
gives its title and working directory.

This works for your own jobs and your own sessions only: sacct shows
only your own jobs' environments, and only your transcripts are on disk.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .slurm import Job, SlurmError, fetch_env_var

ENV_VAR = "CLAUDE_CODE_SESSION_ID"
_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_CWD_RE = re.compile(r'"cwd":("(?:[^"\\]|\\.)*")')


def projects_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    return Path(base) / "projects"


@dataclass(frozen=True)
class Session:
    id: str
    title: str = ""  # "" until the session has one
    cwd: str = ""  # "" when the transcript is not found

    @property
    def project(self) -> str:
        return os.path.basename(self.cwd.rstrip("/"))

    @property
    def label(self) -> str:
        return self.title or self.id[:8]

    def describe(self) -> str:
        lines = [f"Claude session  {self.label}", f"  id       {self.id}"]
        if self.cwd:
            lines.append(f"  folder   {self.cwd}")
            lines.append(f"  resume   cd {self.cwd} && claude --resume {self.id}")
        else:
            lines.append("  (no transcript found under " + str(projects_dir()) + ")")
        return "\n".join(lines)


class _Transcript:
    """Reads a transcript as it grows; each call reads only new lines."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = 0
        self.ai_title = ""
        self.custom_title = ""
        self.cwd = ""

    def update(self) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size < self.offset:  # rewritten: start over
            self.__init__(self.path)
        if size == self.offset:
            return
        with self.path.open("rb") as f:
            f.seek(self.offset)
            data = f.read(size - self.offset)
        end = data.rfind(b"\n") + 1  # leave a half-written last line for later
        self.offset += end
        for raw in data[:end].splitlines():
            self._line(raw.decode("utf-8", "replace"))

    def _line(self, line: str) -> None:
        # Cheap checks first: most lines are large and of no interest.
        if line.startswith(('{"type":"ai-title"', '{"type":"custom-title"')):
            try:
                rec = json.loads(line)
            except ValueError:
                return
            if rec.get("aiTitle"):
                self.ai_title = rec["aiTitle"]
            if rec.get("customTitle"):
                self.custom_title = rec["customTitle"]
        elif not self.cwd and '"cwd":' in line:
            m = _CWD_RE.search(line)
            if m:
                try:
                    self.cwd = json.loads(m.group(1))
                except ValueError:
                    pass

    @property
    def title(self) -> str:
        return self.custom_title or self.ai_title


class SessionIndex:
    """Maps jobs to sessions. A job's environment never changes, so each
    job is looked up once; transcripts are re-read only as they grow."""

    def __init__(self, root: Path | None = None,
                 lookup: Callable[[list[str]], dict[str, str]] | None = None):
        self.root = root or projects_dir()
        self.lookup = lookup or (lambda ids: fetch_env_var(ids, ENV_VAR))
        self.job_session: dict[str, str] = {}  # array job id -> session id, "" for none
        self._transcripts: dict[str, _Transcript] = {}

    def sessions_for(self, jobs: Iterable[Job], user: str) -> dict[str, Session]:
        """{array job id: Session} for the given user's jobs that came
        from a Claude session."""
        ids = {j.array_job_id for j in jobs if j.user == user}
        new = sorted(ids - self.job_session.keys())
        if new:
            try:
                self.job_session.update(self.lookup(new))
            except SlurmError:
                pass  # try again next refresh
        seen: dict[str, Session] = {}
        out = {}
        for i in ids:
            sid = self.job_session.get(i)
            if sid:
                if sid not in seen:
                    seen[sid] = self.session(sid)
                out[i] = seen[sid]
        return out

    def session(self, sid: str) -> Session:
        t = self._transcripts.get(sid)
        if t is None and _ID_RE.match(sid):
            path = next(self.root.glob(f"*/{sid}.jsonl"), None)
            if path is not None:
                t = self._transcripts[sid] = _Transcript(path)
        if t is None:
            return Session(sid)
        t.update()
        return Session(sid, t.title, t.cwd)
