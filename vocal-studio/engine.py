"""
One Take Studio - the mix & master engine.

Takes the artist's own vocal (and optionally their beat), LISTENS to it,
picks settings based on what it hears, then cleans, mixes and masters it.
It never changes the words or the voice - it only works on the sound.

Every decision is written into a plain-English "report" so the artist can
see exactly what was done and why.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import noisereduce as nr
import pyloudnorm as pyln
import soundfile as sf
from pedalboard import (
    Compressor,
    Delay,
    Gain,
    HighpassFilter,
    HighShelfFilter,
    LowShelfFilter,
    NoiseGate,
    Pedalboard,
    PeakFilter,
    Reverb,
)
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfiltfilt

SR = 44100  # every file is converted to this sample rate (CD quality)

# ---------------------------------------------------------------------------
# Style presets: the "flavor" the artist picks. The engine still measures the
# recording and adjusts - these just set the direction.
# ---------------------------------------------------------------------------
STYLES = {
    "clean": dict(
        label="Clean / Natural",
        presence_db=2.0, air_db=2.0, warmth_db=0.0,
        reverb_wet=0.08, reverb_room=0.25, delay_mix=0.0,
        comp_ratio=3.0, vocal_over_beat_lu=2.0,
    ),
    "trap": dict(
        label="Trap",
        presence_db=3.0, air_db=4.0, warmth_db=-1.0,
        reverb_wet=0.10, reverb_room=0.35, delay_mix=0.12,
        comp_ratio=4.5, vocal_over_beat_lu=2.5,
    ),
    "boombap": dict(
        label="Boom Bap",
        presence_db=2.5, air_db=0.5, warmth_db=1.5,
        reverb_wet=0.05, reverb_room=0.2, delay_mix=0.0,
        comp_ratio=4.0, vocal_over_beat_lu=3.0,
    ),
    "melodic": dict(
        label="Melodic / R&B",
        presence_db=2.0, air_db=3.5, warmth_db=0.5,
        reverb_wet=0.18, reverb_room=0.6, delay_mix=0.15,
        comp_ratio=3.0, vocal_over_beat_lu=1.5,
    ),
}

LOUDNESS_TARGETS = {
    "streaming": (-14.0, "Streaming (-14 LUFS, what Spotify/YouTube play at)"),
    "loud": (-9.0, "Loud (-9 LUFS, club/mixtape loud)"),
}


@dataclass
class Report:
    steps: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def add(self, stage: str, what: str, why: str):
        self.steps.append({"stage": stage, "what": what, "why": why})


# ---------------------------------------------------------------------------
# File in / file out
# ---------------------------------------------------------------------------
def load_audio(path: Path) -> np.ndarray:
    """Load ANY audio/video file (mp3, m4a, wav, phone memo...) via ffmpeg.
    Returns float32 array shaped (channels, samples) at 44.1 kHz."""
    cmd = [
        "ffmpeg", "-v", "error", "-i", str(path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", str(SR), "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise ValueError("that file isn't audio we can read - try mp3, wav or m4a")
    raw = proc.stdout
    data = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()
    if data.shape[1] == 0:
        raise ValueError(f"{path.name} has no audio in it")
    return data


def save_outputs(audio: np.ndarray, base: Path) -> dict:
    wav = base.with_suffix(".wav")
    mp3 = base.with_suffix(".mp3")
    sf.write(wav, audio.T, SR, subtype="PCM_24")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-b:a", "320k", str(mp3)],
        check=True,
    )
    return {"wav": wav.name, "mp3": mp3.name}


# ---------------------------------------------------------------------------
# Measuring helpers (the "ears")
# ---------------------------------------------------------------------------
def db(x):
    return 20 * np.log10(np.maximum(x, 1e-9))


def frame_rms(mono: np.ndarray, win: int = 2048, hop: int = 512) -> np.ndarray:
    n = 1 + max(0, (len(mono) - win) // hop)
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    frames = mono[idx] if len(mono) >= win else mono[None, :]
    return np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)


def loudness(audio: np.ndarray) -> float:
    meter = pyln.Meter(SR)
    val = meter.integrated_loudness(audio.T)
    return float(val) if np.isfinite(val) else -70.0


def band_energy_db(mono: np.ndarray, lo: float, hi: float) -> float:
    spec = np.abs(np.fft.rfft(mono[: SR * 60]))  # first minute is plenty
    freqs = np.fft.rfftfreq(min(len(mono), SR * 60), 1 / SR)
    sel = (freqs >= lo) & (freqs < hi)
    total = np.sum(spec ** 2) + 1e-12
    return float(10 * np.log10(np.sum(spec[sel] ** 2) / total + 1e-12))


def bandpass(x, lo, hi):
    sos = butter(4, [lo, hi], btype="band", fs=SR, output="sos")
    return sosfiltfilt(sos, x)


# ---------------------------------------------------------------------------
# STAGE 1 - CLEANUP
# ---------------------------------------------------------------------------
def cleanup(vocal: np.ndarray, has_beat: bool, rep: Report) -> np.ndarray:
    mono = vocal.mean(axis=0)
    rep.add("Cleanup", "Turned the vocal into one centered track (mono)",
            "Lead vocals sit dead-center in pro mixes so they hit hard in both speakers.")

    # Measure noise floor: the quietest 10% of moments = the room with no rapping.
    rms = frame_rms(mono)
    noise_floor = float(np.percentile(db(rms), 10))
    voice_level = float(np.percentile(db(rms), 90))
    snr = voice_level - noise_floor
    rep.stats["noise_floor_db"] = round(noise_floor, 1)
    rep.stats["voice_vs_noise_db"] = round(snr, 1)

    # Noise removal - strength depends on how noisy it is.
    if snr < 45:
        strength = float(np.clip((45 - snr) / 30, 0.35, 0.9))
        mono = nr.reduce_noise(y=mono, sr=SR, stationary=False, prop_decrease=strength)
        rep.add("Cleanup", f"Removed background noise ({int(strength * 100)}% strength)",
                f"Your voice was only {snr:.0f} dB louder than the room noise, "
                "so hiss/hum/fan noise was audible.")
    else:
        rep.add("Cleanup", "Skipped noise removal",
                f"Recording is already clean (voice is {snr:.0f} dB above the room noise).")

    # Low rumble cut.
    mono = Pedalboard([HighpassFilter(cutoff_frequency_hz=85)])(mono.astype(np.float32), SR)
    rep.add("Cleanup", "Cut rumble below 85 Hz",
            "Voices don't live down there - it's mic-stand bumps, AC rumble and traffic.")

    # Trim dead air (only when there's no beat - with a beat we must keep timing).
    rms = frame_rms(mono)
    thresh = noise_floor + max(6.0, snr * 0.25)
    active = np.where(db(rms) > thresh)[0]
    if not has_beat and len(active):
        start = max(0, active[0] * 512 - int(0.15 * SR))
        end = min(len(mono), active[-1] * 512 + 2048 + int(0.4 * SR))
        cut = (start + (len(mono) - end)) / SR
        if cut > 0.3:
            mono = mono[start:end]
            rep.stats["_trim"] = (int(start), int(end))
            rep.add("Cleanup", f"Trimmed {cut:.1f}s of dead air from the start/end",
                    "So the song starts when you start, not after you hit record and stepped up.")

    # Gentle gate: turns down (not off) the room between lines.
    gate_db = float(np.clip(noise_floor + 8, -75, -35))
    mono = Pedalboard([NoiseGate(threshold_db=gate_db, ratio=2.0,
                                 attack_ms=2, release_ms=120)])(mono.astype(np.float32), SR)
    rep.add("Cleanup", "Softened breaths and room sound between lines",
            "Keeps gaps quiet without chopping your words off.")

    return mono.astype(np.float32)


# ---------------------------------------------------------------------------
# De-esser (pedalboard has no built-in one, so we build a split-band version)
# ---------------------------------------------------------------------------
def deess(mono: np.ndarray, rep: Report) -> np.ndarray:
    sib = bandpass(mono, 5000, 9500)
    env = frame_rms(sib, 512, 128)
    env_full = np.interp(np.arange(len(mono)), np.arange(len(env)) * 128 + 256, env)
    body = frame_rms(mono, 512, 128)
    body_full = np.interp(np.arange(len(mono)), np.arange(len(body)) * 128 + 256, body)
    # How much "sss" there is compared to the rest of the voice, moment to moment.
    ratio_db = db(env_full) - db(body_full)
    limit = float(np.percentile(ratio_db, 92))
    over = np.clip(ratio_db - limit, 0, 12)
    gain = 10 ** (-over / 20)
    # smooth the gain so it doesn't click
    k = int(0.003 * SR)
    gain = np.convolve(gain, np.ones(k) / k, mode="same")
    out = mono - sib + sib * gain
    max_red = float(over.max())
    rep.add("Mix", f"De-essed harsh 'S' sounds (up to {max_red:.0f} dB on the worst ones)",
            "Sharp S/SH/T sounds get painful after compression and EQ add brightness.")
    return out.astype(np.float32)


# ---------------------------------------------------------------------------
# STAGE 2 - MIX THE VOCAL
# ---------------------------------------------------------------------------
def mix_vocal(mono: np.ndarray, style: dict, rep: Report) -> np.ndarray:
    # --- Smart EQ: measure tone, then fix what's off --------------------------
    mud = band_energy_db(mono, 200, 450) - band_energy_db(mono, 1000, 4000)
    boxy = band_energy_db(mono, 450, 900) - band_energy_db(mono, 1000, 4000)
    harsh = band_energy_db(mono, 2500, 4500) - band_energy_db(mono, 1000, 2500)
    rep.stats["tone"] = {"mud": round(mud, 1), "boxy": round(boxy, 1), "harsh": round(harsh, 1)}

    eq = []
    mud_cut = float(np.clip((mud - 3) * 0.6, 0, 6))
    if mud_cut > 0.5:
        eq.append(PeakFilter(cutoff_frequency_hz=300, gain_db=-mud_cut, q=1.0))
        rep.add("Mix", f"Cut {mud_cut:.1f} dB of mud around 300 Hz",
                "Too much low-mid makes a voice sound muffled, like through a blanket.")
    box_cut = float(np.clip((boxy - 1) * 0.5, 0, 4))
    if box_cut > 0.5:
        eq.append(PeakFilter(cutoff_frequency_hz=650, gain_db=-box_cut, q=1.4))
        rep.add("Mix", f"Cut {box_cut:.1f} dB of 'boxy' sound around 650 Hz",
                "That's the closet/cardboard-box sound of untreated rooms.")
    presence = style["presence_db"] - float(np.clip(harsh * 0.5, 0, 2.5))
    if presence > 0.3:
        eq.append(PeakFilter(cutoff_frequency_hz=3200, gain_db=presence, q=0.9))
        rep.add("Mix", f"Added {presence:.1f} dB of presence around 3.2 kHz",
                "This is where words become clear - it pushes the vocal to the front.")
    if style["air_db"] > 0:
        eq.append(HighShelfFilter(cutoff_frequency_hz=10000, gain_db=style["air_db"]))
        rep.add("Mix", f"Added {style['air_db']:.1f} dB of 'air' above 10 kHz",
                "Gives the expensive, crisp shine on top.")
    if style["warmth_db"] != 0:
        eq.append(LowShelfFilter(cutoff_frequency_hz=180, gain_db=style["warmth_db"]))
        word = "warmth" if style["warmth_db"] > 0 else "low-end thinning"
        rep.add("Mix", f"Shaped the low end ({word}, {style['warmth_db']:+.1f} dB)",
                "Matches the chosen style.")
    if eq:
        mono = Pedalboard(eq)(mono, SR)

    # --- Compression: threshold set from the vocal's own level --------------
    rms = db(frame_rms(mono))
    loud_part = float(np.percentile(rms, 85))
    dyn_range = loud_part - float(np.percentile(rms[rms > np.percentile(rms, 30)], 20))
    rep.stats["vocal_dynamic_range_db"] = round(dyn_range, 1)
    t1 = loud_part - 4
    t2 = loud_part - 1
    ratio = style["comp_ratio"] + float(np.clip((dyn_range - 12) * 0.15, 0, 2))
    mono = Pedalboard([
        Compressor(threshold_db=t1, ratio=ratio, attack_ms=8, release_ms=90),
        Compressor(threshold_db=t2, ratio=8, attack_ms=1, release_ms=40),
    ])(mono, SR)
    rep.add("Mix", f"Compressed in two stages ({ratio:.1f}:1, then a fast catch)",
            f"Your loud and quiet words were {dyn_range:.0f} dB apart. Compression evens "
            "that out so every word is heard and nothing jumps out.")

    # --- De-ess after compression -------------------------------------------
    mono = deess(mono, rep)

    # --- Space: reverb + delay as a parallel "send" ---------------------------
    stereo = np.stack([mono, mono])
    wet = np.zeros_like(stereo)
    if style["reverb_wet"] > 0:
        verb = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=300),
            Reverb(room_size=style["reverb_room"], damping=0.6, wet_level=1.0,
                   dry_level=0.0, width=1.0),
        ])
        wet += verb(stereo, SR) * style["reverb_wet"]
        rep.add("Mix", f"Added reverb ({int(style['reverb_wet'] * 100)}% blend)",
                "A little room sound so the voice doesn't feel stuck in a closet.")
    if style["delay_mix"] > 0:
        dly = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=400),
            Delay(delay_seconds=0.25, feedback=0.25, mix=1.0),
        ])
        wet += dly(stereo, SR) * style["delay_mix"]
        rep.add("Mix", f"Added a quiet echo/delay ({int(style['delay_mix'] * 100)}% blend)",
                "Fills space at the end of lines - common in this style.")
    return (stereo + wet).astype(np.float32)


# ---------------------------------------------------------------------------
# Put the vocal on the beat
# ---------------------------------------------------------------------------
def combine_with_beat(vocal: np.ndarray, beat: np.ndarray, style: dict,
                      offset_ms: float, rep: Report) -> np.ndarray:
    # Nudge vocal timing (manual control for now).
    shift = int(offset_ms / 1000 * SR)
    if shift > 0:
        vocal = np.pad(vocal, ((0, 0), (shift, 0)))
    elif shift < 0:
        vocal = vocal[:, -shift:]
    if shift:
        rep.add("Mix", f"Moved the vocal {offset_ms:+.0f} ms", "Your timing nudge.")

    n = max(vocal.shape[1], beat.shape[1])
    vocal = np.pad(vocal, ((0, 0), (0, n - vocal.shape[1])))
    beat = np.pad(beat, ((0, 0), (0, n - beat.shape[1])))

    # Carve a small pocket in the beat where the voice lives.
    beat = Pedalboard([PeakFilter(cutoff_frequency_hz=2500, gain_db=-2.0, q=0.8)])(
        beat.astype(np.float32), SR)

    # Balance: set vocal a few LU louder than beat.
    v_l, b_l = loudness(vocal), loudness(beat)
    target_v = b_l + style["vocal_over_beat_lu"]
    vocal = vocal * 10 ** ((target_v - v_l) / 20)
    rep.add("Mix", "Carved a pocket for your voice in the beat and balanced the levels",
            f"Dipped the beat 2 dB where words live and set your vocal "
            f"{style['vocal_over_beat_lu']:.1f} LU above it so the words cut through.")
    return (vocal + beat).astype(np.float32)


def peak_limit(x: np.ndarray, ceiling_db: float, window_ms: float = 8.0) -> np.ndarray:
    """Look-ahead brickwall limiter. Unlike pedalboard's Limiter it adds NO
    automatic gain, so loudness targets land where we aim them.
    How it works: for each moment, work out how much to turn down so the peak
    fits under the ceiling; spread that turn-down smoothly over a few ms on
    either side so it's inaudible. The math guarantees no sample goes over."""
    ceil = 10 ** (ceiling_db / 20)
    peak = np.max(np.abs(x), axis=0)
    need = np.minimum(1.0, ceil / np.maximum(peak, 1e-9))
    w = max(2, int(window_ms / 1000 * SR))
    g = minimum_filter1d(need, size=2 * w + 1, mode="nearest")
    g = uniform_filter1d(g, size=w, mode="nearest")
    return (x * g[None, :]).astype(np.float32)


