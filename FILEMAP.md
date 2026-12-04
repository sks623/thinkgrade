# SwayamPrep Core Workflow File Map

Scope: files required for the finished digest-to-private-video workflow only.
Generated issues, PDFs, media, credentials, caches, and experiments are not
listed and must not enter Git history.

## Source Intake And Digest

- `src/video_pipeline/cloud_daily.py` - scheduled cloud entry point; stages
  exact-date Gmail issue in Drive, runs the current preparation, verifies and
  saves the digest bundle, then runs private video processing.
- `src/video_pipeline/gmail_access.py` - read-only Gmail search, official
  publisher download route, date/masthead validation, local token refresh.
- `src/video_pipeline/preparation.py` - T-1 source filtering, category-first
  article workflow, fact checks, digest Markdown, designed digest/MCQ PDFs,
  final MCQ, Odia script, and teaching bullets.
- `src/video_pipeline/categories.py` - canonical 18 categories, legacy alias
  mapping, prompt-section validation, PDF tags, and category visual themes.
- `src/video_pipeline/prompts.py` - quiz, QA, and Odia-script prompts; it does
  not replace the strict article prompts.
- `strict prompt rules .md` - authoritative Universal + Source + Category
  article prompts; unchanged by video/cloud work.
- `new filtering.md` - source filtering rubric consumed by preparation.

## Video And Delivery

- `src/video_pipeline/corridor_pilot.py` - resumable script/TTS/alignment
  preparation and video timeline generation.
- `src/video_pipeline/kinetic_prism_daily.py` - full-edition Kinetic Prism
  rendering, synced music, thumbnail, captions, and QA metadata.
- `src/video_pipeline/kinetic_prism_pilot.py` - trusted full-screen renderer
  adapter; model-authored JavaScript is not executed.
- `src/video_pipeline/renderer/kinetic_prism_bridge.js` - maps saved question,
  answer, and explanation beats into the visual template.
- `src/video_pipeline/providers.py` - Gemini, DeepSeek, Google Drive clients,
  retry behavior, and API usage logging.
- `src/video_pipeline/telegram.py` - verified digest-PDF post with retry and
  duplicate protection.
- `src/video_pipeline/youtube.py` - intended-channel validation, resumable
  private upload, captions/thumbnail, and encrypted upload state.
- `src/video_pipeline/music.py` - creates the approved instrumental bed when a
  new music asset is required.
- `swayamprep_kimi_k3_1_pro_16cat_3d_mcq_studio.html` -
  approved Kimi K3.1 Pro Option B 16-category 3D quiz presentation source.
- `intro code.html` - approved video intro source (with official circular SwayamPrep end-card logo).

## Cloud Workflows And Operations

- `.github/workflows/cloud_digest.yml` - 07:00 IST digest, 11:17 retry,
  conditional on `VIDEO_CLOUD_DIGEST_ENABLED`.
- `.github/workflows/daily_youtube.yml` - follows a successful scheduled
  digest, includes recovery checks, and uploads private only.
- `.github/workflows/daily_pipeline.yml` - retained for manual legacy use;
  no automatic schedule.
- `src/video_pipeline/requirements-cloud-digest.txt` - small digest/Gmail/Drive
  runtime dependency set.
- `src/video_pipeline/requirements-corridor.txt` - TTS/alignment/render
  dependencies for the video job.
- `notes/video_pipeline/README.md` - operator runbook and OAuth/API setup.
- `notes/video_pipeline/GITHUB_CLOUD_MIGRATION_CHECKLIST.md` - deployment
  gates, required secrets/variables, acceptance tests, and remaining actions.
- `ARCHITECTURE.md` - data flow, trust boundaries, schedule, and release gates.
- `CHANGELOG.md` - notable workflow changes.
- `.gitignore` - excludes credentials, source PDFs, output media, and runtime
  artifacts.
- `.env.example` - names of local settings only; contains no values.

## Core Verification

- `tests/test_categories.py` - category vocabulary, prompt coverage, batching,
  and video-theme mapping.
- `tests/test_editorial_preparation.py` - exact-date filtering and verified
  digest assembly.
- `tests/test_pdf_design.py` - font, category, layout, and pagination rules.
- `tests/test_kinetic_prism_daily.py` - daily render staging, category motion,
  audio mix, and output validation.
- `tests/test_video_v3.py` - speech/timeline construction and validation.
- `tests/test_video_gmail_access.py` - read-only grant and issue-date intake.
- `tests/test_video_telegram.py` - Telegram delivery idempotency.
- `tests/test_video_pipeline.py` - Drive handoff, video archive, and YouTube
  upload state.
