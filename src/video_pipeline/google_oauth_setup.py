"""Create a local, offline OAuth grant for the Drive or YouTube cloud job."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

SCOPES = {
    "drive": ("https://www.googleapis.com/auth/drive.file",),
    "youtube": ("https://www.googleapis.com/auth/youtube.force-ssl",),
}


def default_output(service: str) -> Path:
    root = Path(os.getenv("LOCALAPPDATA") or (Path.home() / ".config"))
    return root / "SwayamPrep" / "oauth" / f"{service}.json"


def _client_config(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read the selected Google OAuth client JSON") from exc
    installed = data.get("installed")
    if not isinstance(installed, dict):
        raise ValueError("Select a Google OAuth Desktop app client JSON")
    return {"installed": installed}


def save_grant(path: Path, credentials) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                           delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(credentials.to_json())
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def authorize(service: str, client_json: Path, output: Path | None = None) -> Path:
    if service not in SCOPES:
        raise ValueError("Service must be drive or youtube")

    from google.auth.transport.requests import Request
    from google_auth_oauthlib.flow import InstalledAppFlow

    output = output or default_output(service)
    flow = InstalledAppFlow.from_client_config(_client_config(client_json), SCOPES[service])
    credentials = flow.run_local_server(
        host="127.0.0.1", port=0, open_browser=True, timeout_seconds=300,
        access_type="offline", prompt="consent",
        success_message="SwayamPrep authorization completed. You may close this tab.",
    )
    granted = tuple(sorted(credentials.granted_scopes or credentials.scopes or ()))
    if granted != tuple(sorted(SCOPES[service])) or not credentials.refresh_token:
        raise ValueError("Google did not grant the exact offline scope; no token was saved")
    credentials.refresh(Request())
    save_grant(output, credentials)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", required=True, choices=tuple(SCOPES))
    parser.add_argument("--client-json", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    path = authorize(args.service, args.client_json, args.output)
    print(f"Saved {args.service} OAuth grant locally: {path}")
    print("Refresh token present; token contents were not displayed.")


if __name__ == "__main__":
    main()
