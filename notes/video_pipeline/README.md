# SwayamPrep Cloud Digest and YouTube

## What runs where

The existing production runner retains its article, fact-check and PDF rules.
It now accepts an edition date and Chrome executable from the environment.
The addition is independent of the operator dashboard and Cloudflare deploy:

1. At 07:00 IST, the cloud job looks for `ie-YYYY-MM-DD.pdf` in the app-owned
   Drive `authorized-inputs` folder. If absent, it uses the read-only Gmail
   grant to fetch the exact Kolkata issue from the email's official download
   link, verifies the issue date and masthead, then stages it in Drive.
2. **SwayamPrep Cloud Digest** runs the existing production Python code and
   headless Chrome on Linux, producing the verified daily Markdown and final
   publication PDF on the runner. It writes the Drive manifest last.
3. Once the verified PDF and Markdown are ready in Drive, the job can post the
   PDF to the configured Telegram channel and records the message ID/checksum.
4. **SwayamPrep Daily YouTube Lesson** starts after a successful digest run,
   reads the exact ready edition, checkpoints work in Drive, and uploads the
   validated MP4 privately to YouTube. A permanent copy is stored under
   `published-videos/YYYY-MM-DD`; temporary media checkpoints expire after
   seven days. Later scheduled checks remain as recovery fallbacks. The website's existing
   publication can call `handoff --url <published-url>` after deployment to
   record its URL. Neither cloud workflow deploys or changes the website.

The cloud digest job does not automate access to a paywall, use a PC browser
session, or source an e-paper from a different day. The Gmail path uses the
existing read-only grant and validates the Kolkata issue date before processing.
The raw newspaper PDF and finished media belong in Drive, not Git history.

For local delivery with the existing read-only Gmail grant, run
`python -m src.video_pipeline.gmail_access fetch --date YYYY-MM-DD`. It can
validate an attachment or follow the exact Kolkata issue's mail link through
the publisher's official Download PDF route. It does not overwrite an existing
comparison input. Add `--output-dir` with a separate directory to test a fresh
download while another job reads the main input.

### Digest, printable quiz and scripts only

Run `py -3.12 -m src.video_pipeline.preparation --date YYYY-MM-DD`.
Install `src/video_pipeline/requirements-preparation.txt` before running it.
Add `--dry-run` to inspect the already collected inputs without model calls. The
runner uses the authorized Kolkata PDF and exact previous-day PIB and Odisha
source files. If the PDF is missing, it uses Gmail and verifies the masthead
through Hydrogen's PDF filter, not local text extraction. DeepSeek receives the
same original PDF and approved articles. Output and stage checkpoints are in
`outputs/<date>/editorial-preparation`. The run stops after two PDFs, the quiz
and fact index, and the Odia script/storyboard; it makes no TTS or upload calls.
Usage is reported without a spend guard unless `--max-estimated-usd` is set.
Hydrogen text calls request the full synchronous output allowance and non-
grounded calls stream. Long DeepSeek drafts stream with Flash's maximum output
allowance. Both providers can reuse matching prompt prefixes; local response
checkpoints skip a request entirely. A verified Important Days entry reserves
at least one MCQ; dated source notes belong in `observance_editions.json`.

### Local 20-Question Kinetic Prism Review

The Dec 1 edition's saved digest, quiz, narration timeline, voice, and Lyria
music are under `outputs/2026-12-01/`. The active render-only command is:

```powershell
python -m src.video_pipeline.kinetic_prism_daily --date 2026-12-01
```

It reads the saved timeline/audio from `outputs/2026-12-01/corridor-pilot/` and
the approved quiz/bullets from `outputs/2026-12-01/editorial-preparation/`.
The full-screen Kinetic Prism video and diagnostics are written to
`outputs/2026-12-01/kinetic-prism-review/`. It makes no model, TTS, or music
calls, and it does not publish to YouTube or the website.

