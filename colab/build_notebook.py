"""Generate the Colab notebook JSON from the cells defined here.

Run:  python colab/build_notebook.py
Writes colab/Ytools-Story.ipynb. Every code cell is compile-checked (IPython
magics and shell lines stripped first) so a broken notebook is never shipped.
"""

from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "Ytools-Story.ipynb")

INTRO = """# Ytools-Story — Manual Edition

Assemble a faceless YouTube video from **your own** footage + narration audio.
No LLM story generation, no TTS: you upload the audio, the pipeline burns the
overlays and encodes the final MP4.

**Urutan:** jalankan cell 1 → 7 dari atas ke bawah.
Output: `/content/drive/MyDrive/ytools/<tanggal>/video.mp4` + `meta.txt`.
"""

CELL_INSTALL = '''# 1. Clone repo + install dependencies
import os, sys, subprocess, pathlib

REPO = "https://github.com/fawaz333888/Ytools-Story-Manual.git"
ROOT = pathlib.Path("/content/Ytools-Story-Manual")

if ROOT.exists():
    r = subprocess.run(["git", "-C", str(ROOT), "pull", "--ff-only"],
                       capture_output=True, text=True)
else:
    r = subprocess.run(["git", "clone", "--depth", "1", REPO, str(ROOT)],
                       capture_output=True, text=True)
print((r.stdout or r.stderr).strip()[-400:])

os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
                   capture_output=True, text=True)
print("pip:", (r.stdout or r.stderr).strip()[-300:] or "ok")
print("repo ready:", ROOT)
'''

CELL_ENV = '''# 2. ffmpeg + NVENC detection
import os, shutil, subprocess

ff = shutil.which("ffmpeg")
if not ff:
    subprocess.run("apt-get -qq update && apt-get -qq install -y ffmpeg", shell=True)
    ff = shutil.which("ffmpeg")
assert ff, "ffmpeg tidak terpasang"

encoders = subprocess.run([ff, "-hide_banner", "-encoders"],
                          capture_output=True, text=True).stdout
nvenc = "h264_nvenc" in encoders
os.environ["YTOOLS_FFMPEG"] = ff
print("ffmpeg :", ff)
print("nvenc  :", nvenc, "(False = encode CPU x264, ~3-5x lebih lambat)")
'''

CELL_DRIVE = '''# 3. Mount Google Drive (untuk simpan hasil di cell 7)
DRIVE_ROOT = None
try:
    from google.colab import drive
    drive.mount("/content/drive")
    DRIVE_ROOT = "/content/drive/MyDrive"
    print("Drive mounted:", DRIVE_ROOT)
except Exception as exc:
    print("Drive tidak tersedia, hasil tetap ada di /content:", exc)
'''

