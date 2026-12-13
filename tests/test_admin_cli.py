from app.admin_cli import dev_setup, main
from app.agent_gateway import authorize


def use_db(tmp_path, monkeypatch, env="development"):
    monkeypatch.setenv("GNOME_DB_PATH", str(tmp_path / "cli.db"))
    monkeypatch.setenv("GNOME_ENV", env)


def test_dev_setup_issues_working_token(tmp_path, monkeypatch):
    use_db(tmp_path, monkeypatch)

    result = dev_setup(
        "Demo Co", "owner@example.com", "basic",
        "worker", ["jobs:work"],
    )

    assert result["token"].startswith("gna_")
    agent = authorize(result["token"], "jobs:work")
    assert agent["business_id"] == result["business_id"]


def test_dev_setup_refused_in_production(tmp_path, monkeypatch, capsys):
    use_db(tmp_path, monkeypatch, env="production")

    assert main(["dev-setup"]) == 1
    assert "development" in capsys.readouterr().err


def test_issue_token_requires_active_workspace(tmp_path, monkeypatch):
    use_db(tmp_path, monkeypatch)

    assert main([
        "issue-token", "--business-id", "99", "--operator", "me",
    ]) == 1
