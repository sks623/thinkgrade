import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import requests
from src.pipeline.config import GEMINI_API_KEY, GEMINI_ENDPOINT_TEMPLATE

endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model="gemini-4-argon", key=GEMINI_API_KEY)

# Test 1: plain generateContent
body1 = {
    "contents": [{"parts": [{"text": "What is the capital of France?"}]}]
}
r1 = requests.post(endpoint, json=body1, timeout=30)
print("Plain test status:", r1.status_code)
if r1.status_code == 200:
    print("Plain test usage:", r1.json().get("usageMetadata"))

# Test 2: with googleSearch tool
body2 = {
    "contents": [{"parts": [{"text": "What is the latest news today?"}]}],
    "tools": [{"googleSearch": {}}]
}
r2 = requests.post(endpoint, json=body2, timeout=30)
print("GoogleSearch tool test status:", r2.status_code)
if r2.status_code != 200:
    print("GoogleSearch tool error:", r2.text[:200])
else:
    print("GoogleSearch tool usage:", r2.json().get("usageMetadata"))
