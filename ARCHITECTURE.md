# SwayamPrep Cloud Production Architecture

The cloud pipeline turns a date-specific Indian Express edition and exact
day-minus-one public sources into a verified daily digest, then creates a
private-review MCQ video. GitHub Actions coordinates work; private Google
Drive holds source handoffs, checkpoints, finished PDFs, and permanent videos.
The existing article prompts and editorial rules remain unchanged.

```text
07:00 IST scheduled digest workflow
    -> exact Kolkata Indian Express issue from read-only Gmail
    -> validate issue date and masthead; stage source PDF in private Drive
    -> fetch exact T-1 PIB and Odisha inputs
    -> filter, classify, write, fact-check, and render digest/MCQ PDFs
    -> save verified Markdown, quiz, scripts, bullets, PDFs and manifest to Drive
    -> optional idempotent Telegram PDF post
    -> on successful scheduled digest, start video workflow
    -> Hydrogen Odia teaching + Gemini TTS + alignment + Kinetic Prism render
    -> archive MP4/checkpoints in Drive; resumable private YouTube upload
    -> operator reviews video; no automatic public release
```

## Data And Release Boundaries

- The Gmail reader requests only `gmail.readonly` and selects the issue for the
  requested edition date. It does not use Gmail IMAP passwords or a signed-in
  Chrome profile. The PDF is validated and kept in Drive, not Git history.
- Source-date inputs are strictly the report date minus one day. The verified
  digest manifest stores edition/covered dates and SHA-256 checksums.
- The strict local article prompt file is authoritative and unchanged. The
  category resolver limits output to the canonical 18 labels. Article calls
  use the universal prompt, matching source rules, and matching category
  prompt, with one category and at most five stories per call.
- The digest, PDF tags, MCQ records, answer key, and video reuse the same
  canonical category. MCQs test current-news facts; background/static facts
  may appear only in a clearly separated, source-backed explanation.
- The video job restores only a verified Drive bundle. Voice, timeline, music,
  captions, and renderer diagnostics are checkpointed. The final MP4 is stored
  separately from seven-day temporary audio checkpoints.
- YouTube authorization must match the configured channel. Upload state is
  encrypted in Drive and the API upload is private. Public release remains
  disabled until speech alignment and human review pass.
- Telegram delivery is optional and must be enabled only after a test channel
  post. The publisher saves message ID/checksum state to prevent duplicates.

## Cloud Scheduling

- `cloud_digest.yml` starts at 07:00 IST and has an 11:17 IST source-delay
  retry. Both schedules are gated by `VIDEO_CLOUD_DIGEST_ENABLED`.
- `daily_youtube.yml` starts after a successful scheduled digest and checks
  again at 12:17 and 18:17 IST. Scheduled video work is gated by
  `VIDEO_AUTOMATION_ENABLED`; workflow dispatch supports private pilot/full
  review only.
- GitHub schedule events can be delayed, and the full video job can run up to
  six hours. Measure actual runner minutes before enabling a daily private
  repository schedule. No public upload mode is provided.
- The legacy `daily_pipeline.yml` is manual-only to avoid a second scheduled
  digest implementation.

## Core Modules

- `src/video_pipeline/cloud_daily.py` - Gmail/Drive intake, preparation
  checkpoint handoff, private video rendering, Drive archive, YouTube upload.
- `src/video_pipeline/preparation.py` - source filtering, strict prompt
  assembly, verified digest, PDFs, MCQ, Odia script, and teaching bullets.
- `src/video_pipeline/gmail_access.py` - exact-date, read-only Gmail download
  and publisher-link validation.
- `src/video_pipeline/categories.py` - canonical category list and prompt map.
- `src/video_pipeline/corridor_pilot.py` - resumable narration/TTS/timeline
  preparation for the current visual renderer.
- `src/video_pipeline/kinetic_prism_daily.py` - full-screen daily video build,
  music mix, thumbnail, captions, and render diagnostics.
- `src/video_pipeline/providers.py` - Gemini/DeepSeek/Drive clients and usage
  records; no secrets are logged.
- `src/video_pipeline/telegram.py` - idempotent PDF channel posting.
- `src/video_pipeline/youtube.py` - channel validation, resumable private
  upload, caption/thumbnail finalization, and encrypted upload-state storage.

## Deployment State

The two cloud workflows are prepared in the local workspace but are not yet on
the GitHub default branch. Their required variables default to disabled. Do not
enable schedules before the private repository, OAuth grants, secrets, Drive
space, Telegram test (if used), and a private YouTube acceptance run are
verified. See the migration checklist for owner actions and blockers.
