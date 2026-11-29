"""The email workflow opens an issue when a real run fails or is cancelled (the notify job, copied from ota-watch).
Dry-run and example dispatches are tests and open no issue."""
from pathlib import Path
from types import SimpleNamespace as NS

import yaml

WF = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github" / "workflows" / "usaspending_digest.yml").read_text())
NOTIFY = WF["jobs"]["notify"]


def fires(event, result, example=False, mode=""):
    """Evaluate the notify job's if: expression, translated to Python, for one run."""
    expr = NOTIFY["if"].strip().removeprefix("${{").removesuffix("}}")
    expr = expr.replace("&&", " and ").replace("||", " or ").replace("!inputs", " not inputs").replace("always()", "True")
    names = {"needs": NS(digest=NS(result=result)), "github": NS(event_name=event), "inputs": NS(example=example, mode=mode)}
    return eval(expr, {}, names)


def test_notify_runs_after_the_main_job_with_only_issue_permission():
    assert NOTIFY["needs"] == "digest"
    assert NOTIFY["permissions"] == {"issues": "write"}
    assert WF["permissions"]["contents"] == "write"          # the workflow's own permissions are unchanged
    run = NOTIFY["steps"][0]["run"]
    assert 'title="USAspending awards email run failed"' in run
    assert "gh issue comment" in run and "gh issue create" in run   # comments on the open issue, else opens one


def test_notify_fires_for_a_failed_or_cancelled_scheduled_run():
    assert fires("schedule", "failure") and fires("schedule", "cancelled")
    assert not fires("schedule", "success") and not fires("schedule", "skipped")


def test_notify_skips_dry_run_and_example_dispatches_but_not_draft():
    assert not fires("workflow_dispatch", "failure", mode="dry-run")
    assert not fires("workflow_dispatch", "failure", example=True, mode="dry-run")
    assert not fires("workflow_dispatch", "failure", example=True, mode="draft")
    assert fires("workflow_dispatch", "failure", mode="draft")
    assert fires("workflow_dispatch", "cancelled", mode="draft")
