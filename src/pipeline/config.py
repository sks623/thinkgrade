from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
OUTPUTS_DIR = ROOT_DIR / "outputs"
PROMPT_RULES_FILE = ROOT_DIR / "strict prompt rules .md"
AUTOMATION_SPEC_FILE = ROOT_DIR / "complete automation.md"
API_KEYS_XLSX = ROOT_DIR / "api keys.xlsx"
TOKEN_FILE = ROOT_DIR / "token.json"

IST = timezone(timedelta(hours=5, minutes=30))


def get_target_date(custom_date: str | None = None) -> str:
    """Return T-1 IST date by default, or validated custom_date (YYYY-MM-DD)."""
    if custom_date:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
            try:
                return datetime.strptime(custom_date, fmt).date().isoformat()
            except ValueError:
                continue
        raise ValueError(f"Invalid date format: {custom_date}. Expected YYYY-MM-DD.")
    now_ist = datetime.now(IST)
    return (now_ist - timedelta(days=1)).date().isoformat()


def load_api_keys_from_excel(xlsx_path: Path = API_KEYS_XLSX) -> dict[str, str]:
    """Fallback reader to load API keys from Excel if env vars are missing."""
    keys: dict[str, str] = {}
    if not xlsx_path.exists():
        return keys
    try:
        import openpyxl

        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        sheet = wb.active
        for row in sheet.iter_rows(values_only=True):
            if not row or len(row) < 2:
                continue
            name = str(row[0]).strip().lower() if row[0] else ""
            key = str(row[1]).strip() if row[1] else ""
            if not name or not key or name in ("ai", "service"):
                continue
            if "gemini" in name:
                keys["GEMINI_API_KEY"] = key
            elif "deepseek" in name:
                keys["DEEPSEEK_API_KEY"] = key
            elif "z.ai" in name or "glm" in name:
                keys["ZAI_API_KEY"] = key
            elif "grok" in name:
                keys["GROK_API_KEY"] = key
            elif "sarvam" in name:
                keys["SARVAM_API_KEY"] = key
    except Exception as exc:
        print(f"[WARN] Failed to load keys from excel: {exc}")
    return keys


_EXCEL_KEYS = load_api_keys_from_excel()


def get_api_key(name: str) -> str:
    """Return API key from environment, with fallback to Excel keys."""
    val = (os.getenv(name) or "").strip()
    if val:
        return val
    # Alternate naming
    alt_names = {
        "GEMINI_API_KEY": ["GOOGLE_API_KEY", "AI_API_KEY"],
        "DEEPSEEK_API_KEY": ["DEEPSEEK_KEY"],
        "ZAI_API_KEY": ["ZHIPU_API_KEY", "GLM_API_KEY", "Z_AI_API_KEY"],
    }.get(name, [])
    for alt in alt_names:
        val = (os.getenv(alt) or "").strip()
        if val:
            return val
    return _EXCEL_KEYS.get(name, "")


# Key endpoints and default models
GEMINI_API_KEY = get_api_key("GEMINI_API_KEY")
DEEPSEEK_API_KEY = get_api_key("DEEPSEEK_API_KEY")
ZAI_API_KEY = get_api_key("ZAI_API_KEY")

STAGE1_MODELS = {
    "deepseek": "deepseek-flash",
    "glm": "glm-5.3-flash",
}

STAGE2_MODELS = {
    "gemini": "gemini-3.8-flash",
    "deepseek": "deepseek-flash",
    "glm": "glm-5.3-flash",
}

# API Endpoints
DEEPSEEK_ENDPOINT = "https://api.deepseek.com/chat/completions"
ZAI_ENDPOINT = "https://api.z.ai/api/paas/v4/chat/completions"
GEMINI_ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
