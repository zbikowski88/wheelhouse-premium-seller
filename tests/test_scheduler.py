"""Tests for scheduler timing helpers."""

from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo

from wheelhouse_premium_seller.scheduler import _expiration_check_due

ET = ZoneInfo("America/New_York")


class TestExpirationCheckDue:
    def test_not_due_before_5pm_et(self):
        assert not _expiration_check_due(datetime(2026, 12, 10, 16, 59, tzinfo=ET), None)

    def test_due_at_5pm_et(self):
        assert _expiration_check_due(datetime(2026, 12, 10, 17, 0, tzinfo=ET), None)

    def test_not_due_at_17_utc(self):
        # 17:00 UTC is noon ET — the old bug when the host runs on UTC
        now_et = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc).astimezone(ET)
        assert not _expiration_check_due(now_et, None)

    def test_runs_once_per_day(self):
        now = datetime(2026, 12, 10, 18, 0, tzinfo=ET)
        assert not _expiration_check_due(now, date(2026, 12, 10))

    def test_due_again_next_day(self):
        now = datetime(2026, 12, 11, 17, 30, tzinfo=ET)
        assert _expiration_check_due(now, date(2026, 12, 10))

    def test_dst_summer(self):
        # July: ET is UTC-4; 5 PM ET = 21:00 UTC
        now_et = datetime(2026, 7, 15, 21, 0, tzinfo=timezone.utc).astimezone(ET)
        assert _expiration_check_due(now_et, None)
