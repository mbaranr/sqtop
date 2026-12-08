"""Small formatting helpers for the tables."""

from __future__ import annotations

from rich.text import Text


def mem(mb: int | None) -> str:
    if mb is None:
        return "-"
    if mb <= 0:
        return "0"
    for unit, size in (("P", 1024**3), ("T", 1024**2), ("G", 1024)):
        if mb >= size:
            v = mb / size
            return f"{v:.1f}{unit}" if v < 10 else f"{v:.0f}{unit}"
    return f"{mb}M"


def dur(secs: int | None) -> str:
    """Compact duration: 45s, 12m, 3h04m, 2d05h. None means unlimited."""
    if secs is None:
        return "∞"
    if secs < 60:
        return f"{secs}s"
    m = secs // 60
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h{m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d{h:02d}h"


def clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def pct(part: int, whole: int) -> float:
    return 100.0 * part / whole if whole else 0.0


def level_style(p: float) -> str:
    if p >= 90:
        return "red"
    if p >= 70:
        return "yellow"
    return "green"


def bar(p: float, width: int = 20) -> Text:
    """A filled bar for a percentage, coloured by how full it is."""
    p = max(0.0, min(100.0, p))
    filled = round(p / 100 * width)
    t = Text()
    t.append("█" * filled, style=level_style(p))
    t.append("░" * (width - filled), style="grey35")
    return t


STATE_STYLE = {
    "R": "bold green",
    "CG": "cyan",
    "PD": "yellow",
    "S": "magenta",
    "CF": "cyan",
    "F": "bold red",
    "NF": "bold red",
    "OOM": "bold red",
    "TO": "red",
    "CA": "red",
}


def state(code: str, held: bool = False) -> Text:
    if held:
        return Text(code, style="magenta")
    return Text(code, style=STATE_STYLE.get(code, ""))
