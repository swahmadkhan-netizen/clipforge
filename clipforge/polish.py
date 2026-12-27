"""Auto-polish: SFX, music bed with ducking, zoom punch-ins, hook text.

All audio is synthesised locally in code (original, no copyrighted music
or samples): a chord-pad/arpeggio bed, whoosh, ding, pop and riser SFX.
Music ducks under the voice via sidechain compression, so speech stays
clear. Zoom is a smooth periodic punch-in; hook text shows for 2.5s.
"""
from __future__ import annotations
import math, os, random, struct, wave
from .subproc import run_hidden

RATE = 44100


def _write_wav(path: str, samples: list[float]):
    peak = max((abs(s) for s in samples), default=1) or 1
    scale = 0.9 / peak if peak > 0.9 else 1.0
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(struct.pack(
            f"<{len(samples)}h",
            *[int(max(-1, min(1, s * scale)) * 32767) for s in samples]))


def synth_music(duration: float, path: str):
    """Original upbeat bed: Am–F–C–G pads + soft arpeggio, 120 BPM feel."""
    chords = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63),
              (261.63, 329.63, 392.0), (196.0, 246.94, 293.66)]
    n = int(duration * RATE)
    out = [0.0] * n
    bar = 2.0  # seconds per chord
    for i in range(n):
        t = i / RATE
        chord = chords[int(t // bar) % 4]
        fade = min(1.0, t / 0.5, max(0.0, (duration - t) / 0.8))
        pad = sum(math.sin(2 * math.pi * f * t) for f in chord) / 3
        arp_note = chord[int(t * 4) % 3] * 2
        arp_env = math.exp(-((t * 4) % 1) * 6)
        arp = math.sin(2 * math.pi * arp_note * t) * arp_env
        bass = math.sin(2 * math.pi * chord[0] / 2 * t)
        out[i] = (pad * 0.35 + arp * 0.30 + bass * 0.25) * fade
    _write_wav(path, out)
    return path


def synth_sfx(kind: str, path: str):
    rng = random.Random(42)
    if kind == "whoosh":
        dur, out = 0.6, []
        prev = 0.0
        for i in range(int(dur * RATE)):
            t = i / RATE
            env = math.sin(math.pi * t / dur) ** 2
            noise = rng.uniform(-1, 1)
            prev = prev * 0.7 + noise * 0.3  # smoothed noise sweep feel
            out.append(prev * env * 1.4)
    elif kind == "ding":
        dur = 0.9
        out = [(math.sin(2 * math.pi * 1568 * i / RATE)
                + 0.5 * math.sin(2 * math.pi * 2093 * i / RATE))
               * math.exp(-i / RATE * 6) for i in range(int(dur * RATE))]
    elif kind == "pop":
        dur = 0.18
        out = [math.sin(2 * math.pi * (600 - 350 * i / RATE / dur) * i / RATE)
               * math.exp(-i / RATE * 30) for i in range(int(dur * RATE))]
    elif kind == "riser":
        dur = 1.2
        out = []
        for i in range(int(dur * RATE)):
            t = i / RATE
            freq = 300 + 900 * (t / dur) ** 2
            out.append(math.sin(2 * math.pi * freq * t) * (t / dur) * 0.6)
    else:
        raise ValueError(f"unknown sfx {kind}")
    _write_wav(path, out)
    return path


def sfx_plan(duration: float) -> list[tuple[str, float]]:
    """Where SFX land: hook whoosh, mid pop, pre-payoff riser, end ding."""
    plan = [("whoosh", 0.0)]
    if duration > 12:
        plan.append(("pop", round(duration * 0.45, 2)))
    if duration > 18:
        plan.append(("riser", round(max(0, duration - 6), 2)))
    plan.append(("ding", round(max(0, duration - 1.2), 2)))
    return plan


def polish(video_in: str, video_out: str, workdir: str, duration: float,
           hook_text: str = "", sfx: bool = True, music: bool = True,
           zoom: bool = True, music_volume: float = 0.16) -> dict:
    """One ffmpeg pass: zoom + hook text + ducked music + SFX + loudnorm."""
    os.makedirs(workdir, exist_ok=True)
    inputs = ["-i", video_in]
    plan = sfx_plan(duration) if sfx else []
    if music:
        music_path = synth_music(duration, os.path.join(workdir, "music.wav"))
        inputs += ["-i", music_path]
    sfx_paths = []
    for kind, _at in plan:
        p = os.path.join(workdir, f"sfx-{kind}.wav")
        if not os.path.isfile(p):
            synth_sfx(kind, p)
        sfx_paths.append(p)
        inputs += ["-i", p]

    # video: periodic punch-in zoom + hook text (first 2.5s, top safe zone)
    vf = []
    if zoom:
        vf.append("scale=w='1080*(1.10+0.06*sin(t*1.57))':h='1920*(1.10+0.06*sin(t*1.57))':eval=frame")
        vf.append("crop=1080:1920")
    text = (hook_text or "").replace("'", "").replace(":", " ").strip()
    if text:
        vf.append("drawtext=text='" + text.upper()[:42] + "':fontsize=76:"
                  "fontcolor=white:borderw=8:bordercolor=black:"
                  "box=1:boxcolor=black@0.45:boxborderw=18:"
                  "x=(w-text_w)/2:y=170:enable='between(t,0,2.5)'")
    vf.append("format=yuv420p")

    # audio graph
    idx = 1
    parts, mix_labels = [], ["[voice]"]
    parts.append("[0:a]aresample=44100,asplit=2[voice][sc]")
    if music:
        parts.append(f"[{idx}:a]volume={music_volume}[musraw]")
        parts.append("[musraw][sc]sidechaincompress=threshold=0.02:ratio=8:"
                     "attack=20:release=300[music]")
        mix_labels.append("[music]")
        idx += 1
    for (kind, at), _p in zip(plan, sfx_paths):
        delay = int(at * 1000)
        parts.append(f"[{idx}:a]volume=0.5,adelay={delay}|{delay}[sfx{idx}]")
        mix_labels.append(f"[sfx{idx}]")
        idx += 1
    parts.append("".join(mix_labels) +
                 f"amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
                 "loudnorm=I=-14:TP=-1.5:LRA=11[aout]")

    cmd = (["ffmpeg", "-y", "-v", "error"] + inputs +
           ["-filter_complex", ";".join(parts),
            "-vf", ",".join(vf),
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
            "-c:a", "aac", "-b:a", "160k", "-t", str(duration), video_out])
    r = run_hidden(cmd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise RuntimeError(f"polish failed: {r.stderr[-800:]}")
    return {"sfx": plan, "music": music, "zoom": zoom,
            "hook_text": text, "ducking": bool(music)}
