import json

import pytest

from src.video_pipeline.google_oauth_setup import SCOPES, _client_config, default_output


def test_service_scopes_are_minimal():
    assert SCOPES["drive"] == ("https://www.googleapis.com/auth/drive.file",)
    assert SCOPES["youtube"] == ("https://www.googleapis.com/auth/youtube.force-ssl",)


def test_client_config_accepts_desktop_client(tmp_path):
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "id"}}), encoding="utf-8")
    assert _client_config(client) == {"installed": {"client_id": "id"}}


def test_client_config_rejects_non_desktop_client(tmp_path):
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"web": {"client_id": "id"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Desktop app"):
        _client_config(client)


def test_default_grants_live_under_user_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_output("drive") == tmp_path / "SwayamPrep" / "oauth" / "drive.json"
