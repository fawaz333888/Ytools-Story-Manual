"""Word-level subtitle timing without a TTS engine.

The original pipeline got word timings for free from edge-tts `WordBoundary`
events. Manual mode has no TTS, so timings come from one of four sources:

  srt      user-supplied cues (.srt); words are distributed inside each cue
           proportionally to their length
  align    whisper transcription matched against the uploaded script with
           difflib; timings come from the audio, spelling comes from the script
           (this is what keeps character names and numbers correct)
  whisper  audio only; both timing and spelling come from ASR
  estimate script spread over the audio duration by character weight; no
           acoustic grounding at all -- off by seconds on long clips

Every path returns a list[Word] on one absolute timeline starting at 0.0.
"""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass

MODES = ("auto", "srt", "align", "whisper", "estimate", "off")


@dataclass
class Word:
    text: str
    start: float
    end: float


class TimingError(RuntimeError):
    pass


# --- helpers ---------------------------------------------------------------

def _weight(text: str) -> float:
    """Relative speaking weight of a token: letters plus a pause for endings."""
    w = float(len(re.sub(r"\s+", "", text)) + 1)
    if text and text[-1] in ".!?…":
        w += 3.0  # sentence-final pause
    elif text and text[-1] in ",;:":
        w += 1.5
    return w


def _spread(texts: list[str], start: float, end: float) -> list[Word]:
    """Distribute tokens over [start, end] by character weight."""
    if not texts:
        return []
    span = max(0.0, end - start)
    weights = [_weight(t) for t in texts]
    total = sum(weights) or 1.0
    out: list[Word] = []
    t = start
    for text, w in zip(texts, weights):
        dur = span * (w / total)
        out.append(Word(text=text, start=round(t, 3), end=round(t + dur, 3)))
        t += dur
    return out


def _tokenize(text: str) -> list[str]:
    return [t for t in re.split(r"\s+", (text or "").strip()) if t]


def _key(token: str) -> str:
    """Comparison key: lowercase alphanumerics only."""
    return re.sub(r"[^\w]", "", token.lower())


# --- SRT -------------------------------------------------------------------

_TC = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def parse_srt(path: str) -> list[Word]:
    """Parse an .srt file into words, splitting each cue by character weight."""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        raw = fh.read().replace("\r\n", "\n").replace("\r", "\n")

    words: list[Word] = []
    for block in re.split(r"\n{2,}", raw):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        tc_idx = next((i for i, ln in enumerate(lines) if _TC.search(ln)), None)
        if tc_idx is None:
            continue
        m = _TC.search(lines[tc_idx])
        assert m is not None
        h1, m1, s1, f1, h2, m2, s2, f2 = m.groups()
        start = int(h1) * 3600 + int(m1) * 60 + int(s1) + int(f1.ljust(3, "0")) / 1000.0
        end = int(h2) * 3600 + int(m2) * 60 + int(s2) + int(f2.ljust(3, "0")) / 1000.0
        text = " ".join(lines[tc_idx + 1:]).strip()
        text = re.sub(r"<[^>]+>", "", text).replace("{\\an8}", "").strip()
        if not text:
            continue
        words.extend(_spread(_tokenize(text), start, max(start, end)))

    if not words:
        raise TimingError(f"no cues parsed from {path} (not a valid .srt?)")
    # guard against overlapping cues: keep the list monotonic
    prev_end = 0.0
    for w in words:
        if w.start < prev_end:
            w.start = prev_end
        if w.end <= w.start:
            w.end = w.start + 0.05
        prev_end = w.end
    return words


# --- whisper ---------------------------------------------------------------

def _whisper_model(model: str, language: str):
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as exc:  # pragma: no cover - optional dependency
        raise TimingError(
            "faster-whisper not installed. Install with: pip install faster-whisper"
        ) from exc
    try:
        import torch  # type: ignore

        device = "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        device = "cpu"
    compute = "float16" if device == "cuda" else "int8"
    return WhisperModel(model, device=device, compute_type=compute)


def _pcm_16k(path: str):
    """Decode any audio file to a mono 16 kHz float32 array.

    faster-whisper's own loader goes through PyAV, whose API drifts between
    releases; decoding with the ffmpeg binary we already depend on keeps the
    ASR path stable (and avoids a PyAV version pin).
    """
    import tempfile
    import wave

    import numpy as np

    from .render.ffutil import FFRunner

    ff = FFRunner()
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        ff.run(
            [
                ff.ffmpeg, "-y", "-v", "error", "-i", path, "-vn",
                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", tmp.name,
            ]
        )
        with wave.open(tmp.name, "rb") as fh:
            raw = fh.readframes(fh.getnframes())
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def whisper_words(
    audio_path: str,
    language: str = "id",
    model: str = "small",
    on_progress=None,
) -> list[Word]:
    """Transcribe with word timestamps. Spelling comes from ASR."""
    asr = _whisper_model(model, language)
    if on_progress:
        on_progress(f"decoding audio for whisper")
    audio = _pcm_16k(audio_path)
    if on_progress:
        on_progress(f"transcribing with whisper {model}")
    segments, _info = asr.transcribe(
        audio, language=None if language == "auto" else language,
        word_timestamps=True, vad_filter=True,
    )
    words: list[Word] = []
    for seg in segments:
        for w in getattr(seg, "words", None) or []:
            text = (w.word or "").strip()
            if text:
                words.append(Word(text=text, start=float(w.start), end=float(w.end)))
    if not words:
        raise TimingError("whisper produced no words (silent or unsupported audio?)")
    return words


