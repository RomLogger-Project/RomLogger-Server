"""All read SQL of the Web Console, by feature (fixed SQL, parameter binding only).

Conventions
- ``data`` is ``"real"`` (source_kind <> 'synthetic') or ``"synthetic"``; real and
  synthetic observations are never merged into one series/statistic.
- Time windows are half-open ``[lo, hi)`` in UTC and are always bounded by the caller.
- Missing values are never filled: a record without a value has no point, and
  breaks are emitted as ``None`` so charts do not draw lines across gaps.

Modules: common (classes, marker classification), catalog, overview, logs, series,
trips, export. This package re-exports their public functions so routes can use
``from . import queries as q``.
"""
from .catalog import *  # noqa: F401,F403
from .common import *  # noqa: F401,F403
from .common import _cls, _iso, _marker_keep, _ms, _run_cls_ctes  # noqa: F401
from .export import *  # noqa: F401,F403
from .logs import *  # noqa: F401,F403
from .logs import _run_item  # noqa: F401
from .overview import *  # noqa: F401,F403
from .series import *  # noqa: F401,F403
from .series import _bucket_points, _scope, _with_breaks  # noqa: F401
from .trips import *  # noqa: F401,F403
