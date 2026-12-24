"""A spawned process must not outlive the process that started it.

Job children and study pool processes call :func:`start_parent_watch` once. The
module imports nothing heavy, so a pool initializer can use it at once.
"""

from __future__ import annotations

import multiprocessing
import os
import threading
import time


def exit_with_parent() -> None:
    """End this process as soon as the process that spawned it is gone.

    Without this, killing the worker would leave its children running jobs
    that nobody heartbeats; the reaper would then fail a job that is still
    writing results. The same holds for the pool processes of a study, which
    would keep computing (and holding memory) for nobody.
    """
    parent = multiprocessing.parent_process()
    if parent is None:
        return
    while True:
        time.sleep(1.0)
        if not parent.is_alive():
            os._exit(1)


def start_parent_watch() -> None:
    """Run :func:`exit_with_parent` in a background thread."""
    threading.Thread(target=exit_with_parent, name="parent-watch", daemon=True).start()
