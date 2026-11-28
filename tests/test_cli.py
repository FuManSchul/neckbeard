from __future__ import annotations

from contextlib import asynccontextmanager

import anthropic
from typer.testing import CliRunner

from neckbeard import cli
from neckbeard.llm import describe_api_error


def test_describe_credentials_error() -> None:
    msg = describe_api_error(anthropic.CredentialsError("Credentials file not found at /x/default.json"))
    assert msg.startswith("No working Anthropic credentials") and "ANTHROPIC_API_KEY" in msg


def test_ask_without_credentials_prints_one_line_error(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    class Boom:
        async def research(self, *a, **kw):  # type: ignore[no-untyped-def]
            raise anthropic.CredentialsError("Credentials file not found at /x/default.json (profile 'default').")

    @asynccontextmanager
    async def fake_open(settings=None):  # type: ignore[no-untyped-def]
        yield Boom()

    monkeypatch.setattr(cli, "open_researcher", fake_open)
    result = CliRunner().invoke(cli.app, ["ask", "shed floorplan?"])
    assert result.exit_code == 1
    assert "No working Anthropic credentials" in result.output
    assert "Traceback" not in result.output