CELL_CONFIG = '''# 4. Konfigurasi (semua nilai masuk ke config pipeline)
#@markdown ### Narasi & subtitle
audio_volume = 1.0 #@param {type:"slider", min:0.0, max:2.0, step:0.05}
subtitle_source = "auto" #@param ["auto", "srt", "align", "whisper", "estimate", "off"]
subtitle_style = "karaoke" #@param ["karaoke", "simple"]
narrative_language = "id" #@param ["id", "en"]
whisper_model = "small" #@param ["tiny", "base", "small", "medium", "large-v3"]
#@markdown ### Video
width = 1280 #@param {type:"integer"}
height = 720 #@param {type:"integer"}
fps = "30" #@param ["24", "25", "30", "48", "50", "60"]
motion = "slow_drift" #@param ["none", "slow_drift", "slow_zoom"]
motion_intensity = 1.0 #@param {type:"slider", min:0.0, max:3.0, step:0.1}
#@markdown ### Overlay
wm_enabled = True #@param {type:"boolean"}
wm_text = "@YtoolsChannel" #@param {type:"string"}
wm_style = "badge" #@param ["badge", "plain", "logo"]
wm_position = "top-right" #@param ["top-left", "top-right", "bottom-left", "bottom-right", "center"]
particles_enabled = True #@param {type:"boolean"}
particles_style = "dust" #@param ["dust", "snow", "sparkle", "fireflies", "embers", "fog"]
particles_density = 120 #@param {type:"integer"}
card_enabled = False #@param {type:"boolean"}
subscribe_enabled = False #@param {type:"boolean"}
#@markdown ### Output
filename = "video.mp4" #@param {type:"string"}
encoder = "auto" #@param ["auto", "nvenc", "x264"]
crf = 20 #@param {type:"integer"}
#@markdown ### Lanjutan (opsional): path YAML untuk spectrum/card/subscribe detail
advanced_config = "" #@param {type:"string"}

CFG = {
    "audio": {"volume": float(audio_volume)},
    "subtitle": {
        "source": subtitle_source,
        "style": subtitle_style,
        "language": narrative_language,
        "whisper_model": whisper_model,
    },
    "video": {
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "motion": motion,
        "motion_intensity": float(motion_intensity),
    },
    "overlays": {
        "watermark": {"enabled": wm_enabled, "text": wm_text,
                      "style": wm_style, "position": wm_position},
        "particles": {"enabled": particles_enabled, "style": particles_style,
                      "density": int(particles_density)},
        "card": {"enabled": card_enabled},
        "subscribe": {"enabled": subscribe_enabled},
    },
    "output": {"filename": filename, "encoder": encoder, "crf": int(crf)},
}
print("config:", CFG)
'''

CELL_UPLOAD = '''# 5. Upload aset (footage & audio wajib; teks & srt opsional)
import shutil
from pathlib import Path

WORK = Path("/content/run"); WORK.mkdir(parents=True, exist_ok=True)

try:
    from google.colab import files as colab_files
except Exception:
    colab_files = None


def ask(label, exts, optional=False):
    print(f"\\n>>> {label}" + ("  (boleh dilewati)" if optional else "  [WAJIB]"))
    if colab_files is None:
        path = input(f"path lokal untuk {label}: ").strip()
        return path if path else ""
    up = colab_files.upload()
    if not up:
        if optional:
            print("dilewati")
            return ""
        raise RuntimeError(f"{label} wajib diupload")
    name = next(iter(up))
    if exts and not name.lower().endswith(exts):
        raise ValueError(f"{name}: format harus salah satu dari {exts}")
    dst = WORK / name
    if dst.exists():
        dst.unlink()
    shutil.move(name, dst)
    print("saved:", dst)
    return str(dst)


FOOTAGE = ask("footage (mp4/mov/webm)", (".mp4", ".mov", ".webm", ".mkv"))
AUDIO = ask("audio narasi (mp3/m4a/wav/opus/aac)", (".mp3", ".m4a", ".wav", ".opus", ".aac", ".flac", ".ogg"))
SCRIPT = ask("teks cerita .txt", (".txt",), optional=True)
SUBS = ask("subtitle .srt / .ass", (".srt", ".ass"), optional=True)

LOGO = ""
if wm_enabled and wm_style == "logo":
    LOGO = ask("logo watermark .png (style=logo)", (".png",))

THUMB = ""
if card_enabled:
    THUMB = ask("thumbnail card .jpg/.png", (".jpg", ".jpeg", ".png", ".webp"))

print("\\nfootage :", FOOTAGE)
print("audio   :", AUDIO)
print("script  :", SCRIPT or "-")
print("subs    :", SUBS or "-")
print("logo    :", LOGO or "-")
print("thumb   :", THUMB or "-")
'''

