from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from neckbeard import auth, cli
from neckbeard.config import Settings
from neckbeard.llm import Claude


@pytest.fixture
def ant_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "anthropic"
    (d / "configs").mkdir(parents=True)
    (d / "credentials").mkdir()
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(d))
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return d


def _profile(d: Path, name: str, logged_in: bool) -> None:
    files = [(d / "configs" / f"{name}.json", '{"authentication": {"type": "user_oauth"}}')]
    if logged_in:
        files.append((d / "credentials" / f"{name}.json", '{"access_token": "x"}'))
    for path, body in files:
        path.write_text(body)
        path.chmod(0o600)  # the SDK rejects group/world-writable credential files, as `ant` writes them


def test_no_credentials(ant_dir: Path) -> None:
    assert auth.resolve_credential_source(Settings()).kind == "none"


def test_profile_without_saved_login(ant_dir: Path) -> None:
    _profile(ant_dir, "default", logged_in=False)
    src = auth.resolve_credential_source(Settings())
    assert src.kind == "none" and "neckbeard login" in (src.warning or "")


def test_active_profile_login(ant_dir: Path) -> None:
    _profile(ant_dir, "work", logged_in=True)
    (ant_dir / "active_config").write_text("work\n")
    src = auth.resolve_credential_source(Settings())
    assert src.kind == "profile" and src.profile == "work" and "account login" in src.description


def test_configured_profile_wins_over_active(ant_dir: Path) -> None:
    _profile(ant_dir, "default", logged_in=True)
    _profile(ant_dir, "neckbeard", logged_in=True)
    src = auth.resolve_credential_source(Settings(anthropic_profile="neckbeard"))
    assert src.profile == "neckbeard"


def test_api_key_wins_and_warns_about_login(ant_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _profile(ant_dir, "default", logged_in=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    src = auth.resolve_credential_source(Settings())
    assert src.kind == "api_key" and "ANTHROPIC_API_KEY" in src.description
    assert src.warning and "overrides" in src.warning


def test_claude_client_uses_profile_or_key(ant_dir: Path) -> None:
    c = Claude("m", api_key="sk-ant-test")
    assert c.client.api_key == "sk-ant-test"
    _profile(ant_dir, "neckbeard", logged_in=True)
    c2 = Claude("m", profile="neckbeard")
    assert c2.client.api_key is None


def test_login_without_ant_prints_install_help(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "find_ant", lambda: None)
    result = CliRunner().invoke(cli.app, ["login"])
    assert result.exit_code == 1 and "anthropic-cli/releases" in result.output and "ANTHROPIC_API_KEY" in result.output


def test_login_runs_ant_without_api_key(monkeypatch: pytest.MonkeyPatch, ant_dir: Path) -> None:
    seen: dict = {}

    def fake_run(cmd, env, check):  # type: ignore[no-untyped-def]
        seen["cmd"], seen["env"] = cmd, env
        _profile(ant_dir, "default", logged_in=True)

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(auth, "find_ant", lambda: "/usr/bin/ant")
    monkeypatch.setattr(cli, "find_ant", lambda: "/usr/bin/ant")
    monkeypatch.setattr(auth.subprocess, "run", fake_run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-stale")
    result = CliRunner().invoke(cli.app, ["login", "--no-browser"])
    assert seen["cmd"] == ["/usr/bin/ant", "auth", "login", "--no-browser"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]  # stale key can't hijack the login
    assert result.exit_code == 0 and "Signed in" in result.output