The completed review is H.264, 1920x1080, 30 fps, 32:41, with AAC 48 kHz
stereo. New renders use the canonical category stored in each saved quiz
record. Each category maps to its own visual theme, accent, and deterministic
background motion profile; later rendering does not recategorize headlines.
The saved music bed is reused with 0.48 intro gain, a 0.68 logo crescendo, a
0.40 quiz background, transition pulses, voice ducking, and a -0.94 limiter
ceiling.

To repair/mix the audio track of an existing render without recapturing visual
frames, use:

```powershell
python -m src.video_pipeline.kinetic_prism_daily --date 2026-12-01 --remix-audio
```

The renderer preserves the 48 kHz stereo music bed by resampling/upmixing the
saved mono voice to stereo before side-chain mixing. `music_mix.json` records
the gains and event frames; `api_usage.json` records zero calls for a
render-only run.

**Release blocker:** only 31/214 speech beats passed alignment; 0/20 English
question stems and 4/20 answer reveals passed. Sixteen reveal anchors remain
unverified. `render_status.json` keeps `public_release_approved=false`. Human
audio review and verified question/reveal anchors are required before release.

### Printable PDF Design

`preparation.py` embeds licensed Plus Jakarta Sans and Noto Sans fonts from
`src/video_pipeline/assets/fonts/`, validates the native rupee glyph, cleans
LaTeX-like math delimiters, and renders A4 pages with 18 mm top/bottom and
16 mm side margins. It creates linked contents, running header/footer,
national and Odisha color systems, page-safe article leads, KPI strips, and an
Odisha page break. The final Dec 1 digest PDF has 31 pages; the Odisha section
starts on page 25; the MCQ PDF has 7 pages. Layout-only regeneration from the
saved verified Markdown and `quiz.json` does not call any model. Category tags
come from the canonical digest category, not headline keyword guesses.

The canonical categories are defined in `src/video_pipeline/categories.py`.
Article generation composes the exact local rules as Universal System
Preamble + matching Source Rules + matching Category Prompt. Economy and
Banking and Finance share Section 2; Government Schemes and Apps and Portals
share Section 13. Each API call contains a single resolved category and no
more than five news items. Generated articles inherit the category from their
approved input record rather than accepting a model-generated label.

The earlier five-question Kinetic Prism pilot remains in
`outputs/2026-11-25/kinetic-prism-pilot/` as a separate reference run.

## One-time cloud setup

- Put the new workflows on the default branch of the **private production
  repository**. In this checkout they belong at the outer workspace root,
  next to `run_production_pipeline_v2.py`, not inside `thinkgrade-pipeline`.
  The local outer workspace has no Git repository configured. Do not bulk-add
  the workspace: it includes keys and private materials. Use an explicit
  allowlist: the two new workflows, `src/video_pipeline` (excluding local
  dependencies and cache), this runbook, tests, the existing production entry
  point, `new filtering.md`, `strict prompt rules .md`, and its trusted
  `src/pipeline/config.py`, PIB adapter and nested `thinkgrade` dependencies.
  Review that allowlist for secrets before committing. Do not upload the
  spreadsheet of keys, OAuth JSON, newspaper PDFs, scratch outputs, or
  legacy download scripts. Revoke and rotate any previously exposed Gmail
  app password; the new code does not use that password.
- Make a dedicated private Drive root with the same OAuth app that will use
  it (`python -m src.video_pipeline setup-drive-root`, or select it through
  that app with Drive Picker). The credential uses
  `drive.file`, so manually created files may not be visible until granted to
  the app. Use the same app credential for `stage-source`, handoff and video.
- Authorize a **separate** YouTube desktop OAuth client as the intended channel
  owner. Use `youtube.force-ssl` for channel checks, videos, thumbnails and
  captions. Prepare authorized-user JSON containing `client_id`,
  `client_secret` and `refresh_token` for each app. Check OAuth production
  consent requirements, longer-video eligibility and public scheduling.
- Authorize the Gmail app with exactly `gmail.readonly`, then put its
  authorized-user JSON in `VIDEO_GMAIL_OAUTH_JSON`. For unattended access,
  set the external OAuth app to Production and issue a fresh grant; Google
  refresh tokens for external apps left in Testing generally expire after
  seven days. Keep the Gmail token separate from the Drive and YouTube grants.