# ---------------------------------------------------------------------------
# STAGE 3 - MASTER
# ---------------------------------------------------------------------------
def master(mix: np.ndarray, target_lufs: float, rep: Report) -> np.ndarray:
    peak = np.max(np.abs(mix))
    if peak > 0:
        mix = mix / peak * 0.7  # headroom before processing
    mix = Pedalboard([
        Compressor(threshold_db=-18, ratio=1.8, attack_ms=30, release_ms=200),
        HighShelfFilter(cutoff_frequency_hz=12000, gain_db=1.0),
    ])(mix.astype(np.float32), SR)
    rep.add("Master", "Glued the whole track together (gentle bus compression)",
            "Makes vocal and beat feel like one record instead of two things stacked.")

    # Raise loudness to target, with a limiter as a ceiling so nothing distorts.
    ceiling = -1.0
    out = mix
    for _ in range(4):  # converge: limiting lowers loudness, so re-adjust
        gain = target_lufs - loudness(out)
        out = peak_limit(out * 10 ** (gain / 20), ceiling)
    out = np.clip(out, -10 ** (ceiling / 20), 10 ** (ceiling / 20))
    final = loudness(out)
    rep.stats["final_lufs"] = round(final, 1)
    rep.stats["final_peak_db"] = round(float(db(np.max(np.abs(out)))), 1)
    rep.add("Master", f"Made it radio-loud: {final:.1f} LUFS, peaks capped at {ceiling:.0f} dB",
            "LUFS measures how loud it FEELS. This matches professional releases, and the "
            "limiter stops it from ever distorting.")
    return out.astype(np.float32)


