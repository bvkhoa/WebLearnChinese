import math
import numpy as np
from scipy import signal
from typing import List, Tuple, Dict, Any, Optional

FRAME_SIZE_SEC = 0.040   # 40ms window for YIN stability down to 75Hz
HOP_SIZE_SEC = 0.010     # 10ms hop
MIN_F0_HZ = 75.0        # Human male low limit
MAX_F0_HZ = 500.0       # Human female high limit

def extract_f0_contour(pcm: np.ndarray, sr: int = 16000) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Extracts fundamental frequency (F0 in Hz) using the YIN algorithm (CMNDF)
    on DC-removed raw audio to eliminate octave errors and pre-emphasis harmonic bias.
    Returns:
        times: timestamps of each frame
        f0: estimated F0 in Hz (0.0 for unvoiced)
        voiced: boolean array indicating voiced frames
    """
    frame_len = int(FRAME_SIZE_SEC * sr)
    hop_len = int(HOP_SIZE_SEC * sr)
    min_lag = max(2, int(sr / MAX_F0_HZ))
    max_lag = int(sr / MIN_F0_HZ)

    num_frames = max(1, (len(pcm) - frame_len) // hop_len)
    times = np.zeros(num_frames, dtype=np.float32)
    f0 = np.zeros(num_frames, dtype=np.float32)
    voiced = np.zeros(num_frames, dtype=bool)

    if len(pcm) < frame_len or frame_len <= max_lag + 2:
        return times, f0, voiced

    W = frame_len - max_lag - 1

    # Energy gating safe for both gapped and continuous speech
    MIN_VOICED_FRAME_ENERGY = 0.02
    frame_energies = []
    for i in range(num_frames):
        start = i * hop_len
        f_raw = pcm[start:start + frame_len]
        frame_energies.append(float(np.sum(f_raw ** 2)))
    p10_energy = float(np.percentile(frame_energies, 10)) if frame_energies else 0.0
    p90_energy = float(np.percentile(frame_energies, 90)) if frame_energies else 0.0
    energy_threshold = max(MIN_VOICED_FRAME_ENERGY, min(p10_energy * 2.5, p90_energy * 0.15))

    taus = np.arange(1, max_lag + 1, dtype=np.float64)

    for i in range(num_frames):
        start = i * hop_len
        f_raw = pcm[start:start + frame_len].astype(np.float64)
        times[i] = float(start + frame_len / 2) / sr

        if frame_energies[i] < energy_threshold:
            continue

        frame = f_raw - np.mean(f_raw)
        x_w = frame[:W]
        e0 = float(np.dot(x_w, x_w))
        if e0 < 1e-9:
            continue

        sq = frame ** 2
        cs = np.concatenate(([0.0], np.cumsum(sq)))
        r = signal.correlate(frame[:W + max_lag], x_w, mode='valid')
        d = np.maximum(0.0, e0 + (cs[W:W + max_lag + 1] - cs[:max_lag + 1]) - 2.0 * r)

        cmndf = np.ones(max_lag + 1, dtype=np.float64)
        running_sum = np.cumsum(d[1:])
        cmndf[1:] = d[1:] / np.maximum(running_sum / taus, 1e-12)

        # YIN absolute threshold: pick first local minimum < 0.18 to avoid octave doubling
        best_tau = -1
        for tau in range(min_lag, max_lag):
            if cmndf[tau] < 0.18:
                while tau + 1 <= max_lag and cmndf[tau + 1] < cmndf[tau]:
                    tau += 1
                best_tau = tau
                break

        # Soft fallback for slightly noisy harmonic speech
        if best_tau == -1:
            sub = cmndf[min_lag:max_lag + 1]
            if len(sub) > 0:
                rel_min = int(np.argmin(sub))
                if sub[rel_min] < 0.22:
                    best_tau = min_lag + rel_min

        if best_tau == -1:
            continue

        # Parabolic interpolation on CMNDF around best_tau
        if 1 <= best_tau < max_lag:
            alpha = cmndf[best_tau - 1]
            beta = cmndf[best_tau]
            gamma = cmndf[best_tau + 1]
            denom = 2.0 * (alpha - 2.0 * beta + gamma)
            if abs(denom) > 1e-12:
                delta = float(np.clip((alpha - gamma) / denom, -0.5, 0.5))
            else:
                delta = 0.0
            true_lag = best_tau + delta
        else:
            true_lag = float(best_tau)

        if true_lag > 0:
            pitch_hz = float(sr) / true_lag
            if MIN_F0_HZ <= pitch_hz <= MAX_F0_HZ:
                f0[i] = pitch_hz
                voiced[i] = True

    # Purge isolated 1-frame spikes (spurious clicks/keyboard taps)
    for i in range(len(voiced)):
        if voiced[i]:
            prev_v = voiced[i - 1] if i > 0 else False
            next_v = voiced[i + 1] if i < len(voiced) - 1 else False
            if not prev_v and not next_v:
                voiced[i] = False
                f0[i] = 0.0

    # Suppress isolated subharmonic / octave-jump outliers (> 6.5 st jump relative to local voiced median)
    voiced_idx = np.where(voiced)[0]
    if len(voiced_idx) >= 4:
        clean_f0 = f0.copy()
        for k, idx in enumerate(voiced_idx):
            lo = max(0, k - 2)
            hi = min(len(voiced_idx), k + 3)
            neighbors = [f0[voiced_idx[m]] for m in range(lo, hi) if m != k and f0[voiced_idx[m]] > 0]
            if len(neighbors) >= 2:
                med = float(np.median(neighbors))
                st_diff = abs(12.0 * math.log2(max(1e-6, f0[idx]) / max(1e-6, med)))
                if st_diff > 6.5:
                    # Drop edge creaky subharmonic; interpolate interior isolated glitch
                    if k <= 1 or k >= len(voiced_idx) - 2:
                        voiced[idx] = False
                        clean_f0[idx] = 0.0
                    else:
                        clean_f0[idx] = med
        f0 = clean_f0

    return times, f0, voiced

def normalize_to_chao_scale(f0: np.ndarray, voiced: np.ndarray) -> np.ndarray:
    """
    Normalizes voiced F0 contour into speaker-adaptive Chao 5-level scale (1.0 .. 5.0).
    Uses smooth semitone scaling anchored cleanly without cliff discontinuities
    or forced stretching of narrow contours to artificial [1, 5] extremes.
    """
    chao = np.zeros_like(f0, dtype=np.float32)
    voiced_f0 = f0[voiced]

    if len(voiced_f0) < 3:
        return chao

    semitones = 12.0 * np.log2(voiced_f0 / 50.0)
    p5 = float(np.percentile(semitones, 5))
    p95 = float(np.percentile(semitones, 95))
    span = max(0.0, p95 - p5)

    REF_SPAN = 8.0
    eff_span = max(span, REF_SPAN)
    scale = 4.0 / eff_span
    top_level = 4.65 + 0.35 * min(1.0, span / REF_SPAN)
    norm_st = top_level - (p95 - semitones) * scale

    norm_st = np.clip(norm_st, 1.0, 5.0)
    chao[voiced] = norm_st
    return chao

def _compute_smoothed_frame_rms(pcm: Optional[np.ndarray], sr: int, num_frames: int) -> Optional[np.ndarray]:
    if pcm is None or len(pcm) == 0 or num_frames <= 0:
        return None
    frame_len = int(FRAME_SIZE_SEC * sr)
    hop_len = int(HOP_SIZE_SEC * sr)
    rms = np.zeros(num_frames, dtype=np.float32)
    for i in range(num_frames):
        start = i * hop_len
        seg = pcm[start:start + frame_len]
        if len(seg) > 0:
            rms[i] = float(np.sqrt(np.mean(seg ** 2)))
    if num_frames >= 3:
        kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
        rms = np.convolve(rms, kernel, mode='same')
    return rms


def _interp_contour(vals: np.ndarray, points_per_syl: int, default_val: float = 3.0) -> np.ndarray:
    if len(vals) == 0:
        return np.full(points_per_syl, default_val, dtype=np.float32)
    if len(vals) == 1:
        return np.full(points_per_syl, float(vals[0]), dtype=np.float32)
    x_old = np.linspace(0, 1, len(vals))
    x_new = np.linspace(0, 1, points_per_syl)
    return np.interp(x_new, x_old, vals).astype(np.float32)


def _find_syllable_spans(
    chao: np.ndarray,
    voiced: np.ndarray,
    num_syllables: int,
    pcm: Optional[np.ndarray] = None,
    sr: int = 16000,
    word_hints: Optional[List[Tuple[float, float]]] = None,
) -> List[Tuple[int, int]]:
    """
    Determines frame index spans [(start, end_inclusive), ...] for num_syllables using:
    1) ASR word timestamps (when matching num_syllables and containing voiced frames)
    2) Voiced islands separated by unvoiced consonant/silence gaps
    3) Smoothed RMS energy valleys (or unvoiced gaps) inside nominal boundaries.
    """
    voiced_indices = np.where(voiced)[0]
    if len(voiced_indices) == 0:
        return [(0, max(0, len(voiced) - 1)) for _ in range(num_syllables)]

    start_idx = int(voiced_indices[0])
    end_idx = int(voiced_indices[-1])

    if num_syllables <= 1:
        return [(start_idx, end_idx)]

    rms = _compute_smoothed_frame_rms(pcm, sr, len(voiced))

    # 1. ASR word timestamp boundaries (if cleanly segmented into exact syllable count)
    if word_hints and len(word_hints) == num_syllables:
        hint_spans: List[Tuple[int, int]] = []
        valid_hints = True
        for b_idx in range(num_syllables):
            s_sec, e_sec = word_hints[b_idx]
            f_s = max(start_idx, int(round(s_sec / HOP_SIZE_SEC)))
            f_e = min(end_idx, int(round(e_sec / HOP_SIZE_SEC)))
            if b_idx == 0:
                f_s = start_idx
            if b_idx == num_syllables - 1:
                f_e = end_idx
            if f_e < f_s or int(np.sum(voiced[f_s:f_e + 1])) < 2:
                valid_hints = False
                break
            hint_spans.append((f_s, f_e))
        if valid_hints:
            # Snap interior boundaries to nearest unvoiced frame or RMS valley within +-3 frames (30ms)
            refined: List[Tuple[int, int]] = []
            prev_s = start_idx
            for b_idx in range(num_syllables - 1):
                nom = hint_spans[b_idx][1]
                w_lo = max(prev_s + 2, nom - 3)
                w_hi = min(end_idx - 2, nom + 3)
                best_split = nom
                if w_hi >= w_lo:
                    uv = [idx for idx in range(w_lo, w_hi + 1) if not voiced[idx]]
                    if uv:
                        best_split = uv[len(uv) // 2]
                    elif rms is not None:
                        best_split = w_lo + int(np.argmin(rms[w_lo:w_hi + 1]))
                refined.append((prev_s, best_split))
                prev_s = best_split + 1
            refined.append((prev_s, end_idx))
            if all(int(np.sum(voiced[a:b + 1])) >= 2 for a, b in refined):
                return refined

    # 2. Detect voiced islands separated by silence or unvoiced consonant gaps
    islands = []
    current_island = []
    for idx in voiced_indices:
        idx_i = int(idx)
        if not current_island:
            current_island.append(idx_i)
        elif idx_i - current_island[-1] <= 2:
            current_island.append(idx_i)
        else:
            islands.append((current_island[0], current_island[-1]))
            current_island = [idx_i]
    if current_island:
        islands.append((current_island[0], current_island[-1]))

    significant_islands = [isl for isl in islands if (isl[1] - isl[0] + 1) >= 3]
    if not significant_islands:
        significant_islands = islands

    if len(significant_islands) >= num_syllables:
        top_islands = sorted(significant_islands, key=lambda isl: isl[1] - isl[0] + 1, reverse=True)[:num_syllables]
        return sorted(top_islands, key=lambda isl: isl[0])

    # 3. Continuous legato speech: split via unvoiced gaps or smoothed RMS energy valleys (never argmin(chao))
    total_len = end_idx - start_idx + 1
    split_indices = []
    for b in range(1, num_syllables):
        nominal = int(start_idx + b * (total_len / float(num_syllables)))
        search_radius = max(3, int(total_len * 0.25 / float(num_syllables)))
        w_start = max(start_idx + 2, nominal - search_radius)
        w_end = min(end_idx - 2, nominal + search_radius)

        unvoiced_in_window = [idx for idx in range(w_start, w_end + 1) if not voiced[idx]]
        if unvoiced_in_window:
            best_split = unvoiced_in_window[len(unvoiced_in_window) // 2]
        elif rms is not None and w_end >= w_start:
            best_split = w_start + int(np.argmin(rms[w_start:w_end + 1]))
        else:
            best_split = nominal
        split_indices.append(best_split)

    boundaries = [start_idx] + split_indices + [end_idx + 1]
    return [(boundaries[i], max(boundaries[i], boundaries[i + 1] - 1)) for i in range(num_syllables)]


def segment_syllable_pitch_bundles(
    f0: np.ndarray,
    chao: np.ndarray,
    voiced: np.ndarray,
    num_syllables: int,
    points_per_syl: int = 20,
    pcm: Optional[np.ndarray] = None,
    sr: int = 16000,
    word_hints: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[List[np.ndarray], List[np.ndarray], List[float]]:
    """
    Returns (chao_contours, semitone_contours, voiced_durations_sec) per syllable.
    Semitones are referenced to the utterance voiced median so local slopes and valleys
    preserve exact physical Hz proportions regardless of Chao register compression.
    """
    spans = _find_syllable_spans(chao, voiced, num_syllables, pcm=pcm, sr=sr, word_hints=word_hints)
    voiced_f0 = f0[voiced]
    ref_hz = float(np.median(voiced_f0)) if len(voiced_f0) > 0 else 150.0

    chao_contours: List[np.ndarray] = []
    st_contours: List[np.ndarray] = []
    durations_sec: List[float] = []

    all_chao = chao[voiced]
    fallback_chao = float(np.mean(all_chao)) if len(all_chao) > 0 else 3.0

    for a, b in spans:
        seg_mask = voiced[a:b + 1]
        valid_chao = chao[a:b + 1][seg_mask]
        valid_f0 = f0[a:b + 1][seg_mask]
        durations_sec.append(float(len(valid_f0)) * HOP_SIZE_SEC)
        chao_contours.append(_interp_contour(valid_chao, points_per_syl, default_val=fallback_chao))
        if len(valid_f0) > 0:
            st_vals = 12.0 * np.log2(np.maximum(1.0, valid_f0) / max(1.0, ref_hz))
            st_contours.append(_interp_contour(st_vals.astype(np.float32), points_per_syl, default_val=0.0))
        else:
            st_contours.append(np.zeros(points_per_syl, dtype=np.float32))

    return chao_contours, st_contours, durations_sec


def segment_and_interpolate_syllables(
    chao: np.ndarray,
    voiced: np.ndarray,
    num_syllables: int,
    points_per_syl: int = 20,
    pcm: Optional[np.ndarray] = None,
    sr: int = 16000,
    word_hints: Optional[List[Tuple[float, float]]] = None,
) -> List[np.ndarray]:
    """
    Divides the voiced speech contour among syllables respecting word hints,
    unvoiced boundaries, and smoothed RMS energy valleys, then interpolates each to points_per_syl.
    """
    spans = _find_syllable_spans(chao, voiced, num_syllables, pcm=pcm, sr=sr, word_hints=word_hints)
    all_chao = chao[voiced]
    fallback_chao = float(np.mean(all_chao)) if len(all_chao) > 0 else 3.0
    return [_interp_contour(chao[a:b + 1][voiced[a:b + 1]], points_per_syl, default_val=fallback_chao) for a, b in spans]
