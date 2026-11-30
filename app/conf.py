"""How the web server was started and where its files are. Only the web server's modules import this."""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOBDIR = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
HOST = os.environ.get("HOST", "127.0.0.1")
PASSWORD = os.environ.get("PASSWORD", "")
# beside the job: past years' files as uploaded, and the job built from each
ARCHIVE = Path(JOBDIR).parent / "archive"
YEARDIR = Path(JOBDIR).parent / "years"


def endgame():
    """From 6 pm Sunday through Monday, local time (TZ in docker-compose.yml): the last surprises are being
    fitted onto trucks that are staged, loaded and then out delivering, so the plan should hold still.
    Uploads ask before re-solving, and a late stop is fitted in rather than reshuffling every truck."""
    now = time.localtime()
    return now.tm_wday == 6 and now.tm_hour >= 18 or now.tm_wday == 0
