import pytest
import requests
from src.pipeline.config import (
    GEMINI_API_KEY,
    DEEPSEEK_API_KEY,
    ZAI_API_KEY,
    STAGE1_MODELS,
    STAGE2_MODELS,
    DEEPSEEK_ENDPOINT,
    ZAI_ENDPOINT,
    GEMINI_ENDPOINT_TEMPLATE,
)


def test_deepseek_connectivity():
    assert DEEPSEEK_API_KEY, "DeepSeek API key is missing"
    r = requests.post(
        DEEPSEEK_ENDPOINT,
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
        json={"model": STAGE1_MODELS["deepseek"], "messages": [{"role": "user", "content": "ping"}]},
        timeout=15,
    )
    assert r.status_code == 200, f"DeepSeek failed: {r.text}"
    data = r.json()
    assert "choices" in data and len(data["choices"]) > 0


def test_zai_glm_connectivity():
    assert ZAI_API_KEY, "Z.AI GLM API key is missing"
    r = requests.post(
        ZAI_ENDPOINT,
        headers={"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"},
        json={"model": STAGE1_MODELS["glm"], "messages": [{"role": "user", "content": "ping"}]},
        timeout=15,
    )
    assert r.status_code == 200, f"Z.AI failed: {r.text}"
    data = r.json()
    assert "choices" in data and len(data["choices"]) > 0


def test_gemini_connectivity():
    assert GEMINI_API_KEY, "Gemini API key is missing"
    endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model=STAGE2_MODELS["gemini"], key=GEMINI_API_KEY)
    r = requests.post(
        endpoint,
        headers={"Content-Type": "application/json"},
        json={"contents": [{"parts": [{"text": "ping"}]}]},
        timeout=15,
    )
    assert r.status_code == 200, f"Gemini failed: {r.text}"
    data = r.json()
    assert "candidates" in data and len(data["candidates"]) > 0