CELL_RUN = '''# 6. Probe + render
import os, json, subprocess
from ytools.config import Config
from ytools.media import probe_audio
from ytools.pipeline import Pipeline
from ytools.render.ffutil import FFRunner

assert FOOTAGE and AUDIO, "jalankan cell 5 dulu (footage + audio)"

cfg = Config(CFG)
if LOGO:
    cfg.set("overlays.watermark.style", "logo")
    cfg.set("overlays.watermark.logo_path", LOGO)
if THUMB:
    cfg.set("overlays.card.enabled", True)
    cfg.set("overlays.card.thumbnail_path", THUMB)
if advanced_config:
    cfg.merge_file(advanced_config)

for note in cfg.notes:
    print("[config]", note)
problems = cfg.validate()
if problems:
    for p in problems:
        print("[config] PROBLEM", p)
    raise SystemExit("config belum valid, perbaiki cell 4 / YAML dulu")

ff = FFRunner()
print("ffmpeg:", ff.version())

vid = ff.probe(FOOTAGE)
aud = probe_audio(ff, AUDIO)
print(f"footage: {vid['width']}x{vid['height']} {vid['fps']:.2f}fps {vid['duration']:.1f}s")
print(f"audio  : {aud.duration:.1f}s {aud.codec} {aud.sample_rate}Hz {aud.channels}ch")
if vid["width"] < cfg.get("video.width"):
    print("WARN footage lebih kecil dari output, akan di-upscale")

pipe = Pipeline(str(WORK / "work"), cfg, ff=ff)
art = pipe.run(footage=FOOTAGE, audio=AUDIO, script_path=SCRIPT or None,
               subs_path=SUBS or None)

r = art.result
size_mb = os.path.getsize(r.path) / 1e6 if r and os.path.exists(r.path) else 0
print("\\n=== HASIL ===")
print(f"file      : {r.path}")
print(f"video     : {r.width}x{r.height} {r.duration:.1f}s audio={r.has_audio}")
print(f"size      : {size_mb:.1f} MB")
print(f"subtitles : {art.subtitle_mode or 'off'} ({len(art.words)} words)")
print(f"meta      : {art.meta_path}")
for w in art.warnings:
    print("warn      :", w)

VIDEO_PATH = r.path
'''

CELL_SAVE = '''# 7. Simpan ke Drive
import os, shutil, datetime

assert VIDEO_PATH and os.path.exists(VIDEO_PATH), "render belum jalan (cell 6)"

if DRIVE_ROOT:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    dest = os.path.join(DRIVE_ROOT, "ytools", stamp)
    os.makedirs(dest, exist_ok=True)
    for src in (VIDEO_PATH, os.path.join(os.path.dirname(VIDEO_PATH), "meta.txt")):
        if os.path.exists(src):
            shutil.copy2(src, dest)
            print(f"tercopy: {src} -> {dest}")
    print("\\nselesai:", dest)
else:
    print("Drive tidak dimount; file ada di:", VIDEO_PATH)
'''


def _lines(text: str) -> list[str]:
    return [ln + "\n" for ln in text.split("\n")[:-1]] + [text.split("\n")[-1]]


def _cell(kind: str, text: str) -> dict:
    if kind == "markdown":
        return {"cell_type": "markdown", "metadata": {}, "source": _lines(text)}
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {"id": None},
        "outputs": [],
        "source": _lines(text),
    }


def build() -> dict:
    cells = [
        _cell("markdown", INTRO),
        _cell("code", CELL_INSTALL),
        _cell("code", CELL_ENV),
        _cell("code", CELL_DRIVE),
        _cell("code", CELL_CONFIG),
        _cell("code", CELL_UPLOAD),
        _cell("code", CELL_RUN),
        _cell("code", CELL_SAVE),
    ]
    for i, c in enumerate(cells):
        if c["cell_type"] == "code":
            c["metadata"]["id"] = f"cell-{i}"
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.10"},
            "accelerator": "GPU",
            "colab": {"provenance": []},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }


def validate(nb: dict) -> int:
    bad = 0
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] != "code":
            continue
        src = "".join(cell["source"])
        body = "\n".join(
            ln for ln in src.split("\n")
            if not ln.lstrip().startswith(("!", "%", "#@"))
        )
        try:
            compile(body, f"cell{i}", "exec")
        except SyntaxError as exc:
            bad += 1
            print(f"SYNTAX ERROR in cell {i}: {exc}")
    return bad


if __name__ == "__main__":
    nb = build()
    if validate(nb):
        raise SystemExit("notebook not written: fix the cells above")
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(nb, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print(f"wrote {OUT} ({len(nb['cells'])} cells)")
