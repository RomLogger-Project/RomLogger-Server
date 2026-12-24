"""RomRaider Logger compatible log files built from the ECU records of a run.

One row per ECU record, one column per item, like ``romraiderlog_*.csv``: first column
``Time (msec)`` (from the first row of the file), then ``name (unit)``; comma separated,
CRLF, no BOM, and only rows in which every column has a value.

The columns of a RomRaider log never change, so a new file starts whenever they would:
when the measured items change, when an item appears that the file does not have, or when
an item has not been read for ``MAX_AGE``. Slowly changing items may be read in turns by
the device; between two readings (never longer than ``MAX_AGE``) the last value is repeated.
"""
from __future__ import annotations

import csv
import io
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta
from decimal import Decimal

from .http import csv_safe

MAX_AGE = timedelta(seconds=5)     # the longest time a value is repeated
LOOK_AHEAD = 50                    # records read ahead to find the columns of a file
UNITS = {"deg": "degrees"}         # as written by RomRaider

Record = tuple[datetime, object, list, list]     # captured_at, profile revision, item ids, values


def fmt(v: float) -> str:
    """Shortest exact decimal text, without exponent and without a trailing ``.0``."""
    if v == int(v):
        return str(int(v))
    s = repr(v)
    return s if "e" not in s else format(Decimal(s), "f")


def label(pid: str, name: object, unit: object) -> str:
    text = " ".join(str(pid if name in (None, "") else name).split())
    if unit not in (None, ""):
        text += f" ({' '.join(UNITS.get(str(unit), str(unit)).split())})"
    return csv_safe(text)


def _header(cols: list[str], defined: dict) -> str:
    names = [label(p, *defined.get(p, (None, None))) for p in cols]
    names = [f"{n} [{p}]" if names.count(n) > 1 else n for p, n in zip(cols, names)]
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerow(["Time (msec)", *names])
    return buf.getvalue()


def logs(records: Iterable[Record],
         definition: Callable[[object], dict]) -> Iterator[tuple[datetime, str] | str]:
    """Yield ``(start, header line)`` for every new file, followed by its rows.

    ``records`` are in time order; ``definition`` gives the items (id -> (name, unit), in
    column order) of a profile revision.
    """
    it = iter(records)
    ahead: deque[Record] = deque()
    group, last, seen = None, {}, {}
    while True:
        # Columns of the next file: what is read in the records just ahead.
        while len(ahead) < LOOK_AHEAD and (r := next(it, None)) is not None:
            ahead.append(r)
        if not ahead:
            return
        start, prid = ahead[0][0], ahead[0][1]
        defined = definition(prid)
        found = set()
        for t, p, pids, _ in ahead:
            if t - start > MAX_AGE or (p != prid and definition(p) != defined):
                break
            found.update(pids)
        cols = [p for p in defined if p in found] + sorted(found - defined.keys())
        # Values read just before are still valid if only an item was added or went away.
        keep = [c for c in cols if group == defined and c in seen]
        last, seen = {c: last[c] for c in keep}, {c: seen[c] for c in keep}
        group, t0, first = defined, None, True
        while True:
            r = ahead.popleft() if ahead else next(it, None)
            if r is None:
                return
            t, p, pids, vals = r
            if first:
                for c in [c for c in seen if t - seen[c] > MAX_AGE]:
                    del last[c], seen[c]
            elif ((p != prid and definition(p) != defined) or not found.issuperset(pids)
                  or any(t - s > MAX_AGE for c, s in seen.items() if c not in pids)):
                ahead.appendleft(r)
                break
            first = False
            for c, v in zip(pids, vals):
                last[c], seen[c] = fmt(v), t
            if len(last) < len(cols):
                continue             # not every item has been read yet
            if t0 is None:
                t0 = t
                yield t0, _header(cols, defined)
            yield f"{(t - t0) // timedelta(milliseconds=1)},{','.join([last[c] for c in cols])}\r\n"
