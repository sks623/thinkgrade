import pytest

from src.video_pipeline.content import Blocked
from src.video_pipeline.telegram import TelegramPublisher


class MemoryDrive:
    def __init__(self):
        self.rows = {}
        self.next_id = 0

    def find(self, parent, name):
        value = self.rows.get((parent, name))
        return {"id": value[0]} if value else None

    def json(self, identifier):
        return next(value[1] for value in self.rows.values() if value[0] == identifier)

    def put_json(self, parent, name, value):
        row = self.find(parent, name)
        identifier = row["id"] if row else str(self.next_id)
        if not row:
            self.next_id += 1
        self.rows[(parent, name)] = (identifier, value.copy())
        return identifier


class Response:
    status_code = 200

    @staticmethod
    def json():
        return {"ok": True, "result": {"message_id": 18}}


class Session:
    def __init__(self, response=None, error=None):
        self.response = response or Response()
        self.error = error
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


def test_telegram_post_is_recorded_and_rerun_does_not_duplicate(monkeypatch, tmp_path):
    import src.video_pipeline.telegram as module

    session = Session()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "not-logged")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHANNEL", "@swayamprep_test")
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    pdf = tmp_path / "digest.pdf"
    pdf.write_bytes(b"verified digest")
    drive = MemoryDrive()

    result = TelegramPublisher(drive, "edition-folder").publish_pdf(pdf, "2026-12-04", "2026-12-03")
    again = TelegramPublisher(drive, "edition-folder").publish_pdf(pdf, "2026-12-04", "2026-12-03")

    assert result["status"] == "sent"
    assert result["message_id"] == 18
    assert again == result
    assert session.calls == 1


def test_ambiguous_telegram_send_blocks_retry_to_prevent_duplicate(monkeypatch, tmp_path):
    import requests
    import src.video_pipeline.telegram as module

    session = Session(error=requests.Timeout())
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "not-logged")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHANNEL", "@swayamprep_test")
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    pdf = tmp_path / "digest.pdf"
    pdf.write_bytes(b"verified digest")
    drive = MemoryDrive()

    with pytest.raises(Blocked, match="check the channel"):
        TelegramPublisher(drive, "edition-folder").publish_pdf(pdf, "2026-12-04", "2026-12-03")
    with pytest.raises(Blocked, match="outcome is uncertain"):
        TelegramPublisher(drive, "edition-folder").publish_pdf(pdf, "2026-12-04", "2026-12-03")

    assert session.calls == 1
    assert drive.json(drive.find("edition-folder", "telegram-post.json")["id"])["status"] == "unknown"


def test_known_telegram_rejection_is_logged_for_a_controlled_retry(monkeypatch, tmp_path):
    import src.video_pipeline.telegram as module

    class Rejected(Response):
        status_code = 400

        @staticmethod
        def json():
            return {"ok": False, "error_code": 400}

    session = Session(response=Rejected())
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "not-logged")
    monkeypatch.setenv("VIDEO_TELEGRAM_CHANNEL", "@swayamprep_test")
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    pdf = tmp_path / "digest.pdf"
    pdf.write_bytes(b"verified digest")
    drive = MemoryDrive()

    with pytest.raises(Blocked, match="rejected"):
        TelegramPublisher(drive, "edition-folder").publish_pdf(pdf, "2026-12-04", "2026-12-03")
    state = drive.json(drive.find("edition-folder", "telegram-post.json")["id"])
    assert state["status"] == "failed"
