"""Solving the current job in the background: every change to the stops starts a full solve of every truck."""
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import work
from conf import JOBDIR
from job import Job

SOLVING = {}    # while a solve runs in the background: "since" and "until", as epoch seconds
SOLVE_LOCK = threading.Lock()
AGAIN = threading.Event()    # the stops changed while a solve was running


def start_solve():
    """Solve in the background so no web request waits on it: Cloudflare drops an origin after 100 seconds.
    The solve runs as its own process because OR-Tools holds the interpreter lock for the whole search,
    which in a thread would stall every page until it finished.

    Called while a solve is running, it means the stops have changed: that solve is answering yesterday's
    question, so it is stopped and a new one starts from the stops as they are now."""
    if not SOLVE_LOCK.acquire(blocking=False):
        AGAIN.set()
        return

    def run():
        try:
            while True:
                AGAIN.clear()
                seconds = int(float(Job(JOBDIR).config["solve_minutes"]) * 60)
                SOLVING.update(since=time.time(), until=time.time() + seconds)
                work.run("geocode", JOBDIR)
                if Job(JOBDIR).active():
                    # its own process group, so stopping it takes the parallel searches with it
                    solve = subprocess.Popen([sys.executable, str(Path(__file__).with_name("plan.py")), "solve", JOBDIR,
                                              "--seconds", str(seconds - 10)], stdout=subprocess.DEVNULL, start_new_session=True)
                    while solve.poll() is None:
                        if AGAIN.wait(1):
                            os.killpg(solve.pid, signal.SIGKILL)
                            solve.wait()
                if not AGAIN.is_set():
                    return
        finally:
            SOLVING.clear()
            SOLVE_LOCK.release()
            # a change that arrived in the instant between the last check and the release
            if AGAIN.is_set():
                start_solve()
    threading.Thread(target=run, daemon=True).start()
