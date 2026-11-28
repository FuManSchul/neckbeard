"""Anthropic credentials: an API key, or a browser login via the `ant` CLI (OAuth profile).

Resolution order, first match wins:
  1. `anthropic_api_key` in config.toml, or ANTHROPIC_API_KEY
  2. ANTHROPIC_AUTH_TOKEN
  3. a login profile: `anthropic_profile` in config.toml / ANTHROPIC_PROFILE, else the active `ant` profile

The browser login itself is performed by the `ant` CLI (`ant auth login`); the Anthropic SDK then reads and
refreshes the stored profile automatically. neckbeard never sees or stores your password.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import CONFIG_FILE, Settings

ANT_INSTALL_HELP = """\
`neckbeard login` uses Anthropic's `ant` CLI for the browser sign-in, and it isn't installed.
Install it, then run `neckbeard login` again:

  # Linux / WSL: pick a version from https://github.com/anthropics/anthropic-cli/releases
  VERSION=x.y.z
  mkdir -p ~/.local/bin
  curl -fsSL "https://github.com/anthropics/anthropic-cli/releases/download/v${VERSION}/ant_${VERSION}_$(uname -s | tr A-Z a-z)_$(uname -m | sed -e s/x86_64/amd64/ -e s/aarch64/arm64/).tar.gz" \\
    | tar -xz -C ~/.local/bin ant

  # macOS
  brew install anthropics/tap/ant

Or skip the login and use an API key: set ANTHROPIC_API_KEY, or add
`anthropic_api_key = "sk-ant-..."` to @CONFIG@.""".replace("@CONFIG@", str(CONFIG_FILE))


@dataclass(frozen=True)
class CredentialSource:
    kind: str  # "api_key" | "auth_token" | "profile" | "none"
    description: str
    profile: str | None = None
    warning: str | None = None


def anthropic_config_dir() -> Path:
    if d := os.environ.get("ANTHROPIC_CONFIG_DIR"):
        return Path(d)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "anthropic"


def active_profile_name() -> str:
    try:
        name = (anthropic_config_dir() / "active_config").read_text().strip()
    except OSError:
        name = ""
    return name or "default"


def profile_has_credentials(name: str) -> bool:
    return (anthropic_config_dir() / "credentials" / f"{name}.json").is_file()


def resolve_credential_source(s: Settings) -> CredentialSource:
    """Describe which Anthropic credential neckbeard will use, without reading any secret values."""
    env_key = os.environ.get("ANTHROPIC_API_KEY")
    if s.anthropic_api_key:
        where = "ANTHROPIC_API_KEY" if env_key and env_key == s.anthropic_api_key else str(CONFIG_FILE)
        warning = None
        if s.anthropic_profile or profile_has_credentials(active_profile_name()):
            warning = "An API key is set, so it overrides your `ant` login. Unset it to use the login instead."
        return CredentialSource("api_key", f"API key (from {where})", warning=warning)
    if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return CredentialSource("auth_token", "auth token (from ANTHROPIC_AUTH_TOKEN)")
    name = s.anthropic_profile or os.environ.get("ANTHROPIC_PROFILE") or active_profile_name()
    configured = (anthropic_config_dir() / "configs" / f"{name}.json").is_file()
    if configured and profile_has_credentials(name):
        return CredentialSource("profile", f"account login (ant profile '{name}')", profile=name)
    if configured:
        return CredentialSource("none", f"ant profile '{name}' exists but has no saved login",
                                profile=name, warning="Run `neckbeard login` to sign in again.")
    return CredentialSource("none", "no Anthropic credentials found")


def find_ant() -> str | None:
    return shutil.which("ant")


def run_ant(args: list[str]) -> int:
    """Run the `ant` CLI interactively (inherits the terminal, so the browser flow and prompts work)."""
    ant = find_ant()
    if ant is None:
        raise FileNotFoundError(ANT_INSTALL_HELP)
    env = os.environ.copy()
    # A set API key or token would make `ant` report on it instead of the login being created.
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    return subprocess.run([ant, *args], env=env, check=False).returncode