- Create a Telegram bot, add it to the destination channel with posting rights,
  and store its token in `TELEGRAM_BOT_TOKEN`. Set `VIDEO_TELEGRAM_CHANNEL`
  and enable `VIDEO_TELEGRAM_ENABLED` only after a private test post succeeds.
- Set a hard GitHub Actions spending cap with **Stop usage** enabled for
  included usage. The workflow timeouts cap individual runs, not monthly
  account usage. Check the two workflows together with existing usage before
  activating their schedules. Do not enable billed Gemini fallback. Cloud
  **digest** generation still uses the existing production providers and their
  existing charges; the **new video** model calls use existing DeepSeek credits
  and the approved free-tier Gemini project only.

| GitHub repository secrets | Purpose |
| --- | --- |
| `VIDEO_DRIVE_OAUTH_JSON` | Dedicated private Drive authorized-user JSON |
| `VIDEO_YOUTUBE_OAUTH_JSON` | Channel owner's authorized-user JSON |
| `VIDEO_GMAIL_OAUTH_JSON` | Read-only Gmail authorized-user JSON for exact-edition e-paper intake |
| `VIDEO_UPLOAD_STATE_KEY` | Fernet key to encrypt resumable upload sessions |
| `VIDEO_DEEPSEEK_API_KEY` | Video API key with existing prepaid or granted USD credits |
| `VIDEO_GEMINI_API_KEY` | Free-tier Hydrogen and 3.8 Flash TTS project |
| `TELEGRAM_BOT_TOKEN` | Telegram channel posting bot token |
| `GEMINI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY` | Existing digest production credentials, not video credentials |

Repository variables: `VIDEO_DRIVE_FOLDER` (folder ID), `VIDEO_YOUTUBE_CHANNEL`
(channel ID, not handle), `VIDEO_TELEGRAM_CHANNEL`, `VIDEO_TELEGRAM_ENABLED`,
`VIDEO_VOICE` (defaults to `voice_wnvvhqox5fm1`),
`VIDEO_FREE_GEMINI_CONFIRMED=true` after verifying free access, and
`VIDEO_CLOUD_DIGEST_ENABLED`, `VIDEO_AUTOMATION_ENABLED`,
`VIDEO_PUBLIC_APPROVED` (all off by default). Generate a Fernet key using
`cryptography.fernet.Fernet.generate_key()` and store it directly as a secret.
Do not paste tokens into issues or logs. A resumable session is encrypted
before any chunks are sent; after a failed run, keep the same key to resume.

## First run and review

Run from the outer project root. The first command makes **no external calls**:

```powershell
python -m src.video_pipeline inspect --date 2026-11-19
python -m src.video_pipeline handoff --date 2026-11-19
```

The second command requires Drive credentials and sends only the already
finished November 19 pair. In Actions dispatch **SwayamPrep Daily YouTube
Lesson**, edition `2026-11-19`, mode `pilot`. It renders five questions, or
fewer if evidence is insufficient, to private Drive without uploading to
YouTube. Review the English questions, Odia voice, completeness and word
timings. Then run `private` at the full cap. There is no forced 20 when the
digest supports fewer. A full-mode episode is distinct from a five-item pilot.
Mark a reviewed full private upload with Actions mode `approve`. Public mode
requires three distinct approved full editions and `VIDEO_PUBLIC_APPROVED=true`.
It does not retroactively publish the three reviewed private videos.

To review a local render without Drive or YouTube:

```powershell
py -3.12 -m venv "$env:LOCALAPPDATA\SwayamPrepVideoEnv"
$python = "$env:LOCALAPPDATA\SwayamPrepVideoEnv\Scripts\python.exe"
& $python -m pip install -r src/video_pipeline/requirements.txt -r src/video_pipeline/requirements-media.txt openpyxl
npm ci --prefix src/video_pipeline/renderer
& $python -m src.video_pipeline local-lesson --date 2026-11-19 --limit 5 --keys-xlsx "D:\think grade\api keys.xlsx"
```

