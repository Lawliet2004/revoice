"""Google OAuth through a Revoice-only Cloud CLI profile."""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import DATA

PROFILE = DATA / "google-cloud"


def executable():
    name = "gcloud.cmd" if os.name == "nt" else "gcloud"
    for root in (DATA / "tools", Path.home(), Path(os.getenv("LOCALAPPDATA", "")) / "Google" / "Cloud SDK"):
        path = root / "google-cloud-sdk" / "bin" / name
        if path.is_absolute() and path.is_file():
            return str(path)
    return shutil.which(name)


def run(*args, timeout=25):
    cli = executable()
    if not cli:
        raise ValueError("Install the Google Cloud CLI and restart Revoice.")
    # Keep the user's active account, credential overrides and project out of this profile.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CLOUDSDK_")}
    env.update(CLOUDSDK_CONFIG=str(PROFILE), CLOUDSDK_CORE_DISABLE_USAGE_REPORTING="true",
               CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK="true")
    try:
        PROFILE.mkdir(mode=0o700, parents=True, exist_ok=True)
        result = subprocess.run([cli, "auth", *args, "--quiet"], env=env, text=True,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Google Cloud CLI didn’t respond. Try signing in again.") from None
    if result.returncode:
        raise ValueError("Google authorization failed. Sign in again under Accounts.")
    return result.stdout.strip()


def validate_project(project):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]|[0-9]{6,20}", project):
        raise ValueError("Enter the Google Cloud project ID or number, not its display name.")


@dataclass(frozen=True)
class GoogleLogin:
    project: str
    account: str

    def __post_init__(self):
        validate_project(self.project)
        if not re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+", self.account):
            raise ValueError("Sign in to Google to use Gemini.")

    def headers(self):
        token = run("print-access-token", "--account=" + self.account)
        if not token or not token.isascii() or not token.isprintable():
            raise ValueError("Google sign-in expired. Sign in again.")
        return {"Authorization": "Bearer " + token, "x-goog-user-project": self.project}


def login(project):
    validate_project(project)
    run("login", "--brief", "--force", timeout=300)
    account = run("list", "--filter=status:ACTIVE", "--format=value(account)")
    identity = GoogleLogin(project, account)
    identity.headers()
    return {"google_project": project, "google_account": account, "provider": "google"}


def selected(settings):
    return GoogleLogin(settings["google_project"], settings["google_account"])
