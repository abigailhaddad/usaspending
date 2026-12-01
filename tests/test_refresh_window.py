"""The default refresh window (backfill._default_fiscal_years).

2026-12-01: the window was current + prior FY only. Against the 20261106 cycle,
FY2025 Assistance sat at the 20260906 cycle and FY2024 at 20260706, and sampled
slices had really changed (rows added/removed, obligations restated), so the
mirror was silently stale for every year outside the window.
"""
import datetime
from pathlib import Path

from usaspending_archive.backfill import FIRST_ARCHIVE_FY, _default_fiscal_years

ROOT = Path(__file__).resolve().parent.parent


def _at(y, m):
    return datetime.datetime(y, m, 6, tzinfo=datetime.timezone.utc)


def test_window_keeps_three_recent_fiscal_years():
    # Dec 2026 is FY2027: FY2025 must still refresh (late-reported assistance).
    w = _default_fiscal_years(_at(2026, 12))
    assert {"2027", "2026", "2025"} <= w
    # Sep 2026 is still FY2026.
    w = _default_fiscal_years(_at(2026, 9))
    assert {"2026", "2025", "2024"} <= w and "2027" not in w


def test_rotation_covers_every_older_year_within_a_fiscal_year():
    # Every FY from the archive's first through FY-3 must be re-ingested at least
    # once across the 12 months of a fiscal year.
    seen = set()
    for y, m in [(2026, 10), (2026, 11), (2026, 12)] + [(2027, m) for m in range(1, 10)]:
        w = _default_fiscal_years(_at(y, m))
        assert len(w) == 5
        seen |= w
    assert {str(y) for y in range(FIRST_ARCHIVE_FY, 2025)} <= seen


def test_serve_rebuild_uses_backfill_window():
    wf = (ROOT / ".github" / "workflows" / "refresh.yml").read_text()
    assert "backfill --print-window" in wf