The workbook is read locally. The regular lesson uses the Gemini and DeepSeek
keys; a GLM background comparison also uses its Z.ai key. Credentials are not
written to the outputs. The custom voice must belong to the
Gemini key's project. The `api_usage.json` file records per-call tokens,
running totals, and standard-price estimates; it is not an invoice.
The regular run requires word alignment. The local-only
`--allow-unaligned-preview` flag may omit captions for unreliable clips
while preserving the real voiceover; check `alignment_status.json`.

To run a new date using only cloud generation after staging the source:

```powershell
python -m src.video_pipeline stage-source --date YYYY-MM-DD --pdf PATH-TO-AUTHORIZED-PDF
```

Dispatch **SwayamPrep Cloud Digest**, then **SwayamPrep Daily YouTube Lesson**.
Enable scheduled runs only after both complete successfully. The schedules
are in IST. A pending or missing source is not processed; later scheduled
checks or a manual dispatch can resume it.

## Prompts, state and diagnostics

### Private Gemini / GPT-6.2 Sol comparison

Run `python -m src.video_pipeline.model_comparison --date YYYY-MM-DD --limit 20 --gemini-direct`
after saving the authorized issue at the usual Indian Express download path
and collecting exact-day public inputs. Use `--filter-only` to compare IE
without downstream calls, or `--public-only` to test PIB/Odisha while IE is
missing. The latter is explicitly partial and uses a separate output folder.
The test does not publish or modify the production digest.

