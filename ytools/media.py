"""Audio input handling: probe + normalise to a canonical wav.

The original pipeline produced `tts/narration.wav` at 24 kHz mono. Manual mode
receives an arbitrary upload (mp3/m4a/wav/opus/aac), so everything is decoded
once into the same canonical format the composer already expects: 48 kHz mono
PCM. Doing it here (instead of in ffmpeg's filter graph) means the compose step
stays byte-identical to the upstream project.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

SAMPLE_RATE = 48000
SUPPORTED_EXT = (".mp3", ".m4a", ".wav", ".opus", ".ogg", ".aac", ".flac", ".webm")


class AudioError(RuntimeError):
    pass


@dataclass
class AudioInfo:
    path: str = ""
    duration: float = 0.0
    sample_rate: int = 0
    channels: int = 0
    codec: str = ""


def probe_audio(ff, path: str) -> AudioInfo:
    """Read duration/codec/sample rate of the first audio stream."""
    if not os.path.isfile(path):
        raise AudioError(f"audio not found: {path}")
    if ff.ffprobe is None:
        raise AudioError("ffprobe is required to read the uploaded audio")

    proc = ff.run(
        [
            ff.ffprobe, "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=codec_name,sample_rate,channels,duration",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1", path,
        ],
        check=False,
    )
    info = AudioInfo(path=path)
    for line in (proc.stdout or "").splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k == "codec_name":
            info.codec = v
        elif k == "sample_rate":
            info.sample_rate = int(float(v))
        elif k == "channels":
            info.channels = int(float(v))
        elif k == "duration" and info.duration == 0.0:
            try:
                info.duration = float(v)
            except ValueError:
                pass

    if info.duration <= 0:
        raise AudioError(
            f"cannot read duration from {os.path.basename(path)} "
            "(corrupt file or no audio stream?)"
        )
    return info


def to_canonical_wav(ff, src: str, dst: str, volume: float = 1.0) -> AudioInfo:
    """Decode `src` to mono 48 kHz PCM s16le at `dst`; return the new info."""
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    af = f"volume={volume:g}" if abs(volume - 1.0) > 1e-6 else "anull"
    ff.run(
        [
            ff.ffmpeg, "-y", "-v", "error", "-i", src, "-vn",
            "-af", af, "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-c:a", "pcm_s16le", dst,
        ]
    )
    return probe_audio(ff, dst)


def check_wpm(word_count: int, duration: float) -> str:
    """Return a warning string when narration and script clearly disagree.

    Speaking rate is ~130 wpm for narration-style delivery; a big deviation
    almost always means the uploaded audio is a different draft than the text.
    """
    if word_count <= 0 or duration <= 0:
        return ""
    wpm = word_count / (duration / 60.0)
    if wpm < 70:
        return f"{word_count} words in {duration:.0f}s = {wpm:.0f} wpm (slow); audio may be a different draft"
    if wpm > 240:
        return f"{word_count} words in {duration:.0f}s = {wpm:.0f} wpm (fast); text may be longer than the audio"
    return ""


__all__ = ["AudioInfo", "AudioError", "probe_audio", "to_canonical_wav",
           "check_wpm", "SAMPLE_RATE", "SUPPORTED_EXT"]
