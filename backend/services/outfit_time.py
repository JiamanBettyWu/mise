"""The single-tenant wardrobe uses New York calendar days on every host."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

OUTFIT_TZ = ZoneInfo("America/New_York")


def outfit_today() -> date:
    return datetime.now(OUTFIT_TZ).date()
