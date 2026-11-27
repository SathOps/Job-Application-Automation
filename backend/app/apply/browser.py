"""A real Chrome window with its own profile folder (data/browser-profile), separate from your normal Chrome.

Sign-ins you make in this window (e.g. LinkedIn, for Phase 3b) stay there; the app never sees or stores passwords.
"""

from __future__ import annotations

import os
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path


def kill_browser(profile_dir: Path, ps_output: str | None = None) -> list[int]:
    """Force-quit the app's Chrome (only the one using this profile folder, never your own Chrome). Returns the pids.

    Used when Chrome stops responding, e.g. after the Mac slept in the middle of a run.
    """
    marker = f"--user-data-dir={profile_dir}"
    if ps_output is None:
        ps_output = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    pids = []
    for line in ps_output.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if marker in cmd and pid.isdigit():
            pids.append(int(pid))
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    return pids


@contextmanager
def browser_session(profile_dir: Path, *, headless: bool = False):
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        kwargs = dict(headless=headless, viewport={"width": 1280, "height": 900}, accept_downloads=False)
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile_dir), channel="chrome", **kwargs)
        except Exception:  # noqa: BLE001  (Chrome not installed: fall back to Playwright's Chromium)
            ctx = pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)
        ctx.set_default_timeout(15000)
        try:
            yield ctx
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001  (Chrome already gone, e.g. force-quit after it froze)
                pass
