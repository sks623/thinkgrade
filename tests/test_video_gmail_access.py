import base64
import json
from datetime import date
from urllib.parse import quote, urlencode

import pytest

from src.video_pipeline import gmail_access as gmail


EDITION = date(2026, 11, 24)
ASSET = "https://pdf.indianexpress.com/pdfupload/subepaper/ie-kolkata-24-11-2026.pdf"


def issue_message(asset=ASSET, host=gmail.PUBLISHER, *, tracked=True):
    filepath = base64.b64encode(asset.encode("ascii")).decode("ascii")
    viewer = f"https://{host}{gmail.VIEWER}?" + urlencode({"filepath": filepath})
    url = viewer
    if tracked:
        url = "https://sample.r.eu-west-1.awstrack.me/L0/" + quote(viewer, safe="") + "/1/example"
    html = f'<a href="{url}">Read today&apos;s issue</a>'
    data = base64.urlsafe_b64encode(html.encode("ascii")).decode("ascii").rstrip("=")
    return {"mimeType": "multipart/alternative", "parts": [
        {"mimeType": "text/html", "body": {"data": data}},
    ]}


@pytest.mark.parametrize("tracked", [False, True])
def test_link_only_mail_maps_exact_issue_to_official_download(tracked):
    payload = issue_message(tracked=tracked)
    assert list(gmail.pdf_parts(payload)) == []
    assert gmail.edition_download_link(payload, EDITION) == (
        "https://accounts.indianexpress.com/cron/check/pdf/redirect?" + urlencode({"f": ASSET})
    )


def test_download_link_rejects_wrong_date_city_and_hosts():
    assert gmail.edition_download_link(issue_message(), date(2026, 11, 23)) is None
    assert gmail.edition_download_link(issue_message(ASSET.replace("kolkata", "delhi")), EDITION) is None
    assert gmail.edition_download_link(issue_message(host="example.test"), EDITION) is None
    assert gmail.edition_download_link(issue_message(ASSET.replace(gmail.PDF_HOST, "example.test")), EDITION) is None


def test_saving_another_download_never_replaces_the_existing_input(monkeypatch, tmp_path):
    target = tmp_path / "pipeline" / "paper.pdf"
    gmail.save_issue(target, b"generation input", EDITION)
    monkeypatch.setattr(gmail, "validate_ie_pdf", lambda data, edition: data == b"generation input")
    gmail.save_issue(target, b"a later download", EDITION)
    assert target.read_bytes() == b"generation input"
    assert list(target.parent.iterdir()) == [target]


def test_cloud_grant_can_be_loaded_from_environment_without_a_token_file(monkeypatch, tmp_path):
    grant = {
        "client_id": "client.apps.googleusercontent.com",
        "client_secret": "client-secret",
        "refresh_token": "refresh-token",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": [gmail.SCOPE],
    }
    monkeypatch.setenv("VIDEO_GMAIL_OAUTH_JSON", json.dumps(grant))

    credentials = gmail.load_grant(tmp_path / "missing-token.json")

    assert credentials.refresh_token == "refresh-token"
    assert credentials.scopes == [gmail.SCOPE]


def test_pdf_size_limit_accommodates_large_weekend_editions():
    assert gmail.MAX_PDF_BYTES >= 100 * 1024 * 1024


def test_download_issued_pdf_retries_403_with_browser_headers(monkeypatch):
    calls = []

    class FakeResponse:
        is_redirect = False

        def __init__(self, status_code, headers, body=b""):
            self.status_code = status_code
            self.headers = headers
            self._body = body

        def iter_content(self, _chunk_size):
            if self._body:
                yield self._body

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class FakeSession:
        def __init__(self):
            self.headers = {}

        def get(self, url, **_kwargs):
            calls.append((url, dict(self.headers)))
            if len(calls) == 1:
                return FakeResponse(403, {"Server": "CloudFront", "X-Cache": "Error from cloudfront"})
            return FakeResponse(200, {"Content-Type": "application/pdf"}, b"%PDF-1.7 ok")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(gmail.requests, "Session", FakeSession)
    monkeypatch.setattr(gmail.time, "sleep", lambda _s: None)

    url = f"https://{gmail.PUBLISHER}/cron/check/pdf/redirect?f={quote(ASSET, safe='')}"
    assert gmail.download_issued_pdf(url) == b"%PDF-1.7 ok"
    assert len(calls) == 2
    assert "Mozilla/5.0" in calls[0][1]["User-Agent"]
