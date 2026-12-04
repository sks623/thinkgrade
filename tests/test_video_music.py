from array import array
import base64
import math
from decimal import Decimal

from src.video_pipeline.music import RATE, CHANNELS, crossfade_pcm, extract_audio, pcm_metrics
from src.video_pipeline.usage import estimate_usd


def test_lyria_audio_extracts_both_interaction_response_shapes():
    encoded = base64.b64encode(b"test-audio").decode()
    direct = extract_audio({"output_audio": {"data": encoded, "mime_type": "audio/mpeg"}})
    nested = extract_audio({"steps": [{"type": "model_output", "content": [
        {"type": "audio", "data": encoded, "mime_type": "audio/mpeg"}]}]})
    assert direct == nested == (b"test-audio", "audio/mpeg")


def test_circular_fold_preserves_stereo_and_creates_one_second_overlap():
    frames = RATE * 30
    samples = array("h")
    for i in range(frames):
        value = round(8000 * math.sin(2 * math.pi * 220 * i / RATE))
        samples.extend((value, value))
    folded, remaining_frames = crossfade_pcm(samples.tobytes())
    assert remaining_frames == RATE * 29
    assert len(folded) == remaining_frames * CHANNELS * 2
    assert pcm_metrics(folded)["peak_dbfs"] < 0


def test_lyria_clip_usage_is_estimated_per_song():
    assert estimate_usd("lyria_music", None, None, 0, 0, {"songs": 1}) == Decimal("0.04")
