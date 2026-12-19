"""Config loading/validation with defaults (manual narration edition)."""

from __future__ import annotations

import copy
import os
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "audio": {
        "volume": 1.0,          # 0..4 gain applied while normalising the upload
    },
    "subtitle": {
        "enabled": True,
        "source": "auto",         # auto | srt | align | whisper | estimate | off
        "style": "karaoke",       # karaoke | simple
        "font": "",               # path to .ttf; "" = autodetect
        "font_size": 0,           # 0 = autoscale from height
        "position": "bottom",     # bottom | center | top
        "max_chars": 34,          # wrap width
        "margin_v": 60,
        "language": "id",         # hint for whisper
        "whisper_model": "small",  # tiny | base | small | medium | large-v3
    },
    "video": {
        "width": 1280,
        "height": 720,
        "fps": 30,
        "motion": "slow_drift",      # none | slow_drift | slow_zoom
        "motion_intensity": 1.0,     # 0..3 multiplier
        "motion_scale": "bicubic",   # bicubic | lanczos | fast_bilinear
    },
    "overlays": {
        "watermark": {
            "enabled": True,
            "text": "@YtoolsChannel",
            "style": "badge",        # badge | plain | logo
            "logo_path": None,       # PNG with alpha, used when style=logo
            "position": "top-right", # top-left|top-right|bottom-left|bottom-right|center
            "opacity": 0.85,
            "font_size": 0,          # 0 = autoscale from height
        },
        "particles": {
            "enabled": True,
            "style": "dust",         # dust|snow|sparkle|fireflies|embers|fog
            "density": 120,          # jumlah titik per frame
            "size": 1.0,             # ukuran titik multiplier
            "loop_seconds": 8.0,
            "opacity": 1.0,
        },
        "spectrum": {
            "enabled": False,
            "style": "cqt",          # cqt | spectrum | waves | vectorscope
            "position": "bottom",    # bottom | center
            "height": 0,             # 0 = auto (20% of video height)
            "opacity": 0.9,
            "palette": "white",      # white | green | amber | cyan
            "resolution": 1,         # 1 = full; 2 = render at half-res
        },
        "card": {
            "enabled": False,
            "title": "",             # empty + script uploaded = first words of script
            "thumbnail_path": None,  # required when enabled
            "opacity": 1.0,
            "title_size": 0,         # 0 = auto
        },
        "subscribe": {
            "enabled": False,
            "text": "SUBSCRIBE",
            "appear": 3.0,
            "sway_px": 6,
            "sway_period": 2.5,
            "gap": 28,
            "font_size": 0,
        },
    },
    "output": {
        "dir": "output",
        "filename": "video.mp4",
        "encoder": "auto",           # auto | nvenc | x264
        "crf": 20,
        "preset": "medium",
        "audio_bitrate": "192k",
        "video_bitrate": "6M",       # target video bitrate; ~135MB per 3 min
        "video_maxrate": "8M",
        "video_bufsize": "12M",
    },
}

# Sections that only existed in the LLM/TTS edition: kept in an old config file
# they are ignored with a note instead of aborting the run.
LEGACY_SECTIONS = ("story", "tts")

_SUBTITLE_SOURCES = {"auto", "srt", "align", "whisper", "estimate", "off"}
_WHISPER_MODELS = {"tiny", "base", "small", "medium", "large-v3"}


def _deep_merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


