"""Run squeue/sinfo/scontrol and parse their output into plain records.

Parsing is kept separate from running commands so it can be tested on
captured text without a cluster.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime

SEP = "|"

# Name goes last: it is the only field that may contain the separator.
SQUEUE_FIELDS = (
    "JobID",
    "ArrayJobID",
    "ArrayTaskID",
    "UserName",
    "StateCompact",
    "Partition",
    "QOS",
    "NumCPUs",
    "tres-alloc",
    "TimeUsed",
    "TimeLimit",
    "SubmitTime",
    "NodeList",
    "Reason",
    "Name",
)

SINFO_FIELDS = (
    "NodeHost",
    "StateLong",
    "CPUsState",
    "Memory",
    "AllocMem",
    "FreeMem",
    "Partition",
)

# States that hold resources on a node.
ACTIVE_STATES = frozenset({"R", "CG"})
PENDING_STATES = frozenset({"PD"})


def _format_arg(fields: tuple[str, ...]) -> str:
    # "Field:|" means: no width limit, "|" after the value.
    return ",".join(f"{f}:{SEP}" for f in fields)


@dataclass(frozen=True)
class Job:
    job_id: str
    array_job_id: str
    array_task_id: str  # "" when the job is not an array task
    user: str
    state: str  # compact code: R, PD, CG, CA, F, ...
    partition: str
    qos: str
    cpus: int
    mem_mb: int
    elapsed_s: int
    limit_s: int | None  # None means UNLIMITED
    submit: datetime | None
    nodelist: str
    reason: str
    name: str

    @property
    def key(self) -> str:
        """Unique id as Slurm prints it: 123 or 123_7."""
        if self.array_task_id:
            return f"{self.array_job_id}_{self.array_task_id}"
        return self.job_id

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_STATES

    @property
    def is_pending(self) -> bool:
        return self.state in PENDING_STATES

    @property
    def is_held(self) -> bool:
        return self.is_pending and "held" in self.reason.lower()

    @property
    def is_dependent(self) -> bool:
        return self.is_pending and "Dependency" in self.reason


@dataclass(frozen=True)
class Node:
    name: str
    state: str
    cpus_alloc: int
    cpus_idle: int
    cpus_other: int
    cpus_total: int
    mem_total_mb: int
    mem_alloc_mb: int
    mem_free_mb: int | None
    partitions: tuple[str, ...] = field(default=())


# --- value parsers ---------------------------------------------------------

_MEM_UNITS = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024**2, "P": 1024**3}
_MEM_RE = re.compile(r"^\s*([\d.]+)\s*([KMGTP]?)B?\s*$", re.IGNORECASE)


def parse_mem_mb(text: str) -> int:
    """'160G' -> 163840. A bare number is megabytes, as in Slurm."""
    m = _MEM_RE.match(text or "")
    if not m:
        return 0
    value, unit = float(m.group(1)), (m.group(2) or "M").upper()
    return int(value * _MEM_UNITS[unit])


def parse_duration(text: str) -> int | None:
    """Slurm time ('D-HH:MM:SS', 'HH:MM:SS', 'MM:SS', 'M') -> seconds.

    UNLIMITED returns None. Unparseable values return 0.
    """
    text = (text or "").strip()
    if text.upper() in ("UNLIMITED", "INFINITE"):
        return None
    days = 0
    if "-" in text:
        d, text = text.split("-", 1)
        if not d.isdigit():
            return 0
        days = int(d)
    parts = text.split(":")
    if not all(p.isdigit() for p in parts) or not 1 <= len(parts) <= 3:
        return 0
    nums = [int(p) for p in parts]
    if len(nums) == 1:  # minutes
        secs = nums[0] * 60
    elif len(nums) == 2:  # MM:SS
        secs = nums[0] * 60 + nums[1]
    else:
        secs = nums[0] * 3600 + nums[1] * 60 + nums[2]
    return days * 86400 + secs


def parse_tres(text: str) -> dict[str, str]:
    """'cpu=4,mem=16G,node=1' -> {'cpu': '4', 'mem': '16G', 'node': '1'}."""
    out = {}
    for item in (text or "").split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.strip())
    except ValueError:
        return None


def _int(text: str, default: int = 0) -> int:
    try:
        return int(text)
    except ValueError:
        return default


def _na(text: str) -> str:
    text = text.strip()
    return "" if text in ("N/A", "(null)") else text


# --- output parsers --------------------------------------------------------


def parse_squeue(text: str) -> list[Job]:
    n = len(SQUEUE_FIELDS)
    jobs = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(SEP)
        if len(parts) < n:
            continue
        # The name may contain the separator; everything after the
        # last fixed field belongs to it (minus the trailing separator).
        name = SEP.join(parts[n - 1 :])
        if name.endswith(SEP):
            name = name[: -len(SEP)]
        (jid, ajid, atid, user, state, part, qos, cpus, tres,
         used, limit, submit, nodes, reason) = parts[: n - 1]
        tres_d = parse_tres(tres)
        jobs.append(
            Job(
                job_id=jid.strip(),
                array_job_id=_na(ajid) or jid.strip(),
                array_task_id=_na(atid),
                user=user.strip(),
                state=state.strip(),
                partition=part.strip(),
                qos=qos.strip(),
                cpus=_int(tres_d.get("cpu", cpus), _int(cpus)),
                mem_mb=parse_mem_mb(tres_d.get("mem", "")),
                elapsed_s=parse_duration(used) or 0,
                limit_s=parse_duration(limit),
                submit=parse_time(submit),
                nodelist=_na(nodes),
                reason=_na(reason),
                name=name,
            )
        )
    return jobs


_ENV_HEADER = re.compile(r"^Environment used for (\S+)")


def parse_env_var(text: str, var: str) -> dict[str, str]:
    """Read one variable out of `sacct --env-vars` output.

    Returns {base job id: value} for every job that sacct printed, with ""
    when the job's environment lacks the variable (or is not stored, as
    for jobs started with srun). Array tasks share their array's
    environment, so they are keyed by the array job id: 123_[1-9] -> 123.
    """
    out: dict[str, str] = {}
    current = None
    prefix = var + "="
    for line in text.splitlines():
        m = _ENV_HEADER.match(line)
        if m:
            current = re.split(r"[_+]", m.group(1), maxsplit=1)[0]
            out.setdefault(current, "")
        elif current is not None and line.startswith(prefix) and not out[current]:
            out[current] = line[len(prefix):].strip()
    return out


def parse_sstat(text: str) -> dict[str, int]:
    """Current memory use per job from `sstat --allsteps`, in MB.

    Each line is one step (123.batch, 123.0, ...): JobID|TRESUsageInTot.
    The mem= value is the step's current RSS summed over its tasks; a
    job's use is the sum over its steps. Keyed by raw job id.
    """
    out: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split(SEP)
        if len(parts) < 2 or "." not in parts[0]:
            continue
        job_id = parts[0].split(".", 1)[0].strip()
        mem = parse_tres(parts[1]).get("mem")
        if mem is not None:
            out[job_id] = out.get(job_id, 0) + parse_mem_mb(mem)
    return out


def parse_sinfo(text: str) -> list[Node]:
    """Parse per-node sinfo output. A node in several partitions appears
    once per partition; those rows are merged."""
    nodes: dict[str, Node] = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(SEP)]
        if len(parts) < len(SINFO_FIELDS):
            continue
        name, state, cpus, mem, alloc, free, part = parts[: len(SINFO_FIELDS)]
        part = part.rstrip("*")
        if name in nodes:
            prev = nodes[name]
            if part and part not in prev.partitions:
                nodes[name] = Node(**{**prev.__dict__, "partitions": prev.partitions + (part,)})
            continue
        a, i, o, t = (_int(x) for x in (cpus.split("/") + ["0"] * 4)[:4])
        free_mb = _int(free, -1)
        nodes[name] = Node(
            name=name,
            state=state,
            cpus_alloc=a,
            cpus_idle=i,
            cpus_other=o,
            cpus_total=t,
            mem_total_mb=_int(mem),
            mem_alloc_mb=_int(alloc),
            mem_free_mb=None if free_mb < 0 else free_mb,
            partitions=(part,) if part else (),
        )
    return list(nodes.values())


# --- commands --------------------------------------------------------------


class SlurmError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float = 20) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise SlurmError(f"{cmd[0]} not found on PATH") from e
    except subprocess.TimeoutExpired as e:
        raise SlurmError(f"{cmd[0]} timed out after {timeout:.0f}s") from e
    if proc.returncode != 0:
        msg = proc.stderr.strip() or f"exit code {proc.returncode}"
        raise SlurmError(f"{cmd[0]}: {msg}")
    return proc.stdout


def squeue_cmd(partition: str | None = None) -> list[str]:
    # -r prints one line per array task, so counts and totals are exact.
    cmd = ["squeue", "--noheader", "--array", "--Format", _format_arg(SQUEUE_FIELDS)]
    if partition:
        cmd += ["--partition", partition]
    return cmd


def sinfo_cmd(partition: str | None = None) -> list[str]:
    cmd = ["sinfo", "--noheader", "--Node", "--Format", _format_arg(SINFO_FIELDS)]
    if partition:
        cmd += ["--partition", partition]
    return cmd


def fetch_jobs(partition: str | None = None) -> list[Job]:
    return parse_squeue(_run(squeue_cmd(partition)))


def fetch_nodes(partition: str | None = None) -> list[Node]:
    return parse_sinfo(_run(sinfo_cmd(partition)))


def sacct_env_cmd(job_ids: list[str]) -> list[str]:
    return ["sacct", "--allocations", "--env-vars", "--jobs", ",".join(job_ids)]


def fetch_env_var(job_ids: list[str], var: str, chunk: int = 200) -> dict[str, str]:
    """Look `var` up in the stored environment of each job (needs
    AccountingStoreFlags=job_env). Jobs sacct does not know yet are left out."""
    out: dict[str, str] = {}
    for i in range(0, len(job_ids), chunk):
        out.update(parse_env_var(_run(sacct_env_cmd(job_ids[i:i + chunk])), var))
    return out


def sstat_cmd(job_ids: list[str]) -> list[str]:
    return ["sstat", "--noheader", "--parsable2", "--allsteps",
            "--format=JobID,TRESUsageInTot", "--jobs", ",".join(job_ids)]


def fetch_mem_used(job_ids: list[str], chunk: int = 200) -> dict[str, int]:
    """Current memory use (MB) of running jobs, by raw job id. Pass raw
    ids (squeue's JobID), not 123_7: sstat expands that to the whole array.
    sstat answers only for your own jobs (unless you are an admin)."""
    out: dict[str, int] = {}
    for i in range(0, len(job_ids), chunk):
        out.update(parse_sstat(_run(sstat_cmd(job_ids[i:i + chunk]))))
    return out


def fetch_job_detail(job_id: str) -> str:
    return _run(["scontrol", "show", "job", job_id])
