"""Timing tests: SRT parsing, estimate, script/audio alignment, dispatch."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ytools import timing
from ytools.timing import Word, align_words, estimate_words, parse_srt, resolve_subtitle

SRT = """1
00:00:00,500 --> 00:00:02,000
Malam itu hujan

2
00:00:02,200 --> 00:00:04,000
turun tanpa henti.
"""


def _write(tmp_path, name, text):
    path = os.path.join(str(tmp_path), name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def test_parse_srt_monotonic(tmp_path):
    words = parse_srt(_write(tmp_path, "a.srt", SRT))
    assert [w.text for w in words] == ["Malam", "itu", "hujan", "turun", "tanpa", "henti."]
    assert words[0].start == 0.5
    for a, b in zip(words, words[1:]):
        assert a.end <= b.start + 1e-9
    assert words[-1].end <= 4.0


def test_estimate_fills_duration():
    words = estimate_words("satu dua tiga empat lima", 10.0)
    assert len(words) == 5
    assert words[0].start == 0.0
    assert abs(words[-1].end - 10.0) < 1e-6


def test_align_keeps_script_spelling(monkeypatch):
    # ASR mangles the proper noun and the number; the script must win.
    fake = [
        Word("malam", 0.2, 0.5), Word("itu", 0.5, 0.7),
        Word("hujan", 0.7, 1.1), Word("turun", 1.1, 1.4),
        Word("tanpa", 1.4, 1.7), Word("henti", 1.7, 2.0),
    ]
    monkeypatch.setattr(timing, "whisper_words", lambda *a, **k: fake)
    words, ratio = align_words("Malam itu hujan turun tanpa henti.", "/dev/null", duration=2.0)
    assert ratio > 0.9
    assert [w.text for w in words] == ["Malam", "itu", "hujan", "turun", "tanpa", "henti."]
    assert words[0].start == 0.2
    assert words[-1].end >= 1.9


def test_align_interpolates_missing_words(monkeypatch):
    fake = [Word("malam", 0.2, 0.4), Word("henti", 2.0, 2.4)]
    monkeypatch.setattr(timing, "whisper_words", lambda *a, **k: fake)
    words, _ = align_words("Malam itu hujan henti", "/dev/null", duration=2.4)
    assert [w.text for w in words] == ["Malam", "itu", "hujan", "henti"]
    for a, b in zip(words, words[1:]):
        assert a.end <= b.start + 1e-6


def test_resolve_off_and_srt_missing(tmp_path):
    assert resolve_subtitle("off", "x", "", 0.0) == ([], "off", "")
    words, mode, warn = resolve_subtitle("srt", "x", "", 0.0, subs_path="")
    assert (words, mode) == ([], "off")
    assert "no .srt" in warn


def test_resolve_auto_degrades_without_whisper(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise timing.TimingError("faster-whisper not installed")

    monkeypatch.setattr(timing, "whisper_words", boom)
    words, mode, warn = resolve_subtitle(
        "auto", "missing.wav", "teks cerita", 5.0, subs_path=""
    )
    assert (words, mode) == ([], "off")
    assert "faster-whisper" in warn or warn