class Config:
    def __init__(self, data: dict | None = None):
        self.notes: list[str] = []
        self.data = copy.deepcopy(DEFAULTS)
        if data:
            for key in LEGACY_SECTIONS:
                if key in data:
                    self.notes.append(
                        f"config section '{key}' is from the LLM/TTS edition and is ignored"
                    )
                    data = {k: v for k, v in data.items() if k != key}
            _deep_merge(self.data, data)

    @classmethod
    def from_file(cls, path: str) -> "Config":
        with open(path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"{path} is not a YAML mapping")
        return cls(raw)

    def merge_file(self, path: str) -> "Config":
        """Deep-merge another YAML file on top of the current values.

        Used by the notebook: the form dict is the base, the optional advanced
        YAML overrides it (CLI flags would override both).
        """
        with open(path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"{path} is not a YAML mapping")
        for key in LEGACY_SECTIONS:
            if key in raw:
                self.notes.append(
                    f"config section '{key}' is from the LLM/TTS edition and is ignored"
                )
                raw = {k: v for k, v in raw.items() if k != key}
        _deep_merge(self.data, raw)
        return self

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        node = self.data
        parts = dotted.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def validate(self) -> list[str]:
        problems: list[str] = []

        if self.get("subtitle.source") not in _SUBTITLE_SOURCES:
            problems.append(
                "subtitle.source must be " + "|".join(sorted(_SUBTITLE_SOURCES))
            )
        if self.get("subtitle.style") not in {"karaoke", "simple"}:
            problems.append("subtitle.style must be karaoke|simple")
        if self.get("subtitle.position") not in {"bottom", "center", "top"}:
            problems.append("subtitle.position must be bottom|center|top")
        if self.get("subtitle.language") not in {"id", "en", "auto"}:
            problems.append("subtitle.language must be id|en|auto")
        if self.get("subtitle.whisper_model") not in _WHISPER_MODELS:
            problems.append(
                "subtitle.whisper_model must be " + "|".join(sorted(_WHISPER_MODELS))
            )
        av = self.get("audio.volume")
        if not isinstance(av, (int, float)) or not 0 <= float(av) <= 4:
            problems.append(f"audio.volume={av} must be a number in 0..4")

        w, h = self.get("video.width"), self.get("video.height")
        if not (128 <= w <= 7680) or not (128 <= h <= 4320):
            problems.append(f"implausible video size {w}x{h}")
        if self.get("video.fps") not in (24, 25, 30, 48, 50, 60):
            problems.append(f"video.fps={self.get('video.fps')} unusual (24/30/60 typical)")
        mi = self.get("video.motion_intensity")
        if not isinstance(mi, (int, float)) or not (0 <= float(mi) <= 3):
            problems.append(f"video.motion_intensity={mi} must be a number in 0..3")
        if self.get("video.motion") not in {"none", "slow_drift", "slow_zoom"}:
            problems.append("video.motion must be none|slow_drift|slow_zoom")
        if self.get("video.motion_scale") not in {"bicubic", "lanczos", "fast_bilinear"}:
            problems.append("video.motion_scale must be bicubic|lanczos|fast_bilinear")

        if self.get("overlays.watermark.style") not in {"badge", "plain", "logo"}:
            problems.append("overlays.watermark.style must be badge|plain|logo")
        if self.get("overlays.watermark.style") == "logo" and not self.get(
            "overlays.watermark.logo_path"
        ):
            problems.append(
                "overlays.watermark.style=logo needs overlays.watermark.logo_path"
            )
        if self.get("overlays.particles.style") not in {
            "dust", "snow", "sparkle", "fireflies", "embers", "fog",
        }:
            problems.append("overlays.particles.style unknown")

        if self.get("overlays.spectrum.enabled"):
            if self.get("overlays.spectrum.style") not in {
                "cqt", "spectrum", "waves", "vectorscope",
            }:
                problems.append(
                    "overlays.spectrum.style must be cqt|spectrum|waves|vectorscope"
                )
            if self.get("overlays.spectrum.position") not in {"bottom", "center"}:
                problems.append("overlays.spectrum.position must be bottom|center")
            if self.get("overlays.spectrum.palette") not in {
                "white", "green", "amber", "cyan",
            }:
                problems.append("overlays.spectrum.palette must be white|green|amber|cyan")
            sr = self.get("overlays.spectrum.resolution", 1)
            if not isinstance(sr, (int, float)) or not 1 <= float(sr) <= 4:
                problems.append(f"overlays.spectrum.resolution={sr} must be a number 1-4")

        if self.get("overlays.subscribe.enabled"):
            sub_text = self.get("overlays.subscribe.text", "")
            if not isinstance(sub_text, str) or not sub_text.strip():
                problems.append("overlays.subscribe.text must be a non-empty string")
            ap = self.get("overlays.subscribe.appear", 3.0)
            if not isinstance(ap, (int, float)) or float(ap) < 0:
                problems.append(f"overlays.subscribe.appear={ap} must be a number >= 0")
            sp = self.get("overlays.subscribe.sway_period", 2.5)
            if not isinstance(sp, (int, float)) or float(sp) <= 0:
                problems.append(f"overlays.subscribe.sway_period={sp} must be > 0")
            sw = self.get("overlays.subscribe.sway_px", 6)
            if not isinstance(sw, (int, float)) or float(sw) < 0:
                problems.append(f"overlays.subscribe.sway_px={sw} must be >= 0")

        if self.get("overlays.card.enabled") and not self.get("overlays.card.thumbnail_path"):
            problems.append(
                "overlays.card.enabled needs overlays.card.thumbnail_path"
            )

        fn = self.get("output.filename") or ""
        if not fn or os.path.basename(fn) != fn:
            problems.append("output.filename must be a plain filename (no directories)")
        if self.get("output.encoder") not in {"auto", "nvenc", "x264"}:
            problems.append("output.encoder must be auto|nvenc|x264")
        return problems

    def __repr__(self) -> str:  # pragma: no cover
        return f"Config({self.data!r})"


def example_config_yaml() -> str:
    header = (
        "# Ytools-Story (manual edition)\n"
        "# Story text and narration audio are supplied by you: no LLM, no TTS.\n"
        "# Every value is optional; omitted keys fall back to the defaults.\n\n"
    )
    return header + yaml.safe_dump(DEFAULTS, sort_keys=False, allow_unicode=True)