# --- align: script spelling + whisper timing --------------------------------

def align_words(
    script: str,
    audio_path: str,
    language: str = "id",
    model: str = "small",
    duration: float = 0.0,
    on_progress=None,
) -> tuple[list[Word], float]:
    """Match the known script against the audio transcript.

    Returns (words, match_ratio). Words keep the script's spelling; each one
    gets the start/end of the transcript token(s) it was matched to. Unmatched
    script words are interpolated between their anchored neighbours.
    """
    ref = _tokenize(script)
    if not ref:
        raise TimingError("empty script, nothing to align")
    hyp = whisper_words(audio_path, language=language, model=model, on_progress=on_progress)

    ref_keys = [_key(t) for t in ref]
    hyp_keys = [_key(w.text) for w in hyp]

    # anchor map: every confidently matched script token -> (start, end)
    anchors: dict[int, tuple[float, float]] = {}
    matcher = difflib.SequenceMatcher(a=ref_keys, b=hyp_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                anchors[i1 + k] = (hyp[j1 + k].start, hyp[j1 + k].end)
        elif tag == "replace" and (i2 - i1) == (j2 - j1):
            # punctuation/case drift only: pair them 1:1, timing still valid
            for k in range(i2 - i1):
                anchors[i1 + k] = (hyp[j1 + k].start, hyp[j1 + k].end)

    ratio = len(anchors) / float(len(ref) + 1e-9)

    # fill the gaps between anchors, proportional to character weight
    out: list[Word] = []
    i = 0
    n = len(ref)
    last_end = 0.0
    while i < n:
        if i in anchors:
            start, end = anchors[i]
            if start < last_end:  # keep monotonic
                start = last_end
            if end <= start:
                end = start + 0.05
            out.append(Word(text=ref[i], start=start, end=end))
            last_end = end
            i += 1
            continue

        # collect the run of unanchored tokens
        j = i
        while j < n and j not in anchors:
            j += 1
        gap_start = last_end
        gap_end = anchors[j][0] if j < n else max(duration, last_end + 0.5)
        if gap_end <= gap_start:
            gap_end = gap_start + 0.3 * (j - i)
        out.extend(_spread(ref[i:j], gap_start, gap_end))
        if out:
            last_end = out[-1].end
        i = j

    return out, ratio


# --- estimate ---------------------------------------------------------------

def estimate_words(script: str, duration: float) -> list[Word]:
    """Spread the script over the audio duration. No acoustic grounding."""
    tokens = _tokenize(script)
    if not tokens:
        raise TimingError("empty script, nothing to estimate")
    if duration <= 0:
        raise TimingError("audio duration unknown, cannot estimate timing")
    return _spread(tokens, 0.0, duration)


# --- dispatch ---------------------------------------------------------------

def resolve_subtitle(
    source: str,
    audio_path: str,
    script: str,
    duration: float,
    language: str = "id",
    model: str = "small",
    on_progress=None,
    subs_path: str = "",
) -> tuple[list[Word] | str, str, str]:
    """Resolve the configured subtitle source.

    Returns (words_or_ass_path, mode_used, warning). `mode_used` is one of
    srt | align | whisper | estimate | ass | off. When an .ass file is on disk
    it is returned as a path (burned as-is, no styling rewrite).
    """
    if not source or source == "off":
        return [], "off", ""

    warn = ""
    if source in ("srt", "auto"):
        if subs_path and os.path.isfile(subs_path):
            if subs_path.lower().endswith(".ass"):
                return subs_path, "ass", ""
            return parse_srt(subs_path), "srt", ""
        if source == "srt":
            return [], "off", "subtitle.source=srt but no .srt/.ass file was uploaded"

    if source in ("align", "auto") and script.strip():
        try:
            words, ratio = align_words(
                script, audio_path, language=language, model=model,
                duration=duration, on_progress=on_progress,
            )
            if ratio < 0.7:
                warn = (
                    f"script/audio match only {ratio:.0%}; the audio may be a "
                    "different draft than the script"
                )
            return words, "align", warn
        except TimingError as exc:
            if source == "align":
                raise
            warn = f"align unavailable ({exc}); fell back to transcript"

    if source in ("whisper", "auto"):
        try:
            return whisper_words(audio_path, language=language, model=model,
                                 on_progress=on_progress), "whisper", warn
        except TimingError as exc:
            if source == "whisper":
                raise
            if not script.strip():
                return [], "off", (warn + "; " if warn else "") + f"no subtitles: {exc}"

    # `estimate` is opt-in only: without acoustic grounding it drifts, so auto
    # never silently degrades into it.
    if source == "estimate" and script.strip():
        return estimate_words(script, duration), "estimate", (
            warn + "; " if warn else ""
        ) + "timing is proportional (not acoustic); expect drift"

    return [], "off", warn


__all__ = [
    "Word", "TimingError", "MODES", "parse_srt", "whisper_words",
    "align_words", "estimate_words", "resolve_subtitle",
]

