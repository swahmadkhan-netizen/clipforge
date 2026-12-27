"""Beautiful burned-in captions via ASS subtitles.

Style: huge bold white, thick black outline, active word in yellow,
3–5 words per block, centre-lower safe zone (above YouTube UI).
Transcript source: manual text, or optional Whisper hook command
(env CLIPFORGE_WHISPER_CMD, receives {input} {output} placeholders).
"""
from __future__ import annotations
import os, shlex
from .subproc import run_hidden


def _ts(seconds: float) -> str:
    h = int(seconds // 3600); m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def blocks_from_text(text: str, duration: float, words_per_block: int = 4):
    words = text.split()
    if not words:
        return []
    blocks = [words[i:i + words_per_block] for i in range(0, len(words), words_per_block)]
    per = duration / len(blocks)
    return [(i * per, (i + 1) * per, b) for i, b in enumerate(blocks)]


def build_ass(text: str, duration: float, words_per_block: int = 4,
              width: int = 1080, height: int = 1920) -> str:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Clip,Arial Black,92,&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,10,2,2,60,60,{int(height*0.30)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for start, end, words in blocks_from_text(text, duration, max(1, int(words_per_block or 4))):
        # karaoke sweep: each word lights yellow in turn
        per_word = max(1, int((end - start) * 100 / len(words)))
        karaoke = "".join(r"{\k%d}%s " % (per_word, w.upper()) for w in words).strip()
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Clip,,0,0,0,,{karaoke}")
    return header + "\n".join(lines) + "\n"


def transcribe(video_path: str, workdir: str) -> str | None:
    """Optional Whisper hook. Returns transcript text or None."""
    cmd = os.environ.get("CLIPFORGE_WHISPER_CMD", "").strip()
    if not cmd:
        return None
    out = os.path.join(workdir, "transcript.txt")
    full = cmd.replace("{input}", shlex.quote(video_path)).replace("{output}", shlex.quote(out))
    run_hidden(full, shell=True, check=True, timeout=3600)
    with open(out, encoding="utf-8", errors="ignore") as f:
        return f.read().strip()
