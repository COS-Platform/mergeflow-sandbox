"""mergeflow-sandbox ci-v2.yml's touched-only selector (.github/scripts/ci_select.py), its step helper (.github/scripts/ci_pick.sh)
and the workflow's wiring, held to each other | tier: unit | unique: the only check on ci_select.py, ci_pick.sh and
ci-v2.yml (owner ruling 2026-12-28: a PR's CI takes 10 minutes, HARD; touched tests only, never a full run).

Stdlib + PyYAML; no network. The selector runs on this checkout's own tree.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".github/scripts"
WF = ROOT / ".github/workflows/ci-v2.yml"


def _load_selector():
    spec = importlib.util.spec_from_file_location("ci_select", SCRIPTS / "ci_select.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ci_select"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sel():
    cwd = os.getcwd()
    os.chdir(ROOT)   # select() walks repo-relative roots
    try:
        yield _load_selector()
    finally:
        os.chdir(cwd)


def wf() -> dict:
    return yaml.safe_load(WF.read_text())


# ── the selector ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_guard_exists(sel):
    for g in sel.ALL_GUARDS:
        assert (ROOT / g).is_file(), f"guard {g} is missing"


def test_a_readme_change_runs_only_the_guard(sel):
    assert sel.select(["README.md"])["unit"][1] == list(sel.GUARDS["unit"])


def test_an_app_change_runs_its_test(sel):
    assert sel.select(["app.py"])["unit"][1][0] == "test_app.py"


# ── ci_pick: only exit 3 skips ───────────────────────────────────────────────────────────────────────────────────────

def _pick(tmp_path: Path, rc: int, out: str = "x") -> subprocess.CompletedProcess:
    fake = tmp_path / "fake_select.py"
    fake.write_text(f"import sys\nprint({out!r}, end='')\nsys.exit({rc})\n")
    script = f'. "{SCRIPTS / "ci_pick.sh"}" || exit 1\nif ci_pick tests; then echo "RUN:$CI_T"; else echo SKIP; fi\n'
    env = dict(os.environ, CI_SELECT_PY=str(fake), GITHUB_WORKSPACE=str(ROOT))
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


def test_ci_pick_runs_on_0_skips_on_3_and_fails_on_anything_else(tmp_path):
    assert _pick(tmp_path, 0, "tests/a.py").stdout.strip() == "RUN:tests/a.py"
    assert _pick(tmp_path, 3, "").stdout.strip() == "SKIP"
    for rc in (1, 2, 127):
        p = _pick(tmp_path, rc)
        assert p.returncode == 1 and "SELECTOR ERROR" in p.stdout and "SKIP" not in p.stdout, rc
    p = _pick(tmp_path, 0, "")
    assert p.returncode == 1 and "empty selection" in p.stdout


# ── the workflow ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_triggers_are_pull_request_and_merge_group_only():
    on = wf().get("on") or wf().get(True)
    assert set(on) == {"pull_request", "merge_group"}


def test_every_job_has_a_10_minute_timeout():
    for name, job in wf()["jobs"].items():
        assert job.get("timeout-minutes") == 10, f"{name}: timeout-minutes must be 10 (HARD)"


def test_the_required_check_is_an_always_aggregator_over_every_job():
    jobs = wf()["jobs"]
    gate = jobs["test"]
    assert gate["name"] == "test" and gate["if"] == "always()"
    assert set(gate["needs"]) == set(jobs) - {"test"}


def test_the_unit_job_goes_loud_red_on_a_full_suite_and_runs_the_guard_unconditionally(sel):
    steps = wf()["jobs"]["unit"]["steps"]
    assert "LOUD RED" in steps[0]["name"] and '[ "$SEL" != ALL ]' in steps[0]["run"]
    guard = next(s for s in steps if s.get("name", "").startswith("Guards"))
    assert "if" not in guard and all(g in guard["run"] for g in sel.GUARDS["unit"])


def test_every_selected_step_asks_through_ci_pick():
    for job in wf()["jobs"].values():
        for s in job.get("steps", []):
            run = s.get("run", "")
            if "ci_pick " in run:
                assert '. "$GITHUB_WORKSPACE/.github/scripts/ci_pick.sh" || exit 1' in run
            assert "ci_select.py filter" not in run, "call filter only through ci_pick"
