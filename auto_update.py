"""Supervise the local subtitle worker and fast-forward trusted GitHub main updates."""

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent
INTERVAL = 3600
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PYTHON = Path(sys.executable)
if PYTHON.name.lower() == "pythonw.exe":
    PYTHON = PYTHON.with_name("python.exe")
REMOTE_PATH = "paolino16/ani-rss-subtitle-sidecar"
ORIGINS = {
    prefix + REMOTE_PATH + suffix
    for prefix in ("https://github.com/", "git@github.com:", "ssh://git@ssh.github.com:443/")
    for suffix in ("", ".git")
}


def git(*args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes")
    result = subprocess.run(["git", *args], cwd=ROOT, env=env, check=True, capture_output=True,
                            timeout=90, creationflags=NO_WINDOW)
    return result.stdout.decode("utf-8").strip()


def unchanged(commit):
    return (git("branch", "--show-current") == "main" and git("rev-parse", "HEAD") == commit
            and not git("status", "--porcelain", "--untracked-files=no"))


def candidate():
    if git("remote", "get-url", "origin") not in ORIGINS:
        raise RuntimeError("Unexpected update origin")
    old = git("rev-parse", "HEAD")
    if not unchanged(old):
        logging.warning("Automatic update skipped: local edits or non-main branch")
        return None
    git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    new = git("rev-parse", "refs/remotes/origin/main")
    if old == new:
        logging.info("Update check: main is current at %s", old[:10])
        return None
    git("merge-base", "--is-ancestor", old, new)
    changed = git("diff", "--name-only", old, new).splitlines()
    paths = git("ls-tree", "-r", "--name-only", new).splitlines()
    for name in paths:
        if name.startswith("data/") or name == "ani-rss-subtitles.user.js":
            raise RuntimeError("Refusing to update local pairing or runtime data")
        if name.endswith(".py"):
            compile(git("show", new + ":" + name), name, "exec")
    script = git("show", new + ":userscript/ani-rss-subtitles.user.js")
    if "const initialPairing = '';" not in script or "// @downloadURL  https://raw.githubusercontent.com/" not in script:
        raise RuntimeError("Missing portable userscript")
    return old, new, any(name.endswith(".py") or name == "requirements.txt" for name in changed)


def start_worker():
    process = subprocess.Popen([str(PYTHON), "-B", "sidecar.py", "serve", "--managed-worker"],
                               cwd=ROOT, stdin=subprocess.PIPE, creationflags=NO_WINDOW)
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 15
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open("http://127.0.0.1:17790/health", timeout=1) as response:
                if json.load(response)["pid"] == process.pid:
                    return process
        except (OSError, ValueError, KeyError):
            time.sleep(0.2)
    stop_worker(process)
    raise RuntimeError("New worker did not become ready")


def stop_worker(process):
    process.stdin.close()
    process.wait()


def apply_update(process, old, new, restart):
    if restart:
        stop_worker(process)
    try:
        if not unchanged(old):
            raise RuntimeError("Working copy changed while waiting for the worker")
        git("merge", "--ff-only", new)
        subprocess.run([str(PYTHON), "-B", "sidecar.py", "prepare"], cwd=ROOT, check=True,
                       capture_output=True, timeout=30, creationflags=NO_WINDOW)
        if restart:
            process = start_worker()
        logging.info("Automatic update %s -> %s, worker restarted: %s", old[:10], new[:10], restart)
    except Exception:
        logging.exception("Update failed, restoring the previous clean checkout")
        # Only undo our own just-applied fast-forward. Never discard local edits.
        if unchanged(new):
            git("reset", "--keep", old)
            subprocess.run([str(PYTHON), "-B", "sidecar.py", "prepare"], cwd=ROOT,
                           timeout=30, capture_output=True, creationflags=NO_WINDOW)
        if restart:
            process = start_worker()
    return process


def supervise():
    process = start_worker()
    logging.info("Automatic update enabled: checking GitHub main hourly")
    delay = 10
    try:
        while True:
            try:
                code = process.wait(timeout=delay)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise RuntimeError(f"Subtitle worker exited unexpectedly ({code})")
            delay = INTERVAL
            if not (ROOT / "data" / "auto-update").is_file():
                continue
            try:
                change = candidate()
            except (OSError, RuntimeError, SyntaxError, ValueError, subprocess.SubprocessError):
                logging.exception("Update check failed, retrying in 15 minutes")
                delay = 900
                continue
            if change:
                process = apply_update(process, *change)
    finally:
        if process.poll() is None:
            stop_worker(process)