# ---------------------------------------------------------------------------
# The whole job
# ---------------------------------------------------------------------------
def process(vocal_path: Path, out_dir: Path, beat_path: Path | None = None,
            style_name: str = "clean", loudness_name: str = "streaming",
            offset_ms: float = 0.0) -> dict:
    style = STYLES.get(style_name, STYLES["clean"])
    target_lufs, target_label = LOUDNESS_TARGETS.get(loudness_name, LOUDNESS_TARGETS["streaming"])
    rep = Report()
    rep.stats["style"] = style["label"]
    rep.stats["loudness_target"] = target_label

    vocal = load_audio(vocal_path)
    beat = load_audio(beat_path) if beat_path else None
    rep.stats["vocal_seconds"] = round(vocal.shape[1] / SR, 1)

    # "Before": the raw vocal (on the raw beat if given), simply level-matched
    # so the comparison is fair - louder always sounds "better" to our ears.
    before = vocal.copy()
    if beat is not None:
        n = max(before.shape[1], beat.shape[1])
        before = np.pad(before, ((0, 0), (0, n - before.shape[1]))) + \
            np.pad(beat, ((0, 0), (0, n - beat.shape[1])))

    mono = cleanup(vocal, beat is not None, rep)
    mixed_vocal = mix_vocal(mono, style, rep)
    if beat is not None:
        mix = combine_with_beat(mixed_vocal, beat, style, offset_ms, rep)
    else:
        mix = mixed_vocal
    final = master(mix, target_lufs, rep)

    # trim "before" the same way so the Before/After switch stays in sync
    trim = rep.stats.pop("_trim", None)
    if trim:
        before = before[:, trim[0]:trim[1]]

    # level-match the "before" to the final for an honest A/B
    pk = np.max(np.abs(before))
    if pk > 0:
        before = before / pk * 0.9
    before = before * 10 ** ((loudness(final) - loudness(before)) / 20)
    before = np.clip(before, -1, 1).astype(np.float32)

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "before": save_outputs(before, out_dir / "before"),
        "after": save_outputs(final, out_dir / "mastered"),
    }
    result = {"files": files, "steps": rep.steps, "stats": rep.stats}
    (out_dir / "report.json").write_text(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Mix & master a vocal.")
    p.add_argument("vocal")
    p.add_argument("--beat")
    p.add_argument("--style", default="clean", choices=list(STYLES))
    p.add_argument("--loudness", default="streaming", choices=list(LOUDNESS_TARGETS))
    p.add_argument("--offset-ms", type=float, default=0.0)
    p.add_argument("--out", default="output")
    a = p.parse_args()
    r = process(Path(a.vocal), Path(a.out), Path(a.beat) if a.beat else None,
                a.style, a.loudness, a.offset_ms)
    for s in r["steps"]:
        print(f"[{s['stage']}] {s['what']}")
    print(json.dumps(r["stats"], indent=2))
