import math
import numpy as np
from scipy import signal
from typing import List, Tuple, Dict, Any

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

def segment_and_interpolate_syllables(chao: np.ndarray, voiced: np.ndarray, num_syllables: int, points_per_syl: int = 20) -> List[np.ndarray]:
    """
    Divides the voiced speech contour among syllables respecting pauses/unvoiced boundaries
    and energy transitions, then interpolates each syllable to points_per_syl.
    """
    voiced_indices = np.where(voiced)[0]
    if len(voiced_indices) == 0:
        return [np.full(points_per_syl, 3.0, dtype=np.float32) for _ in range(num_syllables)]
        
    start_idx = voiced_indices[0]
    end_idx = voiced_indices[-1]
    
    if num_syllables <= 1:
        valid_vals = chao[voiced_indices]
        if len(valid_vals) < 2:
            val = float(valid_vals[0]) if len(valid_vals) > 0 else 3.0
            return [np.full(points_per_syl, val, dtype=np.float32)]
        x_old = np.linspace(0, 1, len(valid_vals))
        x_new = np.linspace(0, 1, points_per_syl)
        return [np.interp(x_new, x_old, valid_vals).astype(np.float32)]
        
    # Multi-syllable segmentation with VAD / unvoiced gap detection
    # Step 1: Detect voiced islands separated by silence or unvoiced gaps
    islands = []
    current_island = []
    for idx in voiced_indices:
        if not current_island:
            current_island.append(idx)
        else:
            # If gap between voiced frames is small (<= 3 frames, ~30ms micro-dropout), group together
            if idx - current_island[-1] <= 3:
                current_island.append(idx)
            else:
                islands.append((current_island[0], current_island[-1]))
                current_island = [idx]
    if current_island:
        islands.append((current_island[0], current_island[-1]))
        
    # Filter out very short noise blips (< 3 frames)
    significant_islands = [isl for isl in islands if (isl[1] - isl[0] + 1) >= 3]
    if not significant_islands:
        significant_islands = islands

    # If we have at least num_syllables significant voiced islands, pick the top longest ones:
    if len(significant_islands) >= num_syllables:
        # Pick top num_syllables largest islands by duration to filter out extraneous mic clicks
        top_islands = sorted(significant_islands, key=lambda isl: isl[1] - isl[0] + 1, reverse=True)[:num_syllables]
        # Sort chronologically by start frame
        top_islands = sorted(top_islands, key=lambda isl: isl[0])
        syllable_contours = []
        for isl_start, isl_end in top_islands:
            valid_vals = chao[isl_start:isl_end + 1][voiced[isl_start:isl_end + 1]]
            if len(valid_vals) < 2:
                v = float(valid_vals[0]) if len(valid_vals) > 0 else 3.0
                syllable_contours.append(np.full(points_per_syl, v, dtype=np.float32))
            else:
                x_old = np.linspace(0, 1, len(valid_vals))
                x_new = np.linspace(0, 1, points_per_syl)
                syllable_contours.append(np.interp(x_new, x_old, valid_vals).astype(np.float32))
        return syllable_contours

    # Otherwise (e.g. continuous legato voicing with fewer islands than syllables),
    # split based on unvoiced gaps or pitch valleys nearest nominal boundaries
    total_len = end_idx - start_idx + 1
    split_indices = []
    
    for b in range(1, num_syllables):
        nominal = int(start_idx + b * (total_len / float(num_syllables)))
        search_radius = max(3, int(total_len * 0.25 / float(num_syllables)))
        w_start = max(start_idx, nominal - search_radius)
        w_end = min(end_idx, nominal + search_radius)
        
        # Look for unvoiced gap in the window
        unvoiced_in_window = [idx for idx in range(w_start, w_end + 1) if not voiced[idx]]
        if unvoiced_in_window:
            best_split = unvoiced_in_window[len(unvoiced_in_window) // 2]
        else:
            # Fallback to local pitch minimum / dip in the window
            sub_window = chao[w_start:w_end + 1]
            if len(sub_window) > 0:
                best_split = w_start + int(np.argmin(sub_window))
            else:
                best_split = nominal
        split_indices.append(best_split)
        
    boundaries = [start_idx] + split_indices + [end_idx + 1]
    syllable_contours = []
    
    for i in range(num_syllables):
        s_start = boundaries[i]
        s_end = boundaries[i + 1]
        
        segment_mask = voiced[s_start:s_end]
        valid_vals = chao[s_start:s_end][segment_mask]
        
        if len(valid_vals) == 0:
            all_valid = chao[voiced]
            fallback_val = float(np.mean(all_valid)) if len(all_valid) > 0 else 3.0
            syllable_contours.append(np.full(points_per_syl, fallback_val, dtype=np.float32))
        elif len(valid_vals) == 1:
            syllable_contours.append(np.full(points_per_syl, float(valid_vals[0]), dtype=np.float32))
        else:
            x_old = np.linspace(0, 1, len(valid_vals))
            x_new = np.linspace(0, 1, points_per_syl)
            interpolated = np.interp(x_new, x_old, valid_vals).astype(np.float32)
            syllable_contours.append(interpolated)
            
    return syllable_contours
