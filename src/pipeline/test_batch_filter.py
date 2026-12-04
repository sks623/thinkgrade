import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import json
import requests
from src.pipeline.config import (
    GEMINI_API_KEY,
    GEMINI_ENDPOINT_TEMPLATE,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
    STAGE1_MODELS,
    STAGE2_MODELS,
)
from src.pipeline.new_filter_runner import parse_json_resilient, get_prompts

IE_FILTER_PROMPT, _ = get_prompts()
IE_FILTER_PROMPT = IE_FILTER_PROMPT.replace("2026-10-31", "2026-11-01")

def test_gemini_batch(prompt, user_payload):
    endpoint = GEMINI_ENDPOINT_TEMPLATE.format(model="gemini-3.8-flash", key=GEMINI_API_KEY)
    body = {
        "contents": [{"parts": [{"text": f"{prompt}\n\nINPUT DATA:\n{user_payload}"}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }
    r = requests.post(endpoint, json=body, timeout=60)
    r.raise_for_status()
    parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
    content = "".join(p.get("text", "") for p in parts)
    return parse_json_resilient(content)

def test_glm_batch(prompt, user_payload):
    headers = {"Authorization": f"Bearer {ZAI_API_KEY}", "Content-Type": "application/json"}
    body = {
        "model": STAGE1_MODELS["glm"],
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": user_payload},
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "low",
        "temperature": 0.1,
    }
    r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=120)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return parse_json_resilient(content)

ep_dir = Path("downloads/2026-11-01/indian_express/extracted_pages")
batch_text = "\n\n".join([f"=== PAGE {i} ===\n" + (ep_dir / f"page_{i:02d}.txt").read_text(encoding="utf-8") for i in [1, 2, 3]])
user_payload = f"publication_date: 2026-11-01\n{batch_text}"

print("Calling Gemini 3.8 Flash...")
res_gem = test_gemini_batch(IE_FILTER_PROMPT, user_payload)
print("Gemini articles found:", len(res_gem.get("articles", [])))
print("Sample Gemini article:", res_gem.get("articles", [])[:1])

print("\nCalling Z.AI GLM-5.3-Flash...")
res_glm = test_glm_batch(IE_FILTER_PROMPT, user_payload)
print("GLM articles found:", len(res_glm.get("articles", [])))
print("Sample GLM article:", res_glm.get("articles", [])[:1])
