# Changelog

## 2026-12-04

### Canonical Categories Through MCQ Rendering

- Added one canonical 18-category resolver for source labels, digest chapters,
  PDF category pills, quiz records, and video rendering. Legacy labels resolve
  to the canonical vocabulary; story categories are no longer guessed later
  from a broad chapter or headline.
- Article-writing calls now use the unchanged strict prompt library as
  Universal System Preamble + matching Source Rules + matching Category
  Prompt. Calls are isolated by category and capped at five articles.
- The PDF now uses the digest's category for its pill and applies a distinct
  category color. The Kinetic Prism renderer assigns each MCQ a deterministic
  category motion profile and accent while keeping the approved visual layout.
- Rebuilt `FILEMAP.md` to list only the final digest-to-MCQ-video workflow.
- Added category, prompt-selection, batching, PDF-tag, and animation tests.

## 2026-12-01

### Final Review Update

- Reworked the printable PDFs to the requested A4 editorial system, embedding
  Plus Jakarta Sans and Noto Sans with rupee validation, linked contents,
  running headers/footers, national/Odisha palettes, page-safe article leads,
  KPI strips, and a new-page Odisha supplement. The layout-only rebuild used
  saved verified Markdown and quiz JSON.
- Rendered the full 20-question lesson in the supplied Kinetic Prism canvas at
  1920x1080/30 fps, using per-headline categories and saved intro, narration,
  and Lyria music. The 32:41 MP4 is under
  `outputs/2026-12-01/kinetic-prism-review/`.
- Fixed the audio graph to preserve AAC 48 kHz stereo, then remixed the
  existing video stream without recapturing frames. Intro crescendo, stronger
  background level, transition pulses, and voice ducking are recorded in the
  mix manifest. No API calls were made for the PDF rebuild, render, or remux.
- The final video remains review-only: 31/214 speech beats passed; 0/20
  question stems and 4/20 reveal anchors passed. Sixteen reveal anchors remain
  unverified and public release is disabled.

### Initial Production Run

- Repaired the local video run to use the Python 3.12 speech-alignment
  environment, support a 20-question edition, reuse cached narration, record
  provider failures clearly, and refuse silent fallback when a scene recipe is
  missing.
- Generated the 2026-12-01 verified digest, printable digest and MCQ PDFs,
  20-question quiz, Odia teaching scripts, evidence bullets, and a private
  1280x720/30 fps MP4 with the supplied intro, Lyria instrumental bed, and
  constrained DeepSeek moving-object scenes.
- Added/retained per-run usage and rendering diagnostics. The output is
  review-only: 31/214 speech beats passed; 0/20 question stems and 4/20 reveal
  anchors passed verification. Public release remains disabled.
- Corrected the shared usage-report heading so digest-preparation costs are not
  mislabeled as video costs; refreshed today's reports from their saved call
  records.
- Updated architecture, runbook, context, session log, and this core-only file
  map with the actual run and remaining alignment/design checks.

## 2026-11-26

- Kept the approved five-question selection and added pre-render validation for
  answer keys, current-news answer evidence, Important Days coverage, balanced
  answer letters, English bullets, and Odia teaching beats.
- Replaced the repeated spoken thinking cue with a silent five-second clock
  and ticks; cut directly from intro to quiz.
- Made the explanation a left-side section with a narration-synchronized red
  pulse on the active bullet and a visible right-side DeepSeek 3D object lane.
- Added the ambient WAV bed exported from the supplied studio design, mixed
  beneath narration with voice-safe ducking. The MP4 remains canvas-only.
- Added a color hierarchy and bold red treatment for names, acronyms, dates,
  amounts, and other numbers in the digest and quiz PDFs.
- Made exam pointers true red-bullet rows and separated the explanation lane
  from a brighter, animated DeepSeek object lane.
- Removed the redundant Odia teaser so each question is spoken once in English
  and once as an Odia paraphrase.
- Rendered the revised five-question Nov 25 MP4 from cached assets only; no new
  model or TTS calls. Marked all five answer-letter anchors review-required
  because local English speech alignment was unavailable.
- Added a Kinetic Prism review-render path that uses the supplied intro and
  quiz studio at 1080p, keeps the screen canvas-only, and reuses the studio's
  instrumental bed. The saved five questions and answer letters are unchanged.
- Replaced the full Odia question translation with one concise, question-matched
  Odia gist; added one try cue at the start of the five-second clock. Updated
  only video-script instructions, not article-generation prompts.
- Removed the Kinetic Prism review's dependency on per-question DeepSeek scene
  calls, fixed the timer reveal state and successive-frame canvas reset, and
  added focused tests. Core project documentation now identifies this renderer
  as the active review workflow and keeps FILEMAP limited to workflow files.
- Rendered the revised five-question review to
  `outputs/2026-11-25/kinetic-prism-pilot/` at 1080p/30 fps with the supplied
  intro, canvas-only Kinetic Prism visuals, and embedded ambient music. The
  export is review-only because all five answer-letter timing anchors require
  independent alignment verification.
- Reused 55 matching narration clips and synthesized four changed clips. The
  run receipt records 31 successful TTS calls across the interrupted and
  resumed attempts, with an estimated standard-rate total of $0.039568.
- Updated the audio cache lookup to reuse exact current-format clips from the
  previous pilot before requesting new TTS audio.
