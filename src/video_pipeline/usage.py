from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from .content import dump, load

D = Decimal
MILLION = D(1000000)


def estimate_usd(stage, inp, out, thoughts, pages, raw):
    if stage == "pdf_parse":
        return D(pages) * D("0.000225")
    if stage == "lyria_music":
        return D(raw.get("songs", 1)) * D("0.04")
    if inp is None or out is None:
        return None
    if (stage in ("mcq", "mcq_qa", "scene_deepseek", "shared_digest", "shared_ie_supplement",
                  "prepare_pib_filter", "prepare_odisha_filter") or stage.startswith("prepare_digest_")):
        hits = raw.get("prompt_cache_hit_tokens", 0)
        return (D(max(0, inp - hits)) * D(".30") + D(hits) * D(".006") + D(out) * D("1.20")) / MILLION
    if stage in ("hydrogen", "teaching_bullets", "scene_hydrogen", "prepare_ie_filter", "prepare_factcheck",
                 "prepare_mcq", "prepare_mcq_qa", "prepare_odia_script", "prepare_teaching_bullets"):
        hits = min(inp, max(0, raw.get("cachedContentTokenCount") or 0))
        return (D(inp - hits) * D("1.50") + D(hits) * D(".075")
                + D(out + thoughts) * D("7.50")) / MILLION + D(raw.get("grounding_queries", 0)) * D(".014")
    if stage == "scene_neon":
        return (D(inp) * D("3.00") + D(out + thoughts) * D("15.00")) / MILLION
    if stage == "scene_glm":
        hits = (raw.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        hits = min(inp, max(0, hits))
        return (D(inp - hits) * D("1.40") + D(hits) * D(".26") + D(out) * D("4.40")) / MILLION
    if stage == "tts":
        old = date.today() < date(2027, 1, 1)
        return (D(inp) * D(".50" if old else "1.00") + D(out) * D("9.00" if old else "18.00")) / MILLION
    return None


class Usage:
    def __init__(self, directory: Path, save=lambda _: None):
        self.path = directory / "api_usage.json"
        self.rows = load(self.path)["calls"] if self.path.exists() else []
        self.save = save

    def record(self, stage, usage=None, *, pages=0):
        from .providers import log

        usage = usage or {}
        def token(*keys):
            return next((usage[key] for key in keys if isinstance(usage.get(key), int)), None)

        inp = token("prompt_tokens", "promptTokenCount", "total_input_tokens", "totalInputTokens")
        out = token("completion_tokens", "candidatesTokenCount", "total_output_tokens", "totalOutputTokens")
        thoughts = token("thoughtsTokenCount", "total_thought_tokens", "totalThoughtTokens") or 0
        cached = token("prompt_cache_hit_tokens", "cachedContentTokenCount") or 0
        estimate = estimate_usd(stage, inp, out, thoughts, pages, usage)
        row = {"stage": stage, "at": datetime.now(timezone.utc).isoformat(), "input_tokens": inp,
               "output_tokens": out, "thinking_tokens": thoughts, "cached_input_tokens": cached, "pages": pages,
               "standard_price_estimate_usd": f"{estimate:.8f}" if estimate is not None else None,
               "provider_usage": usage}
        self.rows.append(row)
        total = self.write_summary()
        log("usage", stage=stage, input_tokens=inp, output_tokens=out, thinking_tokens=thoughts, pages=pages,
            estimate_usd=row["standard_price_estimate_usd"], episode_known_estimate_usd=str(total))

    def write_summary(self):
        totals = {}
        for call in self.rows:
            if call["stage"] == "teaching_bullets" and call["standard_price_estimate_usd"] is None:
                estimated = estimate_usd(call["stage"], call["input_tokens"], call["output_tokens"],
                                         call["thinking_tokens"], call["pages"], call["provider_usage"])
                if estimated is not None:
                    call["standard_price_estimate_usd"] = f"{estimated:.8f}"
            total = totals.setdefault(call["stage"], {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                      "thinking_tokens": 0, "cached_input_tokens": 0,
                                      "missing_usage": 0, "known_estimate_usd": D(0)})
            total["calls"] += 1
            total["input_tokens"] += call["input_tokens"] or 0
            total["output_tokens"] += call["output_tokens"] or 0
            total["thinking_tokens"] += call["thinking_tokens"]
            raw = call.get("provider_usage", {})
            total["cached_input_tokens"] += call.get("cached_input_tokens",
                raw.get("prompt_cache_hit_tokens") or raw.get("cachedContentTokenCount") or 0)
            if call["standard_price_estimate_usd"] is None:
                total["missing_usage"] += 1
            else:
                total["known_estimate_usd"] += D(call["standard_price_estimate_usd"])
        overall = sum((v["known_estimate_usd"] for v in totals.values()), D(0))
        summary = {"calls": self.rows, "by_stage": {k: v | {"known_estimate_usd": str(v["known_estimate_usd"])}
                   for k, v in totals.items()}, "known_estimate_usd": str(overall),
                   "actual_charge": "Not available from generation responses"}
        dump(self.path, summary)
        self.save(self.path)
        report = self.path.with_suffix(".md")
        lines = ["# API usage", "",
                 "These are standard-rate estimates, not confirmed charges.", "",
                 "| Stage | Calls | Input tokens | Cached input subset | Output tokens | Thinking tokens | Known estimate (USD) |",
                 "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for name, v in totals.items():
            lines.append(f"| {name} | {v['calls']} | {v['input_tokens']:,} | {v['cached_input_tokens']:,} | {v['output_tokens']:,} | "
                         f"{v['thinking_tokens']:,} | ${v['known_estimate_usd']:.6f} |")
        lines.extend(["", f"**Total known estimate: ${overall:.6f}**", "",
                      "PDF parsing is reported per page, not per token. "
                      "The JSON includes the individual calls and flags missing provider usage."])
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.save(report)
        return overall
