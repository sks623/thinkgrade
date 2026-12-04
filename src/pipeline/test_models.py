import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import requests
import json
from src.pipeline.config import GEMINI_API_KEY, GEMINI_ENDPOINT_TEMPLATE, ZAI_API_KEY, ZAI_ENDPOINT, STAGE1_MODELS

def test_gemini():
    endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model="gemini-3.8-flash", key=GEMINI_API_KEY)
    body = {
        "contents": [{"parts": [{"text": "Return a JSON object with key 'status' set to 'ok' and 'model' set to 'gemini-3.8-flash'"}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }
    r = requests.post(endpoint, json=body, timeout=30)
    print("Gemini 3.8 Flash Status:", r.status_code)
    print("Gemini Response:", r.json()["candidates"][0]["content"]["parts"][0]["text"])

def test_zai():
    headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
    body = {
        "model": STAGE1_MODELS["glm"],
        "messages": [
            {"role": "user", "content": "Return a JSON object with key 'status' set to 'ok' and 'model' set to 'glm-5.3-flash'"},
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "low",
        "temperature": 0.1,
    }
    r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=30)
    print("Z.AI Status:", r.status_code)
    print("Z.AI Response:", r.json()["choices"][0]["message"]["content"])

if __name__ == "__main__":
    test_gemini()
    test_zai()
