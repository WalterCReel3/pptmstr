"""
What one ``store._apply`` step costs as a link conversation grows.

Builds a store of 20 running root sessions paired into 10 links and sends N peer
messages across them through the reducer itself, so every message is filed,
routed and refused exactly as in a run. The conversation is shaped like a real
one: senders alternate on each link, every fourth message asks for an answer,
the next one answers it, every tenth corrects the sender's previous message
(``supersedes``), and each recipient reads its inbox every 25 turns on its
link (``--read-every``; 0 is never, the worst case for undelivered mail), so the
table holds delivered and undelivered mail, answered and open questions, and
superseded ones.

Then it times one ordinary intent's step -- a ``StateChanged`` on a session that
is in no link, which touches no peer state -- ``--repeat`` times against that
same snapshot (``_apply`` is pure, so each call does the same work), and prints
median and p95 per N. ``--profile N`` adds a cProfile of the timed step at that
N, sorted by cumulative time.

    .venv/bin/python scripts/measure_reducer_step.py
    .venv/bin/python scripts/measure_reducer_step.py --sizes 2000 --profile 2000
"""

from __future__ import annotations

import argparse
import cProfile
import io
import pstats
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pptmstr.channels.records import EVERY_CHANNEL  # noqa: E402
from pptmstr.intents import (  # noqa: E402
    AgentSpawned,
    ChannelLinked,
    Intent,
    PeerInboxRead,
    PeerSent,
    StateChanged,
)
from pptmstr.model import AgentState, ConcernId, NodeId, Snapshot  # noqa: E402
from pptmstr.store import _apply  # noqa: E402

LINKS = 10


def _spawned(session: str) -> AgentSpawned:
    return AgentSpawned(
        node_id=(session, None),
        parent=None,
        task="do a thing",
        model="claude-opus-5",
        started_at=0.0,
        cwd="/w",
    )


def _base() -> tuple[Snapshot, list[tuple[str, NodeId, NodeId]]]:
    """Twenty linked roots and one root in no link; each link as (name, a, b)."""
    snap = Snapshot.empty()
    pairs: list[tuple[str, NodeId, NodeId]] = []
    for i in range(LINKS):
        a, b = f"s{2 * i:02d}", f"s{2 * i + 1:02d}"
        snap, _ = _apply(snap, _spawned(a), 0.0)
        snap, _ = _apply(snap, _spawned(b), 0.0)
        name = f"ch{i}"
        snap, _ = _apply(snap, ChannelLinked(f"k{i}", name, frozenset({a, b}), "c", 1.0), 1.0)
        pairs.append((name, (a, None), (b, None)))
    snap, _ = _apply(snap, _spawned("lone"), 0.0)
    assert len(snap.channels) == LINKS, "a link was refused"
    return snap, pairs


def build(messages: int, read_every: int = 25) -> Snapshot:
    """
    The store after ``messages`` peer messages; asserts none was refused. A
    recipient reads every ``read_every`` turns on its link; 0 is never.
    """
    snap, pairs = _base()
    last_by: dict[NodeId, ConcernId] = {}
    open_question: dict[str, ConcernId] = {}
    t = 2.0
    for n in range(messages):
        name, a, b = pairs[n % LINKS]
        turn = n // LINKS
        sender, recipient = (a, b) if turn % 2 == 0 else (b, a)
        cid: ConcernId = f"c-{n + 1:012x}"
        kind = turn % 4
        fields: dict[str, object] = {}
        if kind == 0:
            fields["needs_answer"] = True
        elif kind == 1 and name in open_question:
            fields["re"] = open_question.pop(name)
        if turn % 10 == 9 and sender in last_by and "re" not in fields:
            fields["supersedes"] = last_by[sender]
        intent: Intent = PeerSent(
            sender, f"rq{n}", cid, name, "the subject", "the body text", t, **fields  # type: ignore[arg-type]
        )
        snap, _ = _apply(snap, intent, t)
        if cid not in snap.concerns:
            raise SystemExit(f"message {n} ({fields}) was refused")
        if kind == 0:
            open_question[name] = cid
        last_by[sender] = cid
        t += 0.01
        if read_every and turn % read_every == read_every - 1:
            snap, _ = _apply(snap, PeerInboxRead(recipient, f"rr{n}", t, EVERY_CHANNEL), t)
            t += 0.01
    return snap


_TIMED = StateChanged(("lone", None), AgentState.THINKING, "thinking")


def timed(snap: Snapshot, repeat: int) -> list[float]:
    now = 10_000.0
    _apply(snap, _TIMED, now)  # warm
    out = []
    for _ in range(repeat):
        start = time.perf_counter()
        _apply(snap, _TIMED, now)
        out.append((time.perf_counter() - start) * 1000.0)
    return out


def p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


def profile(snap: Snapshot, repeat: int) -> str:
    prof = cProfile.Profile()
    prof.enable()
    for _ in range(repeat):
        _apply(snap, _TIMED, 10_000.0)
    prof.disable()
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(30)
    return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else None)
    parser.add_argument("--sizes", type=int, nargs="+", default=[0, 500, 2000, 5000])
    parser.add_argument("--repeat", type=int, default=30)
    parser.add_argument("--read-every", type=int, default=25, metavar="TURNS")
    parser.add_argument("--profile", type=int, default=None, metavar="N")
    args = parser.parse_args()

    head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    print(
        f"HEAD {head} (plus working tree); {LINKS} links; read every {args.read_every} turns;"
        f" n={args.repeat} per size"
    )
    print(f"{'messages':>8} {'concerns':>8} {'median ms':>10} {'p95 ms':>8} {'build s':>8}")
    for size in args.sizes:
        start = time.perf_counter()
        snap = build(size, args.read_every)
        built = time.perf_counter() - start
        samples = timed(snap, args.repeat)
        print(
            f"{size:>8} {len(snap.concerns):>8} {statistics.median(samples):>10.3f}"
            f" {p95(samples):>8.3f} {built:>8.1f}",
            flush=True,
        )
        if args.profile == size:
            print(profile(snap, args.repeat))


if __name__ == "__main__":
    main()
