"""Pipeline: inputs -> overlay assets -> subtitles -> compose.

Manual edition: the narration is an uploaded audio file and the script is an
optional text file, so there is no TTS stage and no story generation. Overlay
cache keys and the composer call are inherited unchanged from the upstream
project -- only the narration source and the duration source moved.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .config import Config
from .media import AudioError, check_wpm, probe_audio, to_canonical_wav
from .overlays import card as card_mod
from .overlays import particles as particles_mod
from .overlays import subscribe as subscribe_mod
from .overlays import subtitle as subtitle_mod
from .overlays import watermark as watermark_mod
from .render.composer import Composer, RenderInputs, RenderOpts, RenderResult
from .render.ffutil import FFRunner
from .timing import TimingError, resolve_subtitle
from .utils import clean_text

MAX_TITLE_CHARS = 70
MAX_TITLE_WORDS = 9


@dataclass
class PipelineArtifacts:
    footage: str = ""
    audio_source: str = ""
    narration_path: str = ""
    duration: float = 0.0
    script_path: str = ""
    words: list = field(default_factory=list)
    subtitle_path: str = ""
    subtitle_mode: str = ""
    particles_path: str = ""
    watermark_path: str = ""
    watermark_geometry: tuple[int, int, int, int, str, str] | None = None
    card_path: str = ""
    card_geometry: tuple[int, int, int, int] | None = None
    subscribe_path: str = ""
    subscribe_size: tuple[int, int] | None = None
    title: str = ""
    meta_path: str = ""
    warnings: list[str] = field(default_factory=list)
    result: RenderResult | None = None


def derive_title(script: str) -> str:
    """First meaningful sentence of the script, trimmed for a card overlay.

    No LLM in this edition: the card title is the opening line of the story,
    which is exactly what the narration says.
    """
    text = clean_text(script or "")
    if not text:
        return ""
    first = re.split(r"(?<=[.!?…])\s+", text, maxsplit=1)[0].strip()
    first = first.strip("\"'“”‘’ ")
    words = first.split()
    if len(words) > MAX_TITLE_WORDS:
        first = " ".join(words[:MAX_TITLE_WORDS]) + "…"
    if len(first) > MAX_TITLE_CHARS:
        first = first[: MAX_TITLE_CHARS - 1].rstrip() + "…"
    return first


class Pipeline:
    def __init__(
        self,
        workdir: str,
        config: Config,
        ff: FFRunner | None = None,
        on_stage: Callable[[str], None] | None = None,
    ):
        self.workdir = workdir
        self.cfg = config
        self.ff = ff or FFRunner()
        self.artifacts = PipelineArtifacts()
        self._stage = on_stage or (lambda msg: None)
        self._t0 = 0.0
        os.makedirs(workdir, exist_ok=True)

    def stage(self, msg: str) -> None:
        elapsed = f" ({time.time() - self._t0:.0f}s)" if self._t0 else ""
        print(f"[pipeline] {msg}{elapsed}", flush=True)
        self._stage(msg)

    def warn(self, msg: str) -> None:
        self.artifacts.warnings.append(msg)
        print(f"[pipeline] WARN {msg}", flush=True)

    # -- preflight ---------------------------------------------------------

    def _preflight(self, footage: str, audio: str, subs: str | None) -> None:
        missing = [
            (label, path)
            for label, path in (("footage", footage), ("audio", audio), ("subs", subs))
            if path and not os.path.isfile(path)
        ]
        if missing:
            raise FileNotFoundError(
                "missing input(s): " + ", ".join(f"{k}={v!r}" for k, v in missing)
            )
        if self.cfg.get("overlays.card.enabled"):
            thumb = self.cfg.get("overlays.card.thumbnail_path")
            if not thumb or not os.path.isfile(str(thumb)):
                raise FileNotFoundError(f"card enabled but thumbnail missing: {thumb!r}")
        if self.cfg.get("overlays.watermark.style") == "logo":
            logo = self.cfg.get("overlays.watermark.logo_path")
            if not logo or not os.path.isfile(str(logo)):
                raise FileNotFoundError(
                    f"watermark style=logo but logo missing: {logo!r}"
                )

    # -- main --------------------------------------------------------------

    def run(
        self,
        footage: str,
        audio: str,
        script_path: str | None = None,
        subs_path: str | None = None,
        skip_particles: bool = False,
    ) -> PipelineArtifacts:
        a = self.artifacts
        self._t0 = time.time()

        self.stage("validating inputs")
        self._preflight(footage, audio, subs_path)
        a.footage = footage
        a.audio_source = audio

        # 1. probe + normalise audio (its duration drives the whole render)
        self.stage("probing audio")
        try:
            src_info = probe_audio(self.ff, audio)
        except AudioError:
            raise
        self.stage(
            f"audio {src_info.duration:.1f}s {src_info.codec} "
            f"{src_info.sample_rate}Hz {src_info.channels}ch"
        )
        a.narration_path = os.path.join(self.workdir, "narration.wav")
        info = to_canonical_wav(
            self.ff, audio, a.narration_path,
            volume=float(self.cfg.get("audio.volume", 1.0)),
        )
        a.duration = info.duration
        if a.duration < 3.0:
            self.warn(f"narration is only {a.duration:.1f}s; the video will be very short")

        # 2. script (optional)
        script = ""
        if script_path:
            with open(script_path, encoding="utf-8", errors="replace") as fh:
                script = clean_text(fh.read())
            a.script_path = os.path.join(self.workdir, "script.txt")
            with open(a.script_path, "w", encoding="utf-8") as fh:
                fh.write(script)
            word_count = len(script.split())
            self.stage(f"script loaded: {word_count} words")
            wpm_warn = check_wpm(word_count, a.duration)
            if wpm_warn:
                self.warn(wpm_warn)
        else:
            self.stage("no script uploaded (subtitles fall back to audio only)")

        W = self.cfg.get("video.width")
        H = self.cfg.get("video.height")
        FPS = self.cfg.get("video.fps")

        # 3. particles (cache key unchanged from upstream)
        if not skip_particles and self.cfg.get("overlays.particles.enabled"):
            style = self.cfg.get("overlays.particles.style", "dust")
            density = self.cfg.get("overlays.particles.density", 120)
            part_size = self.cfg.get("overlays.particles.size", 1.0)
            loop_seconds = self.cfg.get("overlays.particles.loop_seconds", 8.0)
            part_name = (
                f"particles_{style}_{W}x{H}_{FPS}fps_{loop_seconds}s"
                f"_n{density}_s{part_size}_v2.mov"
            )
            a.particles_path = os.path.join(self.workdir, part_name)
            if not os.path.isfile(a.particles_path):
                self._prune_cache("particles_", style, part_name)
                self.stage(f"rendering particles ({style}, n={density}, size={part_size})")
                particles_mod.render_particles(
                    a.particles_path,
                    style=style,
                    width=W,
                    height=H,
                    fps=FPS,
                    loop_seconds=loop_seconds,
                    density=density,
                    size_mult=part_size,
                    workdir=os.path.join(self.workdir, "pframes"),
                    ff=self.ff,
                )
            else:
                self.stage("particles cached")

        # 4. watermark
        if self.cfg.get("overlays.watermark.enabled"):
            wm_style = self.cfg.get("overlays.watermark.style", "badge")
            wm_text = self.cfg.get("overlays.watermark.text", "@channel")
            wm_position = self.cfg.get("overlays.watermark.position", "top-right")
            wm_font_size = self.cfg.get("overlays.watermark.font_size", 0)
            wm_logo = self.cfg.get("overlays.watermark.logo_path")
            safe_text = "".join(c if c.isalnum() or c in "-_." else "_" for c in wm_text)[:24]
            logo_tag = os.path.splitext(os.path.basename(wm_logo or ""))[0][:20] or "nologo"
            a.watermark_geometry = watermark_mod.render_watermark(
                os.path.join(self.workdir, "watermark_probe.png"),
                text=wm_text,
                style=wm_style,
                logo_path=wm_logo,
                position=wm_position,
                width=W,
                height=H,
                font_size=wm_font_size,
                font_path=self.cfg.get("overlays.watermark.font", ""),
                save=False,
            )
            _cw, _ch = a.watermark_geometry[2], a.watermark_geometry[3]
            wm_name = (
                f"watermark_{wm_style}_{safe_text}_{wm_position}"
                f"_f{wm_font_size}_{logo_tag}_{W}x{H}_c{_cw}x{_ch}.png"
            )
            a.watermark_path = os.path.join(self.workdir, wm_name)
            if not os.path.isfile(a.watermark_path):
                self._prune_cache("watermark_", wm_style, wm_name)
                self.stage(f"rendering watermark ({wm_style})")
                a.watermark_geometry = watermark_mod.render_watermark(
                    a.watermark_path,
                    text=wm_text,
                    style=wm_style,
                    logo_path=wm_logo,
                    position=wm_position,
                    width=W,
                    height=H,
                    font_size=wm_font_size,
                    font_path=self.cfg.get("overlays.watermark.font", ""),
                )
            else:
                self.stage("watermark cached")

        # 4b. subscribe pill (static PNG, animated by the composer)
        if self.cfg.get("overlays.subscribe.enabled"):
            sub_text = self.cfg.get("overlays.subscribe.text", "SUBSCRIBE") or "SUBSCRIBE"
            sub_font_size = self.cfg.get("overlays.subscribe.font_size", 0)
            safe_sub = "".join(c if c.isalnum() or c in "-_." else "_" for c in sub_text)[:24]
            sub_name = f"subscribe_{safe_sub}_{W}x{H}_f{sub_font_size}.png"
            a.subscribe_path = os.path.join(self.workdir, sub_name)
            if not os.path.isfile(a.subscribe_path):
                self._prune_cache("subscribe_", "", sub_name)
                self.stage(f"rendering subscribe pill ({sub_text!r})")
                a.subscribe_size = subscribe_mod.render_subscribe(
                    a.subscribe_path,
                    text=sub_text,
                    width=W,
                    height=H,
                    font_size=sub_font_size,
                    font_path=self.cfg.get("overlays.subscribe.font", ""),
                )
            else:
                self.stage("subscribe cached")
                a.subscribe_size = subscribe_mod.subscribe_size(a.subscribe_path)

        # 5. card (thumbnail + title taken from the script's first line)
        if self.cfg.get("overlays.card.enabled"):
            thumb = str(self.cfg.get("overlays.card.thumbnail_path"))
            title = (self.cfg.get("overlays.card.title") or "").strip()
            if not title:
                derived = derive_title(script)
                title = derived or os.path.splitext(
                    self.cfg.get("output.filename", "video.mp4")
                )[0]
                if derived:
                    self.stage(f"card title from script: {title!r}")
            a.title = title
            card_opacity = self.cfg.get("overlays.card.opacity", 1.0)
            safe_title = (
                "".join(c if c.isalnum() or c in "-_." else "_" for c in title)[:40]
                or "notitle"
            )
            thumb_tag = os.path.splitext(os.path.basename(thumb))[0][:20]
            a.card_geometry = card_mod.render_card(
                os.path.join(self.workdir, "card_probe.png"),
                title=title,
                thumbnail_path=thumb,
                width=W,
                height=H,
                opacity=card_opacity,
                title_size=self.cfg.get("overlays.card.title_size", 0),
                font_path=self.cfg.get("overlays.card.font", ""),
                save=False,
            )
            _cw, _ch = a.card_geometry[2], a.card_geometry[3]
            card_name = (
                f"card_{safe_title}_{W}x{H}_o{card_opacity}_{thumb_tag}"
                f"_c{_cw}x{_ch}.png"
            )
            a.card_path = os.path.join(self.workdir, card_name)
            if not os.path.isfile(a.card_path):
                self._prune_cache("card", "", card_name)
                self.stage(f"rendering card (title={title[:40]!r})")
                a.card_geometry = card_mod.render_card(
                    a.card_path,
                    title=title,
                    thumbnail_path=thumb,
                    width=W,
                    height=H,
                    opacity=card_opacity,
                    title_size=self.cfg.get("overlays.card.title_size", 0),
                    font_path=self.cfg.get("overlays.card.font", ""),
                )
            else:
                self.stage("card cached")

        # 6. subtitles (srt -> align -> whisper -> estimate -> off)
        if self.cfg.get("subtitle.enabled"):
            source = self.cfg.get("subtitle.source", "auto")
            self.stage(f"resolving subtitles (source={source})")
            try:
                words_or_ass, mode, warn = resolve_subtitle(
                    source=source,
                    audio_path=a.narration_path,
                    script=script,
                    duration=a.duration,
                    language=self.cfg.get("subtitle.language", "id"),
                    model=self.cfg.get("subtitle.whisper_model", "small"),
                    on_progress=self.stage,
                    subs_path=subs_path or "",
                )
            except TimingError as exc:
                self.warn(f"subtitles disabled: {exc}")
                words_or_ass, mode, warn = [], "off", ""

            a.subtitle_mode = mode
            if warn:
                self.warn(warn)
            if mode == "off" or not words_or_ass:
                self.stage("subtitles off")
            elif mode == "ass":
                a.subtitle_path = str(words_or_ass)
                self.stage(f"subtitle file used as-is: {os.path.basename(a.subtitle_path)}")
            else:
                a.words = list(words_or_ass)
                ass_text = subtitle_mod.build_ass(
                    a.words,
                    style=self.cfg.get("subtitle.style", "karaoke"),
                    width=W,
                    height=H,
                    font_size=self.cfg.get("subtitle.font_size", 0),
                    max_chars=self.cfg.get("subtitle.max_chars", 34),
                    margin_v=self.cfg.get("subtitle.margin_v", 60),
                    position=self.cfg.get("subtitle.position", "bottom"),
                    font_path=self.cfg.get("subtitle.font", ""),
                )
                a.subtitle_path = os.path.join(self.workdir, "subtitle.ass")
                with open(a.subtitle_path, "w", encoding="utf-8") as fh:
                    fh.write(ass_text)
                self.stage(f"subtitles built from {mode}: {len(a.words)} words")

        # 7. compose
        self.stage(f"composing final video ({a.duration:.1f}s)")
        composer = Composer(self.ff)
        inputs = RenderInputs(
            footage=footage,
            narration=a.narration_path,
            particles=a.particles_path,
            watermark=a.watermark_path,
            card=a.card_path,
            subscribe=a.subscribe_path,
            subtitle_ass=a.subtitle_path,
            out_path=self._out_path(),
        )
        opts = RenderOpts(
            width=W,
            height=H,
            fps=FPS,
            motion=self.cfg.get("video.motion", "slow_drift"),
            motion_intensity=self.cfg.get("video.motion_intensity", 1.0),
            motion_scale=self.cfg.get("video.motion_scale", "bicubic"),
            watermark_position=self.cfg.get("overlays.watermark.position", "top-right"),
            watermark_opacity=self.cfg.get("overlays.watermark.opacity", 0.85),
            particles_opacity=self.cfg.get("overlays.particles.opacity", 1.0),
            particles_enabled=bool(self.cfg.get("overlays.particles.enabled", True)),
            watermark_enabled=bool(self.cfg.get("overlays.watermark.enabled", True)),
            subtitle_enabled=bool(a.subtitle_path),
            subtitle_font=self.cfg.get("subtitle.font", ""),
            encoder=self.cfg.get("output.encoder", "auto"),
            crf=self.cfg.get("output.crf", 20),
            preset=self.cfg.get("output.preset", "medium"),
            audio_bitrate=self.cfg.get("output.audio_bitrate", "192k"),
            video_bitrate=self.cfg.get("output.video_bitrate", "6M"),
            video_maxrate=self.cfg.get("output.video_maxrate", "8M"),
            video_bufsize=self.cfg.get("output.video_bufsize", "12M"),
            spectrum_enabled=bool(self.cfg.get("overlays.spectrum.enabled", False)),
            spectrum_style=self.cfg.get("overlays.spectrum.style", "cqt"),
            spectrum_position=self.cfg.get("overlays.spectrum.position", "bottom"),
            spectrum_height=self.cfg.get("overlays.spectrum.height", 0),
            spectrum_opacity=self.cfg.get("overlays.spectrum.opacity", 0.9),
            spectrum_palette=self.cfg.get("overlays.spectrum.palette", "white"),
            spectrum_resolution=self.cfg.get("overlays.spectrum.resolution", 1),
            card_enabled=bool(self.cfg.get("overlays.card.enabled", False)),
            subscribe_enabled=bool(self.cfg.get("overlays.subscribe.enabled", False)),
            subscribe_appear=self.cfg.get("overlays.subscribe.appear", 3.0),
            subscribe_sway_px=self.cfg.get("overlays.subscribe.sway_px", 6),
            subscribe_sway_period=self.cfg.get("overlays.subscribe.sway_period", 2.5),
            subscribe_gap=self.cfg.get("overlays.subscribe.gap", 28),
            subscribe_size=a.subscribe_size,
            watermark_geometry=a.watermark_geometry,
            card_geometry=a.card_geometry,
        )
        a.result = composer.render(inputs, opts, a.duration)
        a.meta_path = self._write_meta(script)
        self.stage(
            f"done: {a.result.path} {a.result.width}x{a.result.height} "
            f"{a.result.duration:.1f}s audio={a.result.has_audio} "
            f"subs={a.subtitle_mode or 'off'}"
        )
        return a

    # -- outputs -----------------------------------------------------------

    def _out_path(self) -> str:
        outdir = self.cfg.get("output.dir", "output")
        os.makedirs(outdir, exist_ok=True)
        return os.path.join(outdir, self.cfg.get("output.filename", "video.mp4"))

    def _write_meta(self, script: str) -> str:
        """Sidecar metadata for the upload form (no LLM involved)."""
        a = self.artifacts
        path = os.path.join(os.path.dirname(self._out_path()), "meta.txt")
        title = a.title or derive_title(script)
        body = [
            f"title: {title or '(no script uploaded)'}",
            f"duration: {a.duration:.1f}s",
            f"footage: {os.path.basename(a.footage)}",
            f"narration: {os.path.basename(a.audio_source)}",
            f"subtitle_mode: {a.subtitle_mode or 'off'}",
            "",
            "description:",
            (script[:1200].strip() if script else ""),
        ]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(body).rstrip() + "\n")
        return path

    def _prune_cache(self, prefix: str, style: str, current: str) -> None:
        """Delete stale cached assets of the same kind (Colab disk is small)."""
        try:
            for fname in os.listdir(self.workdir):
                if fname.startswith(f"{prefix}{style}_") and fname != current:
                    os.remove(os.path.join(self.workdir, fname))
        except OSError:
            pass


__all__ = ["Pipeline", "PipelineArtifacts", "derive_title"]
