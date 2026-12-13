"""scripts/publish_daily.py against a throwaway repository and a local bare 'GitHub': nothing leaves this machine."""
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")


def run(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def issue(work: Path, latest: str, outlook: str = "2026-12-13"):
    (work / "study/v3").mkdir(parents=True, exist_ok=True)
    (work / "study/g20").mkdir(parents=True, exist_ok=True)
    (work / "study/v3/current_issue.json").write_text(json.dumps({"horizons": {"7": {"latest_issue": latest}}}))
    (work / "study/g20/meta.json").write_text(json.dumps({"issue_date": outlook}))
    (work / "study/v3/window_h7.parquet").write_bytes(f"inputs {latest} {outlook}".encode())


@pytest.fixture
def repo(tmp_path, monkeypatch):
    bare, work = tmp_path / "remote.git", tmp_path / "work"
    run(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    work.mkdir()
    run(work, "init", "-q", "-b", "main")
    run(work, "config", "user.email", "t@example.org")
    run(work, "config", "user.name", "test")
    issue(work, "2026-12-05", "2026-12-12")
    (work / "notes.txt").write_text("work in progress")
    run(work, "add", "study")
    run(work, "commit", "-q", "-m", "start")
    run(work, "push", "-q", str(bare), "main")
    spec = importlib.util.spec_from_file_location("publish_daily", ROOT / "scripts/publish_daily.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "APP", work)
    monkeypatch.setattr(m, "REMOTE", str(bare))
    monkeypatch.delenv("RINDA_DAILY_PUSH", raising=False)
    return m, work, bare


def test_publishes_outlook_daily_and_model_inputs_only_on_a_new_pass(repo):
    m, work, bare = repo
    issue(work, "2026-12-05", "2026-12-13")                          # new outlook, same pass
    assert m.main() == 0
    files = run(bare, "show", "--name-only", "--format=%s", "main").splitlines()
    assert files[0].startswith("Daily refresh: outlook issued 2026-12-13")
    assert "study/g20/meta.json" in files and "study/v3/window_h7.parquet" not in files
    assert "notes.txt" not in run(bare, "ls-tree", "-r", "--name-only", "main")   # other files never committed

    issue(work, "2026-12-11", "2026-12-14")                          # new pass: model inputs go too
    assert m.main() == 0
    assert "study/v3/window_h7.parquet" in run(bare, "show", "--name-only", "--format=", "main").splitlines()
    assert m.main() == 0                                              # nothing new: no empty commit
    assert run(bare, "rev-list", "--count", "main") == "3"


def test_never_pushes_other_unpushed_work(repo):
    m, work, bare = repo
    run(work, "add", "notes.txt")
    run(work, "commit", "-q", "-m", "Half-finished feature")
    issue(work, "2026-12-05", "2026-12-13")
    assert m.main() == 1
    assert run(bare, "rev-list", "--count", "main") == "1"


def test_switch_off(repo, monkeypatch):
    m, work, bare = repo
    monkeypatch.setenv("RINDA_DAILY_PUSH", "off")
    issue(work, "2026-12-05", "2026-12-13")
    assert m.main() == 0
    assert run(work, "rev-list", "--count", "main") == "1"
