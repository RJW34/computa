"""Bug reports: scrubbing, local save, and GitHub Issues URL generation."""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

import pytest
from click.testing import CliRunner

from abso.core import feedback
from abso.main import cli


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("USERNAME", "jsmith")
    monkeypatch.setenv("COMPUTERNAME", "GAMINGRIG")
    monkeypatch.setattr(feedback, "build_report", lambda: "computa 1.4.2\nGPU: AMD Radeon\nlog line")
    return tmp_path


def test_scrub_removes_who_the_user_is() -> None:
    text = (
        r"C:\Users\Jane Doe\AppData\x.log C:\\Users\\jsmith\\y D:/Users/bob/z "
        "owner jsmith on gamingrig, mail a.b@example.com, jsmithers stays"
    )

    scrubbed = feedback.scrub(text)

    for secret in ("Jane Doe", "bob", "gamingrig", "a.b@example.com"):
        assert secret not in scrubbed
    assert "owner <user> on <computer>" in scrubbed
    assert "jsmithers stays" in scrubbed


def test_send_saves_scrubbed_report_and_returns_github_issue_url() -> None:
    result = feedback.send_feedback(r"screen went black at C:\Users\jsmith\log on GAMINGRIG")

    assert result["sent"] is False
    assert result["mode"] == "github_issues"
    issue_url = str(result["issue_url"])
    assert issue_url.startswith("https://github.com/RJW34/computa/issues/new?")
    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(issue_url).query)
    assert "screen went black" in parsed["title"][0]
    assert "jsmith" not in parsed["body"][0]
    assert "GAMINGRIG" not in parsed["body"][0]
    assert "GPU: AMD Radeon" in parsed["body"][0]

    saved = Path(str(result["saved_to"])).read_text(encoding="utf-8")
    assert "jsmith" not in saved
    assert "GAMINGRIG" not in saved
    assert "log line" in saved


def test_cli_feedback_json_returns_github_issue_url() -> None:
    result = CliRunner().invoke(cli, ["feedback", "it broke", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["data"]["mode"] == "github_issues"
    assert payload["data"]["issue_url"].startswith("https://github.com/RJW34/computa/issues/new?")
    assert Path(payload["data"]["saved_to"]).is_file()


def test_cli_refuses_an_empty_message() -> None:
    result = CliRunner().invoke(cli, ["feedback", "   ", "--json"])

    assert result.exit_code == 1
    assert "Describe the problem first." in result.output
