"""Docautomate: fills Word templates with candidate/employer data and produces PDFs."""
import os as _os
import time as _time

__version__ = "0.1.0"

# The program counts days, delays and „today“ and stamps the history (SQLite datetime('now','localtime')) in
# Bulgarian time. The server's clock is UTC: the services get TZ=Europe/Sofia from systemd, but a command run by
# hand (python -m docautomate.<command>) did not, and its history lines came out two hours early (03.12.2026).
# Every command imports this package first, so the zone is settled here. A TZ that is set always wins.
BG_TZ = "Europe/Sofia"


def use_bulgarian_time(environ=_os.environ, tzset=getattr(_time, "tzset", None)) -> bool:
    """Set TZ to Bulgarian time when it is unset and the platform can apply it at once (Windows has no tzset and
    keeps its own clock settings). Returns True when it set the zone."""
    if environ.get("TZ") or tzset is None:
        return False
    environ["TZ"] = BG_TZ
    tzset()
    return True


use_bulgarian_time()
