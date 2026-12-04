import subprocess
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

MINERU_EXE = ROOT_DIR / ".venv_mineru" / "Scripts" / "mineru-kit.exe"
if not MINERU_EXE.exists():
    print(f"Error: {MINERU_EXE} does not exist!")
    sys.exit(1)

OUTPUT_BASE = ROOT_DIR / "outputs" / "mineru"
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

DATES = ["2026-10-30", "2026-10-31"]

for date_str in DATES:
    pdf_path = ROOT_DIR / "downloads" / date_str / "indian_express" / f"indian_express_{date_str}.pdf"
    if not pdf_path.exists():
        print(f"[WARN] PDF not found for {date_str}: {pdf_path}")
        continue

    out_dir = OUTPUT_BASE / date_str
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n==========================================")
    print(f"RUNNING MINERU ON INDIAN EXPRESS: {date_str}")
    print(f"Input: {pdf_path} ({pdf_path.stat().st_size / 1024 / 1024:.1f} MB)")
    print(f"Output Directory: {out_dir}")
    print(f"==========================================")

    cmd = [
        str(MINERU_EXE),
        "parse",
        str(pdf_path),
        "-o",
        str(out_dir),
        "--tier",
        "flash",
        "--ocr-mode",
        "txt",
    ]

    t0 = time.time()
    res = subprocess.run(cmd, capture_output=True, text=True)
    dt = round(time.time() - t0, 1)

    print(f"Return code: {res.returncode} in {dt}s")
    if res.stdout:
        print("STDOUT snippet:", res.stdout[-300:])
    if res.stderr:
        print("STDERR snippet:", res.stderr[-300:])

    # Check generated files
    md_files = list(out_dir.glob("*.md"))
    print(f"Generated Markdown files: {[f.name for f in md_files]}")
    for mf in md_files:
        print(f"  {mf.name}: {mf.stat().st_size / 1024:.1f} KB, lines: {len(mf.read_text(encoding='utf-8', errors='ignore').splitlines())}")

print("\nMinerU batch processing complete!")