With `--gemini-direct`, Hydrogen uses the configured Google key, Sol streams
through OpenRouter, and reports are saved under `all-sources-gemini-direct`
(or `public-pilot-gemini-direct`). Without that flag both models use OpenRouter.
Both branches checkpoint responses, validate quiz evidence and Odia pointer IDs,
and write per-call receipts. OpenRouter charges are reported by the API; direct
Google prices are standard-rate estimates. TTS delivery instructions are separate
from the locked narration; `--sample-audio` uses the same configured Google
voice for one explanation from each branch, preferring a common story. See
[GPT-6.2 prompting](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.2-sol)
and [OpenRouter streaming](https://openrouter.ai/docs/api/reference/streaming).

A full comparison requires verified Indian Express evidence in the shared
digest. If the first draft uses only public sources, the runner requests a
newspaper supplement from approved headlines and checks the exact page evidence
before continuing. Each full-run quiz must retain Indian Express coverage.

### Teaching V3 background comparison

V3 is local and private. It uses the accepted quiz and the verified digest;
it does not change the daily digest, editorial prompts, or cloud publication.
Use Python 3.12 with the regular media dependencies. Install the alignment
stack in the video environment, not the digest's Python environment:

```powershell
& $python -m pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cpu
& $python -m pip install -r src/video_pipeline/requirements-v3.txt
& $python -m src.video_pipeline local-lesson --teaching-v3 --date 2026-11-19 --limit 2 --keys-xlsx "api keys.xlsx" --reuse-quiz outputs/2026-11-19/video-v2-2/quiz.json --reuse-audio outputs/2026-11-19/video-v2-2
```

- The output is `outputs/2026-11-19/video-v3-2`. Each model gets its own
  `lesson.mp4`; `comparison.json` explicitly records any blocked variant.
  The three versions use the same question order, narration, timer, and bullets.
- Hydrogen selects a topic and writes evidence-linked English display bullets
  in one call per question. It writes conversational Odia in batches of up to
  five questions, with one spoken block per bullet. Every actual word highlight
  on an English question is confirmed against local audio. The five-second
  countdown includes the short Odia cue and locally generated sound ticks.
- The scene models write a constrained set of literal JavaScript scene calls.
  The program parses and bounds their inputs, then the trusted Three.js renderer
  builds the meshes and animation. It never executes model-authored JavaScript.
  Inspect the original model output in `scene_source_*.json`.
- DeepSeek is the default 3D background author. Use `--scene-models hydrogen`
  for a comparison. Add `--scene-models neon --allow-paid-neon` only
  when approved for paid use; it reads the same cached inputs and narration.
  No model substitutes for a failed comparison variant.
- Add `--scene-models glm` to try the exact `glm-5.3` model on Z.ai as a
  separate comparison. Usage is reported under `scene_glm`; rendering and
  reusing already saved narration make no new TTS calls.
- `alignment_status.json` distinguishes confirmed timing from review flags.
  Check `api_usage.md` for measured token counts and estimated rates.
  `api_cost_forecast.md` extrapolates a 20-question budget from the actual
  pilot, keeping the original quiz generation costs separate. It is not a
  20-question live benchmark. Nothing is uploaded or scheduled by V3.

### Teaching v2 pilot

Run from the workspace root, using the already accepted November 19 quiz:

```powershell
py -3.12 -m src.video_pipeline local-lesson --date 2026-11-19 --teaching-v2 --limit 2 --reuse-quiz "outputs\2026-11-19\video-local-5\quiz.json" --keys-xlsx "api keys.xlsx" --allow-unaligned-preview
```

This produces the beat-by-beat MP4, storyboard, narration, local recognition
report and API usage in `outputs/2026-11-19/video-v2-2/`. Rerun the same
command to reuse successful script and speech checkpoints; add
`--prepare-only` to stop after the script and storyboard. The optional
`--telegram-pdf-url` is only for an operator-confirmed post with the specific
edition's PDF. Public scheduling for v2 is intentionally blocked.

For a rights-cleared image, pass `--assets images.json` on a local v2 run.
Key the manifest by question ID, with `path` (relative to that JSON file or
absolute), `license`, `attribution`, and `approved: true` for each JPEG or PNG.
The image appears only during teaching after the answer, with its attribution.
It does not change or resynthesize the narration.

To inspect a WAV or MP3 locally (no speech-recognition key or charge):

```powershell
py -3.12 -m src.video_pipeline recognize --audio ".\sample.wav" --language en
py -3.12 -m src.video_pipeline recognize --audio ".\sample.wav" --language or --transcript ".\locked-script.txt"
```

Install the media requirements and make FFmpeg available first. The first
run downloads the local recognition weights. The optional transcript must
contain only the spoken passage in UTF-8. The result distinguishes the
recognizer's raw guesses from the measured spans that match the script;
approved aliases can match a phrase without creating unobserved word times.
Cloud operators can opt into a private test via `lesson --teaching-v2`;
the existing daily workflow and release gates do not switch automatically.

### Existing workflow

- `src/video_pipeline/prompts.py`: MCQ, independent check, Hydrogen and TTS.
  Evidence must occur on the exact PDF page and in the verified article's
  current reporting. Background and Static Points are ineligible.
- `content.py` validates data; `audio.py` aligns actual speech; `lesson.py`
  builds the silent countdown and synchronized timeline; `renderer/`
  contains the standalone video design; `youtube.py` handles uploads.
- The renderer uses a title sequence, a baked Three.js watch, episode progress,
  a distinct reveal, and paged teaching slides. It captures moving frames and
  every caption change, then holds unchanged frames in FFmpeg at 30 fps. The
  visual template takes the daily timeline; it contains no hardcoded quiz.
- Drive holds `finished-digests/{edition}/ready.json`,
  `video-editions/{edition}/{version}/` (quiz, scripts, timing, captions,
  cover, master MP4), and the edition-level upload ledger. Staged inputs and
  finished digests are not removed by the video media expiry policy.
- Look at the timestamped Actions log. HTTP 429 or exhausted credits pause the
  run; 503s use bounded retry; a staged PDF mismatch blocks model calls.
  If a clip fails speech recognition, review pronunciation and code-switching
  before enabling the public schedule. Never replace failed word timings with
  evenly spaced estimates. An expired upload session with no confirmed YouTube
  video ID requires an operator to check YouTube Studio before clearing its
  ledger entry.

## Verification

`python -m pytest tests/test_video_pipeline.py -q` runs offline.
After installing the renderer dependencies, set
`SWAYAMPREP_TEST_VIDEO_RENDER=1` and rerun to exercise real Three.js,
Remotion and FFmpeg using synthetic narration fixtures.
