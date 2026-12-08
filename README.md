# sqtop

A terminal UI for watching a live Slurm queue. It shows every job,
cluster-wide CPU and memory use, per-node load, and a summary for
each user. It refreshes every few seconds.

```
┌ Cluster ────────────────────────────────────────────────────────────────────────────┐
│CPU ██████████░░░░░░░░░░░░░░░░░░░░ 56/176 (32%)  idle 120                            │
│MEM ██████████████████████░░░░░░░░ 474G/658G (72%)  free 184G                        │
│Nodes 2 (2 mixed)   Jobs 27 running · 863 pending (127 held, 3 on dependency)  ...   │
└─────────────────────────────────────────────────────────────────────────────────────┘
┌ Users (3) ──────────────────────────────────────┐┌ Nodes (2) ───────────────────────┐
│ User    Run  Pend  Held  CPUs ▼  CPU%   Mem ... ││ Node   State  CPUs alloc     ... │
└─────────────────────────────────────────────────┘└──────────────────────────────────┘
┌ Jobs (886) ─────────────────────────────────────────────────────────────────────────┐
│ JobID         User   St  Partition  QOS  Name  Tasks  CPUs  Mem  Used  Elapsed ... │
└─────────────────────────────────────────────────────────────────────────── (a) ─────┘
```

## Install and run

It needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). Run it on a
host where `squeue`, `sinfo`, `sstat` and `scontrol` work.

```sh
uv run sqtop                  # from the repo
uv tool install .             # or install the `sqtop` command for your user
sqtop -i 10 -u alice          # refresh every 10s, start filtered to alice
sqtop -p gpu                  # only one partition
sqtop --demo                  # made-up data, no cluster needed
```

## Keys

| Key | Action |
|---|---|
| `/` | Filter jobs by text. Every word must match the job id, user, name, partition, QOS, state, reason, nodes, or the Claude session's title, folder or id. |
| `esc` | Clear all filters |
| `s` | Cycle the state filter: all, running, pending, other |
| `m` | Show only your own jobs |
| `a` | Group pending array tasks into one row, or show one row per task |
| `enter` | On a job: show `scontrol show job`, and the Claude session it came from with a `claude --resume` command. On a user: filter jobs to that user (press again to clear). |
| click a header | Sort by that column; click again to reverse |
| `tab` | Move between the users, nodes and jobs tables |
| `r` | Refresh now |
| `p` | Pause or resume refreshing |
| `+` / `-` | Refresh faster or slower |
| `q` | Quit |

## What the numbers mean

- **Running** counts jobs in state `R` or `CG`, the states that hold
  resources. **Pending** counts state `PD`. **Other** is everything else
  that `squeue` still lists, such as `CA` or `F`.
- **Held** is a pending job whose reason contains "held", such as
  `JobHeldUser` or `JobHeldAdmin`. Held jobs count as pending.
- **Wait CPUs / Wait Mem** (per user) and **Waiting for resources**
  (cluster) add up the requests of pending jobs that are not held.
  Held jobs cannot start until someone releases them, so they are left out.
- **CPU% / Mem%** for a user is their running jobs' share of the
  whole cluster's CPUs and memory.
- Job CPUs and memory come from `tres-alloc`. That is the allocation
  for a running job and the request for a pending one.
- Cluster and node totals come from `sinfo`. Nodes in more than one
  partition are counted once.
- Array tasks are fetched one per line (`squeue --array`), so counts and
  totals are exact. Grouping with `a` changes only the display.
- **Used** is a running job's memory in use now: the current RSS of
  all its steps, from `sstat`. It turns yellow at 70% of the job's
  **Mem** and red at 90%. `sstat` answers only for your own jobs, so the
  column is blank for other users' jobs, and for pending ones.
- **Age** is the time since the job was submitted. **Elapsed** turns
  yellow when a job has used more than 90% of its time limit.

## Claude sessions

The **Claude session** column shows which Claude Code session submitted
each of your jobs, by the session's title. This only works for your own
jobs.

- Claude Code sets `CLAUDE_CODE_SESSION_ID` in the shells it runs, and
  `sbatch` copies the environment into the job.
- The cluster must store job environments
  (`AccountingStoreFlags=job_env`). sqtop reads the id back with
  `sacct --env-vars`, once for each new job.
- The title and folder come from the transcript,
  `~/.claude/projects/*/<id>.jsonl` (or under `$CLAUDE_CONFIG_DIR`). A
  name set with `/rename` wins over the title Claude chose. When the
  transcript is not found, the column shows the first 8 characters of the id.
- The column is blank for other users' jobs, for jobs started with
  `srun` or `salloc` (Slurm stores no environment for them), and for jobs
  submitted outside Claude.

## Layout

- `src/sqtop/slurm.py`: runs `squeue` / `sinfo` / `sstat` / `scontrol` and parses their output.
- `src/sqtop/claude.py`: finds the Claude session that submitted each of your jobs.
- `src/sqtop/stats.py`: cluster and per-user totals, and array-task grouping.
- `src/sqtop/app.py`: the [Textual](https://textual.textualize.io/) app.
- `src/sqtop/demo.py`: made-up `squeue` / `sinfo` output for `--demo` and tests.

## Tests

```sh
uv run pytest
```

The parser and stats tests use fixed text. The app tests drive the UI
headless with Textual's pilot. None of them need a cluster.
