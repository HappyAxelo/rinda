"""Publish the daily forecast outputs to GitHub so the hosted RINDA (Render) shows the same forecast as this computer.

Called at the end of habitat-forecast/scripts/run_g20_daily.ps1 when the job succeeded. It commits only the forecast
outputs under study/ and pushes main. It never commits anything else, and it refuses to push when doing so would also
publish other unpushed work or when GitHub has commits this copy does not.

- The daily outlook files (study/g20, about 0.4 MB), the site-forecast tables and, after a refit, the models and model
  card are committed whenever they change.
- The large model-input files (study/v3/*.parquet, about 40 MB together) are committed only when the site forecast
  reaches a new satellite pass (about every 6 days), to keep the repository from growing by 40 MB a day.

Turn it off with RINDA_DAILY_PUSH=off. Exit code 0 = published or nothing new; 1 = not published (see the message).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
REMOTE = os.environ.get("RINDA_PUSH_REMOTE", "ssh://git@ssh.github.com:443/HappyAxelo/rinda.git")
BRANCH = "main"
SMALL = ["study/g20", "study/v3/current_issue.json", "study/v3/product_h7.csv", "study/v3/product_h14.csv",
         "study/v3/model_card.json", "study/v3/operational_h7.joblib", "study/v3/operational_h14.joblib"]  # models: on refit only
BIG = ["study/v3/s1_50m.parquet", "study/v3/window_h7.parquet", "study/v3/window_h14.parquet"]
PREFIX = "Daily refresh:"
GIT = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
ENV = os.environ | {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=30", "GIT_TERMINAL_PROMPT": "0"}


def git(*args: str, check: bool = True, timeout: int = 180) -> str:
    r = subprocess.run([GIT, *args], cwd=APP, env=ENV, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout.strip()


def latest_issue(text: str | None) -> str:
    try:
        return json.loads(text)["horizons"]["7"]["latest_issue"]
    except Exception:
        return ""


def main() -> int:
    if os.environ.get("RINDA_DAILY_PUSH", "").lower() in ("off", "0", "no"):
        print("publish: off (RINDA_DAILY_PUSH=off)")
        return 0
    if git("rev-parse", "--abbrev-ref", "HEAD") != BRANCH:
        print(f"publish: not published: this copy is not on {BRANCH}")
        return 1

    now = latest_issue((APP / "study/v3/current_issue.json").read_text(encoding="utf-8"))
    before = latest_issue(git("show", "HEAD:study/v3/current_issue.json", check=False))
    tracked_big = set(git("ls-files", "--", *BIG).splitlines())
    paths = SMALL + [p for p in BIG if now != before or p not in tracked_big]
    paths = [p for p in paths if (APP / p).exists()]

    git("add", "--", *paths)
    changed = git("diff", "--cached", "--name-only", "--", *paths).splitlines()
    if changed:
        meta = json.loads((APP / "study/g20/meta.json").read_text(encoding="utf-8"))
        msg = (f"{PREFIX} outlook issued {meta.get('issue_date', '?')}, site forecast to the {now or '?'} pass\n\n"
               f"Written by the daily task (run_g20_daily.ps1, scripts/publish_daily.py). {len(changed)} files"
               + ("; model inputs updated for the new pass." if now != before else "; model inputs unchanged."))
        git("commit", "--only", "-q", "-m", msg, "--", *paths)       # --only: anything else staged stays uncommitted
        print(f"publish: committed {len(changed)} files ({git('rev-parse', '--short', 'HEAD')})")
    else:
        print("publish: no forecast output changed since the last commit")

    # Push only daily-refresh commits, and only on top of what GitHub has.
    git("fetch", "-q", REMOTE, BRANCH)
    if subprocess.run([GIT, "merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD"], cwd=APP, env=ENV).returncode != 0:
        print("publish: not pushed: GitHub has commits this copy does not have. Pull first, then push by hand.")
        return 1
    pending = git("log", "--format=%s", "FETCH_HEAD..HEAD").splitlines()
    if not pending:
        print("publish: GitHub is already up to date")
        return 0
    other = [s for s in pending if not s.startswith(PREFIX)]
    if other:
        print(f"publish: not pushed: {len(other)} other unpushed commit(s) would go too, e.g. '{other[0][:70]}'. "
              "Push them by hand when ready; the forecast commits will go with them.")
        return 1
    git("push", "-q", REMOTE, f"HEAD:{BRANCH}", timeout=300)
    git("update-ref", f"refs/remotes/origin/{BRANCH}", "HEAD", check=False)
    print(f"publish: pushed {len(pending)} commit(s) to GitHub; the hosted copy updates after its checks pass")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                                           # the log must say why, not show a traceback
        print(f"publish: not published: {e}")
        sys.exit(1)
