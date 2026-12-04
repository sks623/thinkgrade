# SwayamPrep GitHub Cloud Migration Checklist

Goal: start the daily run at **07:00 IST**, download the authorized Kolkata Indian Express edition from Gmail, collect exact T-1 PIB and Odisha RSS sources, build the verified digest & MCQ PDFs in GitHub Actions, retain a permanent MP4 in Google Drive, and upload the video privately to the **SWAYAMPREP** YouTube channel (with optional Telegram PDF posting when configured).

## Completed In Repository Code & Cloud Setup

### Repository & Workflows (`https://github.com/sks623/thinkgrade`)
- [x] Initialized Git repository on `main` (`https://github.com/sks623/thinkgrade.git`) and pushed the clean, secret-free production allowlist (with `.gitignore` excluding `.env`, `*.xlsx`, `client_secret*.json`, `token.json`, `downloads/`, `outputs/`, and `node_modules/`).
- [x] Kept `sks623/thinkgrade` **Public** for unlimited free GitHub Actions minutes while storing all credentials in encrypted GitHub Actions **Secrets**. *(Note: keep `VIDEO_PUBLIC_APPROVED=false` and avoid printing sensitive details in public logs.)*
- [x] Cloud digest workflow scheduled at **07:00 IST** (`30 1 * * *`) with an **11:17 IST** fallback (`47 5 * * *`) in `.github/workflows/cloud_digest.yml`.
- [x] Automatic digest-to-video handoff via `workflow_run` (`SwayamPrep Cloud Digest` → `SwayamPrep Daily YouTube Lesson`) plus `12:17 IST` / `18:17 IST` recovery schedules in `.github/workflows/daily_youtube.yml`.
- [x] Cloud read-only Gmail intake (`src/video_pipeline/gmail_access.py`, `_stage_ie` in `src/video_pipeline/cloud_daily.py`) validating exact date & Kolkata masthead and staging `ie-YYYY-MM-DD.pdf` into Drive `authorized-inputs`.
- [x] Permanent Drive MP4 archiving under `published-videos/YYYY-MM-DD/` (`archive_final_video` in `src/video_pipeline/cloud_daily.py`); 7-day cleanup applies only to temporary `audio-checkpoints`.
- [x] Telegram `sendDocument` publisher implemented with 50 MB size check and Drive `telegram-post.json` idempotency (`src/video_pipeline/telegram.py`).
- [x] Kimi K3.1 Pro Option B 16-category 3D studio template (`swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html`) wired into `kinetic_prism_pilot.py` / `kinetic_prism_daily.py`, with exact 18-to-16 canonical category routing and vendored offline `three-r128.min.js`.
- [x] Official circular SwayamPrep logo (`SwayamPrep_ Journey to Success.png`) embedded in `intro code.html` Beat 5 end lockup and the Kimi 3D MCQ studio template.
- [x] `FILEMAP.md`, `.gitignore`, `.env.example`, and 111 unit/category/adapter tests verified.

### Google Cloud OAuth (Non-Expiring Grants)
- [x] Project `principal-bird-515707-t3` (`personal-mode-app`, **Personal** mode — tokens do not expire after 7 days): **Gmail API**, **Google Drive API**, and **YouTube Data API v3** enabled.
- [x] Authorized persistent offline **Gmail** grant (`gmail.readonly` for `imsks623@gmail.com`).
- [x] Authorized persistent offline **Drive** grant (`drive.file` for `imsks623@gmail.com`) and created Drive root folder `SwayamPrep Video Automation` (`1_DAzOudEV35fFhDAhWJxC5_TYj174m4q`).
- [x] Project `gmailapi-513304` (`thinkgrade`, **External** + **In production** with Homepage `https://swayamprep.in` and Privacy Policy `https://swayamprep.in/privacy-policy` — tokens do not expire after 7 days): **YouTube Data API v3** enabled.
- [x] Authorized persistent offline **YouTube** grant (`youtube.force-ssl`) for Brand Account channel **SWAYAMPREP** (`UCgivJ_5Z9Z2iSKlizCn0NEQ`).

### GitHub Actions Secrets & Variables Uploaded (`sks623/thinkgrade`)
**Secrets**
- [x] `GEMINI_API_KEY`
- [x] `DEEPSEEK_API_KEY`
- [x] `OPENROUTER_API_KEY`
- [x] `VIDEO_GEMINI_API_KEY`
- [x] `VIDEO_DEEPSEEK_API_KEY`
- [x] `VIDEO_GMAIL_OAUTH_JSON`
- [x] `VIDEO_DRIVE_OAUTH_JSON`
- [x] `VIDEO_YOUTUBE_OAUTH_JSON`
- [x] `VIDEO_UPLOAD_STATE_KEY` (Fernet key)
- [ ] `TELEGRAM_BOT_TOKEN` *(optional — skipped for now; add when ready to enable Telegram PDF posting)*

**Variables**
- [x] `VIDEO_DRIVE_FOLDER` = `1_DAzOudEV35fFhDAhWJxC5_TYj174m4q`
- [x] `VIDEO_YOUTUBE_CHANNEL` = `UCgivJ_5Z9Z2iSKlizCn0NEQ`
- [x] `VIDEO_VOICE` = `voice_wnvvhqox5fm1`
- [x] `VIDEO_FREE_GEMINI_CONFIRMED` = `true`
- [x] `VIDEO_CLOUD_DIGEST_ENABLED` = `true`
- [x] `VIDEO_AUTOMATION_ENABLED` = `true`
- [x] `VIDEO_TELEGRAM_ENABLED` = `false`
- [x] `VIDEO_PUBLIC_APPROVED` = `false` *(keep `false` so YouTube uploads stay private for review)*
- [ ] `VIDEO_TELEGRAM_CHANNEL` *(optional — add with `TELEGRAM_BOT_TOKEN` and set `VIDEO_TELEGRAM_ENABLED=true` when ready)*

## Recommended First Cloud Verification Run

- [ ] Trigger **Actions → SwayamPrep Cloud Digest → Run workflow** once manually (or wait for the next **07:00 IST** scheduled run) and confirm `ie-YYYY-MM-DD.pdf` is fetched from Gmail, `finished-digests/YYYY-MM-DD/ready.json` is written in Drive, and **SwayamPrep Daily YouTube Lesson** renders the MP4 to `published-videos/YYYY-MM-DD/` and uploads privately to **SWAYAMPREP** (`UCgivJ_5Z9Z2iSKlizCn0NEQ`).
- [ ] *(Optional)* Create a Telegram bot via `@BotFather`, add it as channel admin, add `TELEGRAM_BOT_TOKEN` secret + `VIDEO_TELEGRAM_CHANNEL` variable, and set `VIDEO_TELEGRAM_ENABLED=true`.
- [ ] *(Security hygiene)* Keep YouTube uploads private (`VIDEO_PUBLIC_APPROVED=false`) until speech alignment and video QA pass.
