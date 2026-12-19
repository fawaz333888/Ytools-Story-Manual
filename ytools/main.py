"""Ytools-Story CLI (manual edition)."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import Config, example_config_yaml
from .media import probe_audio
from .pipeline import Pipeline
from .render.ffutil import FFmpegNotFound, FFRunner


def cmd_init(args: argparse.Namespace) -> int:
    import os

    path = args.config or "ytools_config.yaml"
    if os.path.exists(path) and not args.force:
        print(f"{path} already exists (use --force to overwrite)")
        return 1
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(example_config_yaml())
    print(f"wrote example config to {path}")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    ff = FFRunner()
    print("ffmpeg:", ff.version())
    print("nvenc :", ff.supports_nvenc())
    for label, path in (("footage", args.footage), ("audio", args.audio)):
        if not path:
            continue
        try:
            if label == "audio":
                info = probe_audio(ff, path)
                print(f"{label}: {info.duration:.2f}s {info.codec} "
                      f"{info.sample_rate}Hz {info.channels}ch")
            else:
                info = ff.probe(path)
                print(f"{label}: {info['width']}x{info['height']} "
                      f"{info['fps']:.3f}fps {info['duration']:.2f}s "
                      f"audio={info['has_audio']}")
        except Exception as exc:  # noqa: BLE001 - CLI reports, never crashes
            print(f"{label}: ERROR {exc}")
            return 2
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    problems = cfg.validate()
    for note in cfg.notes:
        print(f"[config] {note}")
    if problems and not args.allow_problems:
        print("config problems:")
        for p in problems:
            print("  -", p)
        print("fix config or pass --allow-problems")
        return 2

    import os

    for label, path in (("footage", args.footage), ("audio", args.audio),
                        ("script", args.script), ("subs", args.subs)):
        if path and not os.path.isfile(path):
            print(f"{label} not found: {path}")
            return 2

    workdir = args.workdir or os.path.join("ytools_work", "run")
    os.makedirs(workdir, exist_ok=True)

    try:
        ff = FFRunner()
        print(f"ffmpeg: {ff.version()}")
        if ff.supports_nvenc():
            print("encoder: h264_nvenc available (GPU)")
    except FFmpegNotFound as exc:
        print(str(exc))
        return 3

    pipe = Pipeline(workdir, cfg, ff=ff)
    try:
        art = pipe.run(
            footage=args.footage,
            audio=args.audio,
            script_path=args.script,
            subs_path=args.subs,
        )
    except Exception as exc:  # noqa: BLE001 - CLI surfaces the raw error
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 4

    r = art.result
    print()
    print("=== result ===")
    if r:
        print(f"file      : {r.path}")
        print(f"video     : {r.width}x{r.height} {r.duration:.1f}s audio={r.has_audio}")
    print(f"audio src : {art.audio_source} ({art.duration:.1f}s)")
    print(f"subtitles : {art.subtitle_mode or 'off'}")
    if art.words:
        print(f"words     : {len(art.words)}")
    if art.meta_path:
        print(f"meta      : {art.meta_path}")
    for w in art.warnings:
        print(f"warn      : {w}")
    return 0


def _load_config(args: argparse.Namespace) -> Config:
    import os

    cfg = Config()
    if args.config and os.path.isfile(args.config):
        cfg = Config.from_file(args.config)
    if args.style:
        cfg.set("overlays.particles.style", args.style)
    if args.encoder:
        cfg.set("output.encoder", args.encoder)
    if args.subtitle_source:
        cfg.set("subtitle.source", args.subtitle_source)
    if args.width:
        cfg.set("video.width", args.width)
    if args.height:
        cfg.set("video.height", args.height)
    if args.fps:
        cfg.set("video.fps", args.fps)
    if args.filename:
        cfg.set("output.filename", args.filename)
    if args.no_subtitles:
        cfg.set("subtitle.enabled", False)
    return cfg


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ytools",
        description="Faceless video assembly from your own footage + narration",
    )
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="write example config")
    p_init.add_argument("--config", default="ytools_config.yaml")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_probe = sub.add_parser("probe", help="inspect footage/audio without rendering")
    p_probe.add_argument("--footage")
    p_probe.add_argument("--audio")
    p_probe.set_defaults(func=cmd_probe)

    p_run = sub.add_parser("run", help="assemble a video")
    p_run.add_argument("--footage", required=True, help="background footage video")
    p_run.add_argument("--audio", required=True, help="narration audio (mp3/m4a/wav/...)")
    p_run.add_argument("--script", help="optional script .txt (subtitles + card title)")
    p_run.add_argument("--subs", help="optional .srt/.ass subtitle file")
    p_run.add_argument("--config", default="ytools_config.yaml")
    p_run.add_argument("--workdir", default=None)
    p_run.add_argument("--style", default=None, help="particle style")
    p_run.add_argument("--encoder", choices=["auto", "nvenc", "x264"], default=None)
    p_run.add_argument(
        "--subtitle-source",
        choices=["auto", "srt", "align", "whisper", "estimate", "off"],
        default=None,
    )
    p_run.add_argument("--width", type=int, default=None)
    p_run.add_argument("--height", type=int, default=None)
    p_run.add_argument("--fps", type=int, default=None)
    p_run.add_argument("--filename", default=None)
    p_run.add_argument("--no-subtitles", action="store_true")
    p_run.add_argument("--allow-problems", action="store_true")
    p_run.set_defaults(func=cmd_run)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
