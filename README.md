# Ytools-Story — Manual Edition

Faceless video assembly **without any AI generation**: you bring the background
footage and the narration audio, the pipeline builds the rest.

Fork of [`fawaz333888/Ytools-Story`](https://github.com/fawaz333888/Ytools-Story)
with the LLM story generator and the Edge-TTS narration stage removed, the
inline preview dropped, and the narration input changed to an uploaded audio
file. Everything that made the render look good — particle fields, watermark,
thumbnail card, animated subscribe pill, audio spectrum, karaoke subtitles,
virtual camera motion, NVENC detection — is inherited unchanged.

## What changed vs upstream

| Upstream | Here |
|---|---|
| Story from LLM (`openai`/`anthropic`) or a `.txt` | **Only your `.txt`**, optional |
| Edge-TTS narration + word timings | **Your uploaded audio** (`mp3/m4a/wav/opus/aac/flac`) |
| Karaoke timings from TTS `WordBoundary` | `.srt` → alignment → whisper → `off` |
| Inline video preview cell | removed; the run prints a hard `ffprobe` summary |
| ~40 config keys incl. `story.*`, `tts.*` | ~28 keys; legacy sections ignored with a note |

Removed: `ytools/story/` (968 lines), `ytools/tts/` (249 lines), `openai`,
`anthropic`, `edge-tts` dependencies. Added: `ytools/media.py` (audio probe +
normalise), `ytools/timing.py` (4 subtitle timing sources), bundled DejaVu font
so libass renders on containers without fontconfig.

## Flow

```
footage ─┐
audio ───┼─► 1 VALIDATE ─ probe footage, probe+normalise audio (48k mono wav),
script ──┤                 script word count vs audio duration (wpm sanity)
subs ────┘
         2 OVERLAY ──── particles.mov · watermark.png · card.png · subscribe.png
         3 SUBTITLE ─── srt → align → whisper → off  →  subtitle.ass
         4 COMPOSE ──── one ffmpeg pass: cover-scale + virtual pan, burn overlays,
          │             mux narration, loop footage, -t = audio duration
         5 DELIVER ──── output/video.mp4 + output/meta.txt
```

Duration is driven entirely by the uploaded audio; the footage and particle
overlay are looped with `-stream_loop -1`.

## Subtitle ladder (`subtitle.source=auto`)

| Order | Condition | Result |
|---|---|---|
| 1 | `.srt` / `.ass` uploaded | `.srt` parsed and restyled; `.ass` burned as-is |
| 2 | script + audio, `faster-whisper` installed | script spelling + whisper timing (difflib anchors) |
| 3 | audio only, `faster-whisper` installed | full ASR transcript |
| 4 | nothing usable | subtitles off, with a warning — **the render still runs** |

`estimate` spreads the script over the audio duration by character weight: no
acoustic grounding, opt-in only, expect drift. `auto` never degrades into it.

Word timings inside an uploaded `.srt` cue are distributed proportionally to
word length, so a cue that is mis-timed in the file stays mis-timed on screen.

## Install

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
# optional, only for subtitle timing without a .srt:
pip install faster-whisper
```

ffmpeg is required (system, or the `imageio-ffmpeg` bundle). A GPU with NVENC
makes the encode 3-5x faster; without it the pipeline falls back to x264 after
a smoke test.

## CLI

```bash
python -m ytools init                              # write ytools_config.yaml
python -m ytools probe --footage f.mp4 --audio n.mp3
python -m ytools run --footage f.mp4 --audio n.mp3
python -m ytools run --footage f.mp4 --audio n.mp3 --script teks.txt
python -m ytools run --footage f.mp4 --audio n.mp3 --subs subs.srt --subtitle-source srt
python -m ytools run --footage f.mp4 --audio n.mp3 --no-subtitles --filename final.mp4
```

Everything the notebook form exposes is also a flag: `--style`, `--encoder`,
`--width/--height/--fps`, `--subtitle-source`, `--filename`.

## Config

`python -m ytools init` writes the full default file. Highlights:

| Key | Default | Notes |
|---|---|---|
| `audio.volume` | `1.0` | gain applied while normalising the upload |
| `subtitle.source` | `auto` | `auto/srt/align/whisper/estimate/off` |
| `subtitle.style` | `karaoke` | `karaoke` word highlight, `simple` plain lines |
| `subtitle.language` | `id` | whisper hint (`id`/`en`/`auto`) |
| `subtitle.whisper_model` | `small` | `tiny/base/small/medium/large-v3` |
| `video.motion` | `slow_drift` | `none/slow_drift/slow_zoom` |
| `overlays.card.title` | `""` | empty = first 9 words of the script |
| `output.filename` | `video.mp4` | plain filename, written under `output.dir` |

An old config that still contains `story:` or `tts:` sections loads fine: those
sections are dropped and reported once, never fatal.

## Colab

`colab/Ytools-Story.ipynb` is generated from `colab/build_notebook.py`
(edit the builder, never the `.ipynb`):

| Cell | Function |
|---|---|
| 1 | clone repo + `pip install -r requirements.txt` |
| 2 | ffmpeg / NVENC detection, `YTOOLS_FFMPEG` |
| 3 | mount Google Drive |
| 4 | config form (`#@param`) |
| 5 | upload footage, audio, script, srt, plus logo/thumbnail only when the matching overlay is on |
| 6 | probe summary + run |
| 7 | copy `video.mp4` + `meta.txt` to Drive per date |

The run cell prints `1280x720 · 30fps · duration · size · x realtime` — objective
evidence instead of an inline player.

## Layout

```
ytools/
  config.py     defaults + validation (legacy sections tolerated)
  media.py      audio probe, normalise to 48k mono wav, wpm sanity check
  timing.py     Word, srt parse, whisper, script-audio alignment, estimate
  pipeline.py   validate → overlays → subtitles → compose → meta.txt
  overlays/     particles, watermark, card, subscribe, subtitle (ASS builder)
  render/       ffutil (binary/NVENC discovery), composer (filter graph)
  assets/       bundled DejaVu fonts (see FONT-LICENSE.txt)
colab/          notebook builder + generated notebook
tests/fixtures/ 30s 720p30 footage for a fast end-to-end run
```

## Troubleshooting

- **Subtitles missing on a bare container** — libass needs fonts; the bundled
  `ytools/assets` directory is passed via `:fontsdir=`. If you override
  `subtitle.font`, that file's directory is used instead.
- **`faster-whisper not installed`** — expected when `subtitle.source` resolves
  to `align`/`whisper`. Upload a `.srt`, or `pip install faster-whisper`.
- **Card missing** — `overlays.card.enabled=true` requires `thumbnail_path`.
  The pipeline raises before rendering, not after 20 minutes of encoding.
- **"audio may be a different draft"** — the wpm check: <70 or >240 words per
  minute against the script. Change the audio or the script; the render still
  proceeds.
- **GPU present but x264 used** — the NVENC smoke test failed
  (`h264_nvenc usable: False` in the log); the render continues on CPU.

## License

Code inherits the upstream repository's terms. Bundled DejaVu fonts are
distributed under the DejaVu Fonts license (see `ytools/assets/FONT-LICENSE.txt`).
