"""The email workflow uses topic-mail's shared pieces, pinned to one commit: the send-mode action builds the email
step's arguments, and the notify workflow opens an issue when a real run fails or is cancelled (dry-run and example
dispatches are tests and open no issue; topic-mail's own tests cover that rule)."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF_PATH = ROOT / ".github" / "workflows" / "usaspending_digest.yml"
WF = yaml.safe_load(WF_PATH.read_text())
NOTIFY = WF["jobs"]["notify"]
PIN = "3d09370028740339283578e4c96206193b0f730a"


def test_topic_mail_is_pinned_to_one_commit_everywhere():
    refs = re.findall(r"abigailhaddad/topic-mail[^\s@]*@(\S+)", WF_PATH.read_text() + (ROOT / "requirements-digest.txt").read_text())
    assert refs and set(refs) == {PIN}, refs


def test_email_step_uses_send_mode_with_the_default_rules():
    step = next(s for s in WF["jobs"]["digest"]["steps"] if s.get("name") == "Build the email")
    assert step["uses"] == f"abigailhaddad/topic-mail/.github/actions/send-mode@{PIN}"
    w = step["with"]
    assert w["run"].startswith("python -m usaspending_digest.run ") and "${{" not in w["run"]
    assert (w["example"], w["mode"], w["send-enabled"], w["preview-to"]) == (
        "${{ inputs.example }}", "${{ inputs.mode }}", "${{ vars.SEND_ENABLED }}", "${{ secrets.PREVIEW_TO }}")
    assert step["env"]["RELEASE"] == "${{ inputs.release }}"
    assert set(w) == {"run", "example", "mode", "send-enabled", "preview-to"}   # every other option at its default


def test_notify_job_calls_topic_mail_after_the_main_job():
    assert NOTIFY["needs"] == "digest" and NOTIFY["if"] == "always()"
    assert NOTIFY["uses"] == f"abigailhaddad/topic-mail/.github/workflows/notify.yml@{PIN}"
    assert NOTIFY["permissions"] == {"issues": "write"}
    assert WF["permissions"]["contents"] == "write"          # the workflow's own permissions are unchanged
    assert NOTIFY["with"] == {"result": "${{ needs.digest.result }}", "title": "USAspending awards email run failed",
                              "example": "${{ inputs.example == true }}", "mode": "${{ inputs.mode || '' }}",
                              "show_event": True}
