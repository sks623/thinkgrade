# SwayamPrep GitHub Cloud Migration Checklist

Goal: start the daily run at **07:00 IST**, download the authorized Kolkata Indian Express edition from Gmail, collect exact T-1 PIB and Odisha RSS sources, build the verified digest & MCQ PDFs in GitHub Actions, post the PDF to Telegram, render the 3D MCQ lesson (with the official circular SwayamPrep logo and Kimi K3.1 Pro 16-category template), retain a permanent MP4 in Google Drive, and upload the video privately to YouTube.

## Completed In Repository Code

- [x] Cloud digest workflow scheduled at **07:00 IST** (`30 1 * * *`) with an **11:17 IST** fallback (`47 5 * * *`) in `.github/workflows/cloud_digest.yml`.
- [x] Automatic digest-to-video handoff via `workflow_run` (`SwayamPrep Cloud Digest` → `SwayamPrep Daily YouTube Lesson`) plus `12:17 IST` / `18:17 IST` recovery schedules in `.github/workflows/daily_youtube.yml`.
- [x] Cloud read-only Gmail intake (`src/video_pipeline/gmail_access.py`, `_stage_ie` in `src/video_pipeline/cloud_daily.py`) validating exact date & Kolkata masthead and staging `ie-YYYY-MM-DD.pdf` into Drive `authorized-inputs`.
- [x] Permanent Drive MP4 archiving under `published-videos/YYYY-MM-DD/` (`archive_final_video` in `src/video_pipeline/cloud_daily.py`); 7-day cleanup applies only to temporary `audio-checkpoints`.
- [x] Telegram `sendDocument` publisher with 50 MB size check and Drive `telegram-post.json` idempotency (`src/video_pipeline/telegram.py`).
- [x] Kimi K3.1 Pro Option B 16-category 3D studio template (`swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html`) wired into `kinetic_prism_pilot.py` / `kinetic_prism_daily.py`, with exact 18-to-16 canonical category routing and vendored offline `three-r128.min.js`.
- [x] Official circular SwayamPrep logo (`SwayamPrep_ Journey to Success.png`) embedded in `intro code.html` Beat 5 end lockup and the Kimi 3D MCQ studio template.
- [x] `FILEMAP.md`, `.gitignore`, `.env.example`, and 111 unit/category/adapter tests passing locally.

## Cloud & Account Migration Remaining

### 1. GitHub Repository (`https://github.com/sks623/thinkgrade`)
- [ ] Switch `sks623/thinkgrade` visibility to **Private** before pushing production code or adding secrets.
- [ ] Push the clean secret-free allowlist commit on branch `main`.
- [ ] Set a GitHub Actions spending cap with **Stop usage** enabled before turning on daily schedules.

### 2. Google Cloud OAuth (Non-Expiring Production Grants)
- [ ] Confirm OAuth Consent Screen is set to **In Production** (not Testing, so refresh tokens do not expire after 7 days).
- [ ] Enable **Google Drive API**, **Gmail API**, and **YouTube Data API v3** in Google Cloud Console.
- [ ] Authorize persistent offline **Drive** grant (`drive.file` scope) via `python -m src.video_pipeline.google_oauth_setup --service drive --client-json <desktop-client.json>` → generates `VIDEO_DRIVE_OAUTH_JSON`.
- [ ] Run `python -m src.video_pipeline setup-drive-root` using that Drive grant → capture `VIDEO_DRIVE_FOLDER` folder ID.
- [ ] Authorize persistent offline **YouTube** grant (`youtube.force-ssl` scope) as the channel owner via `python -m src.video_pipeline.google_oauth_setup --service youtube --client-json <desktop-client.json>` → generates `VIDEO_YOUTUBE_OAUTH_JSON`.
- [ ] Confirm `VIDEO_GMAIL_OAUTH_JSON` is exported from the Production read-only Gmail grant (`%LOCALAPPDATA%\SwayamPrep\gmail\token.json`).

### 3. Telegram Bot & Channel
- [ ] Create bot via `@BotFather`, add it as channel admin with post permission, and save `TELEGRAM_BOT_TOKEN` + `VIDEO_TELEGRAM_CHANNEL`.

### 4. GitHub Actions Secrets & Variables
**Secrets**
- [ ] `VIDEO_GEMINI_API_KEY`
- [ ] `VIDEO_DEEPSEEK_API_KEY`
- [ ] `GEMINI_API_KEY`
- [ ] `DEEPSEEK_API_KEY`
- [ ] `OPENROUTER_API_KEY`
- [ ] `VIDEO_DRIVE_OAUTH_JSON`
- [ ] `VIDEO_YOUTUBE_OAUTH_JSON`
- [ ] `VIDEO_GMAIL_OAUTH_JSON`
- [ ] `VIDEO_UPLOAD_STATE_KEY` (generated via `Fernet.generate_key()`)
- [ ] `TELEGRAM_BOT_TOKEN`

**Variables**
- [ ] `VIDEO_DRIVE_FOLDER`
- [ ] `VIDEO_YOUTUBE_CHANNEL`
- [ ] `VIDEO_TELEGRAM_CHANNEL`
- [ ] `VIDEO_TELEGRAM_ENABLED` (`true` after test post passes)
- [ ] `VIDEO_VOICE` (`voice_wnvvhqox5fm1`)
- [ ] `VIDEO_FREE_GEMINI_CONFIRMED` (`true` after quota check)
- [ ] `VIDEO_CLOUD_DIGEST_ENABLED` (`false` during staging → `true` after verification)
- [ ] `VIDEO_AUTOMATION_ENABLED` (`false` during staging → `true` after verification)
- [ ] `VIDEO_PUBLIC_APPROVED` (keep `false` until speech alignment gate is cleared)

### 5. Staged Acceptance Before Enabling 07:00 IST Cron
- [ ] Manually dispatch `SwayamPrep Cloud Digest` on GitHub Actions; verify Gmail Kolkata PDF intake, Drive `finished-digests/YYYY-MM-DD/ready.json`, and Telegram PDF post.
- [ ] Manually dispatch `SwayamPrep Daily YouTube Lesson` (`mode: pilot`, then `mode: private`); verify Drive `published-videos/YYYY-MM-DD/` permanent MP4 and private YouTube upload.
- [ ] Set `VIDEO_CLOUD_DIGEST_ENABLED=true` and `VIDEO_AUTOMATION_ENABLED=true` for automated **07:00 IST → video completion** runs.
