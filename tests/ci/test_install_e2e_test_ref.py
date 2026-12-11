"""A rerun against the same candidate can use fixed test drivers from another ref.

Each source leg runs its "Use test drivers from" step exactly as the workflow ships it, in a
checkout of a candidate whose origin also holds a branch with a fixed tests/install driver.
The leg must then run the fixed driver while everything else, the clean-tree guard and the
commits the bare clone serves stay the candidate's.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import hermes_yaml
import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
LEG_WORKFLOWS = ("install-e2e-run.yml", "install-e2e-windows-run.yml", "install-e2e-macos-run.yml")
_GIT_ENV = {"GIT_AUTHOR_NAME": "e2e", "GIT_AUTHOR_EMAIL": "e2e@example.invalid",
            "GIT_COMMITTER_NAME": "e2e", "GIT_COMMITTER_EMAIL": "e2e@example.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **_GIT_ENV}).stdout.strip()


def _overlay_step(workflow: str) -> dict:
    jobs = hermes_yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))["jobs"]
    [step] = [step for job in jobs.values() for step in job.get("steps", [])
              if step.get("name", "").startswith("Use test drivers from")]
    return step


@pytest.fixture
def candidate(tmp_path):
    """A leg checkout at the candidate; origin also has fix/tests, which changes one driver and adds one."""
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "tests" / "install").mkdir(parents=True)
    (work / "tests" / "install" / "driver.sh").write_text("candidate driver\n")
    (work / "product.py").write_text("candidate product\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "candidate")
    sha = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "fix/tests")
    (work / "tests" / "install" / "driver.sh").write_text("fixed driver\n")
    (work / "tests" / "install" / "new-helper.sh").write_text("new helper\n")
    (work / "product.py").write_text("product change that must not reach the leg\n")
    _git(work, "commit", "-qam", "fix the test")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "add helper")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(origin))
    leg = tmp_path / "leg"
    _git(tmp_path, "clone", "-q", str(origin), str(leg))
    _git(leg, "checkout", "-q", "--detach", sha)
    return leg, sha


@pytest.mark.parametrize("workflow", LEG_WORKFLOWS)
def test_fixed_drivers_run_against_the_unchanged_candidate(workflow, candidate):
    leg, sha = candidate
    step = _overlay_step(workflow)
    assert step["if"] == "inputs.test-ref != ''"
    subprocess.run(["bash", "-c", step["run"]], cwd=leg, check=True, capture_output=True,
                   env={**os.environ, **_GIT_ENV, "TEST_REF": "fix/tests"})

    assert (leg / "tests" / "install" / "driver.sh").read_text() == "fixed driver\n"
    assert (leg / "tests" / "install" / "new-helper.sh").read_text() == "new helper\n"
    assert (leg / "product.py").read_text() == "candidate product\n"
    assert _git(leg, "rev-parse", "HEAD") == sha
    # The drivers' guard before they bare-clone the checkout as the installer's repo.
    assert _git(leg, "status", "--porcelain", "-uno") == ""
    served = leg.parent / "serve.git"
    _git(leg.parent, "clone", "-q", "--bare", str(leg), str(served))
    assert _git(served, "show", f"{sha}:tests/install/driver.sh") == "candidate driver"


def test_every_source_leg_gets_the_test_ref():
    jobs = hermes_yaml.safe_load((WORKFLOWS / "install-e2e.yml").read_text(encoding="utf-8"))["jobs"]
    legs = {name: job for name, job in jobs.items()
            if any(job.get("uses", "").endswith(workflow) for workflow in LEG_WORKFLOWS)}
    assert legs
    for name, job in legs.items():
        assert job["with"].get("test-ref") == "${{ inputs.test-ref }}", name
