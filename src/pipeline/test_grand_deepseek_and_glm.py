from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.pipeline.config import (
    DEEPSEEK_API_KEY,
    DEEPSEEK_ENDPOINT,
    OUTPUTS_DIR,
    STAGE1_MODELS,
    ZAI_API_KEY,
    ZAI_ENDPOINT,
)
from src.pipeline.run_grand_gemini38_flash import assemble_grand_prompt

TARGET_IE_DATE = "2026-11-01"


def test_deepseek_grand(prompt: str) -> dict[str, Any]:
    print("\n" + "=" * 70)
    print("1. TESTING DEEPSEEK-V4.1-FLASH ON GRAND PAYLOAD")
    print("=" * 70)
    print(f"  Model   : {STAGE1_MODELS['deepseek']}")
    print(f"  Endpoint: {DEEPSEEK_ENDPOINT}")
    print(f"  Payload : {len(prompt):,} characters (~{len(prompt)//4:,} tokens)")
    print("  Sending request (timeout=600s)...")

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": STAGE1_MODELS["deepseek"],
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.2,
        "max_tokens": 8192,
    }

    start = time.time()
    result: dict[str, Any] = {"model": STAGE1_MODELS["deepseek"]}
    try:
        r = requests.post(DEEPSEEK_ENDPOINT, headers=headers, json=body, timeout=600)
        elapsed = time.time() - start
        result["status_code"] = r.status_code
        result["elapsed_seconds"] = round(elapsed, 2)

        if r.status_code == 200:
            res_json = r.json()
            choice = res_json.get("choices", [{}])[0]
            msg = choice.get("message", {})
            content = msg.get("content", "")
            finish_reason = choice.get("finish_reason", "unknown")
            usage = res_json.get("usage", {})

            result["success"] = True
            result["finish_reason"] = finish_reason
            result["usage"] = usage
            result["char_count"] = len(content)

            print(f"  -> SUCCESS in {elapsed:.1f}s! Finish reason: {finish_reason}")
            print(f"  -> Input tokens : {usage.get('prompt_tokens', 0):,}")
            print(f"  -> Output tokens: {usage.get('completion_tokens', 0):,}")
            print(f"  -> Output length: {len(content):,} characters")

            out_file = OUTPUTS_DIR / TARGET_IE_DATE / "grand_output_deepseek.md"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(content, encoding="utf-8")
            result["output_file"] = str(out_file)
        else:
            result["success"] = False
            result["error_text"] = r.text[:1500]
            print(f"  -> [FAILED] HTTP {r.status_code} in {elapsed:.1f}s:")
            print(f"     {r.text[:500]}")

    except Exception as e:
        elapsed = time.time() - start
        result["success"] = False
        result["error"] = str(e)
        result["elapsed_seconds"] = round(elapsed, 2)
        print(f"  -> [EXCEPTION] Failed after {elapsed:.1f}s: {e}")

    return result


def test_glm_grand(prompt: str) -> dict[str, Any]:
    print("\n" + "=" * 70)
    print("2. TESTING Z.AI GLM-5.3-FLASH ON GRAND PAYLOAD")
    print("=" * 70)
    print(f"  Model   : {STAGE1_MODELS['glm']}")
    print(f"  Endpoint: {ZAI_ENDPOINT}")
    print(f"  Payload : {len(prompt):,} characters (~{len(prompt)//4:,} tokens)")
    print("  Sending request (timeout=600s)...")

    headers = {
        "Authorization": f"Bearer {ZAI_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": STAGE1_MODELS["glm"],
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "low",
        "temperature": 0.2,
        "max_tokens": 8192,
    }

    start = time.time()
    result: dict[str, Any] = {"model": STAGE1_MODELS["glm"]}
    try:
        r = requests.post(ZAI_ENDPOINT, headers=headers, json=body, timeout=600)
        elapsed = time.time() - start
        result["status_code"] = r.status_code
        result["elapsed_seconds"] = round(elapsed, 2)

        if r.status_code == 200:
            res_json = r.json()
            choice = res_json.get("choices", [{}])[0]
            msg = choice.get("message", {})
            content = msg.get("content", "")
            finish_reason = choice.get("finish_reason", "unknown")
            usage = res_json.get("usage", {})

            result["success"] = True
            result["finish_reason"] = finish_reason
            result["usage"] = usage
            result["char_count"] = len(content)

            print(f"  -> SUCCESS in {elapsed:.1f}s! Finish reason: {finish_reason}")
            print(f"  -> Input tokens : {usage.get('prompt_tokens', 0):,}")
            print(f"  -> Output tokens: {usage.get('completion_tokens', 0):,}")
            print(f"  -> Output length: {len(content):,} characters")

            out_file = OUTPUTS_DIR / TARGET_IE_DATE / "grand_output_glm.md"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(content, encoding="utf-8")
            result["output_file"] = str(out_file)
        else:
            result["success"] = False
            result["error_text"] = r.text[:1500]
            print(f"  -> [FAILED] HTTP {r.status_code} in {elapsed:.1f}s:")
            print(f"     {r.text[:500]}")

    except Exception as e:
        elapsed = time.time() - start
        result["success"] = False
        result["error"] = str(e)
        result["elapsed_seconds"] = round(elapsed, 2)
        print(f"  -> [EXCEPTION] Failed after {elapsed:.1f}s: {e}")

    return result


def main():
    grand_prompt, stats = assemble_grand_prompt()
    print("\n" + "=" * 70)
    print("GRAND PROMPT ASSEMBLED:")
    print(f"  Total characters: {stats['total_chars']:,}")
    print(f"  Estimated tokens: ~{stats['est_tokens']:,}")
    print("=" * 70)

    # 1. Test DeepSeek
    ds_res = test_deepseek_grand(grand_prompt)

    # 2. Test Z.AI GLM
    glm_res = test_glm_grand(grand_prompt)

    # 3. Save Summary Comparison
    out_json = OUTPUTS_DIR / TARGET_IE_DATE / "grand_test_deepseek_glm_comparison.json"
    out_json.write_text(json.dumps({"deepseek": ds_res, "glm": glm_res}, indent=2), encoding="utf-8")
    print(f"\n[SUMMARY] Saved test benchmark comparison to: {out_json}")


if __name__ == "__main__":
    main()
