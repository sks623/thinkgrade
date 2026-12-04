import json
from pathlib import Path

TARGET_IE_DATE = "2026-11-01"
json_path = Path("data/extracted_articles") / TARGET_IE_DATE / "extracted_articles_glm.json"
with open(json_path, encoding="utf-8") as f:
    articles = json.load(f)

md_lines = [
    f"# UPSC Verbatim Extracted Corpus - {TARGET_IE_DATE}",
    "",
    "> **Extraction Engine**: Z.AI GLM-5.3-Flash (`reasoning_effort: high`)",
    f"> **Total Articles**: {len(articles)} (29 Indian Express + 14 National PIB)",
    f"> **Date**: {TARGET_IE_DATE}",
    "",
    "---",
    "",
]

for idx, a in enumerate(articles, 1):
    src = a.get("source", "Indian Express")
    p = a.get("printed_page", "")
    hl = a.get("headline", "Untitled")
    sub = a.get("subheadline", "")
    byline = a.get("byline", "")
    dt = a.get("dateline", "")
    cat = a.get("category", "UPSC General")
    body = a.get("body") or a.get("full_text", "")
    art_id = a.get("article_id", "")

    md_lines.append(f"## {idx}. [{src} | P.{p}] {hl}")
    md_lines.append(f"- **Article ID**: `{art_id}`")
    md_lines.append(f"- **Category**: `{cat}`")
    if byline:
        md_lines.append(f"- **Byline**: {byline}")
    if dt:
        md_lines.append(f"- **Dateline**: {dt}")
    if sub:
        md_lines.append(f"- **Subheadline**: *{sub}*")
    md_lines.append("")
    md_lines.append("### Body Text")
    md_lines.append("")
    md_lines.append(body.strip())
    md_lines.append("")
    md_lines.append("---")
    md_lines.append("")

out_md = Path("outputs") / TARGET_IE_DATE / "extracted_articles_glm.md"
out_md.write_text("\n".join(md_lines), encoding="utf-8")
print(f"Successfully wrote Markdown: {out_md} ({out_md.stat().st_size / 1024:.1f} KB)")
