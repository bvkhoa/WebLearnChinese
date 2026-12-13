import io
import math
import numpy as np
import av
import soundfile as sf
from typing import Tuple, Optional, Dict, Any

TARGET_SAMPLE_RATE = 16000
MIN_DURATION_SEC = 0.35
MIN_PEAK_AMPLITUDE = 0.008  # Reject pure digital silence / faint < -42dBFS mic hiss while allowing quiet laptop mics
MIN_RMS_THRESHOLD = 0.004   # Active speech burst floor (soft laptop mic words padded with trailing silence)
MAX_CLIPPING_RATIO = 0.02   # 2% clipping
MIN_DYNAMIC_RANGE_DB = 10.0 # Heuristic RMS dynamic range (burst vs background floor contrast)
MIN_SNR_DB = MIN_DYNAMIC_RANGE_DB  # Backwards compatibility alias


def normalize_pcm_for_analysis(pcm: np.ndarray, target_peak: float = 0.55) -> np.ndarray:
    """
    Gently normalizes quiet microphone recordings (e.g. Windows laptop/headset mics
    recording cleanly at -35 dBFS) up to a consistent analysis level before YIN & ASR,
    without amplifying near-silent signals or clipping hot recordings.
    """
    if len(pcm) == 0:
        return pcm
    dc_removed = pcm.astype(np.float32) - float(np.mean(pcm))
    peak = float(np.max(np.abs(dc_removed)))
    if peak < MIN_PEAK_AMPLITUDE or peak >= 0.45:
        return dc_removed
    gain = min(30.0, float(target_peak) / peak)
    return np.clip(dc_removed * gain, -0.95, 0.95).astype(np.float32)

def decode_audio_to_mono_16k(audio_bytes: bytes) -> Tuple[np.ndarray, int]:
    """
    Decodes audio bytes (WebM, OGG, WAV, etc.) into a 16kHz mono float32 numpy array.
    Uses PyAV (ffmpeg bundled) first, with soundfile as fallback.
    """
    try:
        container = av.open(io.BytesIO(audio_bytes))
        stream = next((s for s in container.streams if s.type == 'audio'), None)
        if stream is None:
            raise ValueError("No audio stream found in container")
        
        # Resample to 16kHz, mono, fltp
        resampler = av.AudioResampler(format='flt', layout='mono', rate=TARGET_SAMPLE_RATE)
        frames = []
        for packet in container.demux(stream):
            for frame in packet.decode():
                resampled = resampler.resample(frame)
                if resampled:
                    # Each resampled frame can be converted to ndarray
                    for r_frame in resampled:
                        arr = r_frame.to_ndarray()
                        frames.append(arr.flatten())
        
        if frames:
            pcm = np.concatenate(frames)
            return pcm.astype(np.float32), TARGET_SAMPLE_RATE
    except Exception as e:
        # Fallback to soundfile for standard WAV
        try:
            data, sr = sf.read(io.BytesIO(audio_bytes), dtype='float32')
            if len(data.shape) > 1:
                data = np.mean(data, axis=1)
            if sr != TARGET_SAMPLE_RATE:
                from scipy import signal
                num_samples = int(len(data) * float(TARGET_SAMPLE_RATE) / sr)
                data = signal.resample(data, num_samples)
            return data.astype(np.float32), TARGET_SAMPLE_RATE
        except Exception as e2:
            raise ValueError(f"Failed to decode audio: av error ({e}), soundfile error ({e2})")

    raise ValueError("Empty audio stream decoded")

def inspect_audio_quality(pcm: np.ndarray, sr: int = TARGET_SAMPLE_RATE) -> Dict[str, Any]:
    """
    Inspects acoustic properties of the PCM audio and returns metrics and screening decision.
    """
    duration = float(len(pcm)) / float(sr)
    
    if len(pcm) == 0:
        return {
            "scorable": False,
            "status": "not_scorable",
            "duration": 0.0,
            "reason": "Bản ghi âm rỗng, không chứa dữ liệu âm thanh.",
            "retry_advice": "Vui lòng bấm micro và đọc to rõ ràng."
        }
        
    # Duration Gate
    if duration < MIN_DURATION_SEC:
        return {
            "scorable": False,
            "status": "not_scorable",
            "duration": duration,
            "reason": f"Bản ghi âm quá ngắn ({duration:.2f}s < 0.35s).",
            "retry_advice": "Vui lòng giữ micro và phát âm trọn vẹn từ mục tiêu."
        }
        
    # Peak Amplitude Gate (silence and ambient mic hiss rejection)
    peak_amplitude = float(np.max(np.abs(pcm)))
    if peak_amplitude < MIN_PEAK_AMPLITUDE:
        return {
            "scorable": False,
            "status": "not_scorable",
            "duration": duration,
            "peak_amplitude": peak_amplitude,
            "reason": "Không phát hiện thấy tiếng nói (bản ghi âm chỉ có khoảng lặng hoặc tiếng ồn quá nhỏ).",
            "retry_advice": "Vui lòng giữ micro gần miệng hơn và đọc to, rõ ràng từ mục tiêu."
        }

    # Clipping Gate (|x| >= 0.99)
    clipping_samples = np.sum(np.abs(pcm) >= 0.99)
    clipping_ratio = float(clipping_samples) / float(len(pcm))
    if clipping_ratio > MAX_CLIPPING_RATIO:
        return {
            "scorable": False,
            "status": "not_scorable",
            "duration": duration,
            "clipping_ratio": clipping_ratio,
            "reason": f"Âm thanh bị rè hoặc vỡ tiếng (tỷ lệ vỡ {clipping_ratio*100:.1f}% > 2%).",
            "retry_advice": "Vui lòng đặt micro xa miệng một chút và thử lại."
        }

    # Frame-level RMS energy and Dynamic Range heuristic (burst contrast over background floor)
    rms = float(np.sqrt(np.mean(pcm ** 2)))
    frame_len = int(0.025 * sr) # 25ms
    hop_len = int(0.010 * sr)   # 10ms
    frames = []
    for i in range(0, len(pcm) - frame_len, hop_len):
        frame = pcm[i:i + frame_len]
        f_rms = np.sqrt(np.mean(frame ** 2))
        frames.append(f_rms)

    if len(frames) > 0:
        frames = np.array(frames)
        # 15th percentile as background floor proxy
        noise_floor = float(np.percentile(frames, 15)) + 1e-6
        p90_peak = float(np.percentile(frames, 90)) + 1e-6
        # Require at least 6 loud 25ms frames (~75ms) so 1-syllable words inside 3-5s clips
        # are detected without letting single 1ms clicks bypass the gate.
        burst_k = min(len(frames), 6)
        burst_peak = float(np.sort(frames)[-burst_k]) + 1e-6

        active_mask = frames > max(noise_floor * 2.4, 0.0025)
        voiced_frames = int(np.sum(active_mask))
        voiced_ratio = float(voiced_frames) / float(len(frames))
        active_rms = float(np.sqrt(np.mean(frames[active_mask] ** 2))) if voiced_frames > 0 else 0.0

        # Active speech energy check (tolerant of leading/trailing silence around short words)
        effective_rms = max(rms, active_rms) if voiced_frames >= 6 else rms
        if effective_rms < MIN_RMS_THRESHOLD:
            return {
                "scorable": False,
                "status": "not_scorable",
                "duration": duration,
                "rms": rms,
                "active_rms": active_rms,
                "reason": f"Không phát hiện thấy tiếng nói hoặc âm lượng quá nhỏ (RMS: {effective_rms:.4f} < {MIN_RMS_THRESHOLD}).",
                "retry_advice": "Vui lòng kiểm tra quyền micro và đọc to, rõ ràng hơn."
            }

        signal_peak = max(p90_peak, burst_peak) if voiced_frames >= 6 else p90_peak
        dynamic_range_db = 20.0 * math.log10(signal_peak / noise_floor)
        snr_db = dynamic_range_db  # Backwards compatibility alias

        # Continuous/sustained clean speech without intra-clip silence gaps has small burst/floor contrast.
        # Verify speech-band periodicity (75..500 Hz) so continuous speech passes while unpitched ambient/fan noise still fails.
        is_continuous_voiced_speech = False
        if (dynamic_range_db < MIN_DYNAMIC_RANGE_DB or voiced_ratio < 0.12 or voiced_frames < 6) and rms >= 0.008:
            p_win = int(0.030 * sr)
            p_hop = int(0.020 * sr)
            min_lag = max(1, int(sr / 500.0))
            max_lag = int(sr / 75.0)
            periodic_frames = 0
            total_p_frames = 0
            seg_min_rms = max(0.005, rms * 0.4)
            for start in range(0, max(0, len(pcm) - p_win + 1), p_hop):
                total_p_frames += 1
                f_seg = pcm[start:start + p_win]
                f_seg = f_seg - np.mean(f_seg)
                f_rms_seg = float(np.sqrt(np.mean(f_seg ** 2)))
                if f_rms_seg < seg_min_rms:
                    continue
                ac = np.correlate(f_seg, f_seg, mode='full')
                ac = ac[len(ac) // 2:]
                if len(ac) > max_lag and ac[0] > 1e-9:
                    norm_ac = float(np.max(ac[min_lag:max_lag + 1]) / ac[0])
                    if norm_ac > 0.55:
                        periodic_frames += 1
            if total_p_frames > 0 and periodic_frames >= 8 and (float(periodic_frames) / float(total_p_frames)) >= 0.15:
                is_continuous_voiced_speech = True
                voiced_frames = max(int(voiced_frames), periodic_frames)
                voiced_ratio = max(voiced_ratio, float(periodic_frames) / float(total_p_frames))

        if not is_continuous_voiced_speech and dynamic_range_db < MIN_DYNAMIC_RANGE_DB:
            return {
                "scorable": False,
                "status": "not_scorable",
                "duration": duration,
                "snr_db": snr_db,
                "dynamic_range_db": dynamic_range_db,
                "reason": f"Độ tương phản dải động / Dynamic Range không đạt chuẩn (ước tính: {dynamic_range_db:.1f} dB < {MIN_DYNAMIC_RANGE_DB} dB).",
                "retry_advice": "Vui lòng di chuyển đến không gian yên tĩnh hơn để luyện đọc."
            }

        has_clear_short_syllable = (voiced_frames >= 8 and dynamic_range_db >= 12.0)
        if not is_continuous_voiced_speech and voiced_frames < 6:
            return {
                "scorable": False,
                "status": "not_scorable",
                "duration": duration,
                "voiced_ratio": voiced_ratio,
                "voiced_frames": int(voiced_frames),
                "snr_db": snr_db,
                "dynamic_range_db": snr_db,
                "reason": "Thời lượng phát âm hữu thanh quá ít (chỉ có tạp âm ngắn hoặc khoảng lặng).",
                "retry_advice": "Vui lòng phát âm rõ ràng, ngân vang trọn vẹn từ mục tiêu."
            }
        if not is_continuous_voiced_speech and voiced_ratio < 0.12 and not has_clear_short_syllable:
            return {
                "scorable": False,
                "status": "not_scorable",
                "duration": duration,
                "voiced_ratio": voiced_ratio,
                "voiced_frames": int(voiced_frames),
                "snr_db": snr_db,
                "dynamic_range_db": snr_db,
                "reason": "Thời lượng phát âm hữu thanh quá ít (chỉ có tạp âm ngắn hoặc khoảng lặng).",
                "retry_advice": "Vui lòng phát âm rõ ràng, ngân vang trọn vẹn từ mục tiêu."
            }
    else:
        if rms < MIN_RMS_THRESHOLD:
            return {
                "scorable": False,
                "status": "not_scorable",
                "duration": duration,
                "rms": rms,
                "reason": f"Không phát hiện thấy tiếng nói hoặc âm lượng quá nhỏ (RMS: {rms:.4f} < {MIN_RMS_THRESHOLD}).",
                "retry_advice": "Vui lòng kiểm tra quyền micro và đọc to, rõ ràng hơn."
            }
        snr_db = 20.0
        voiced_ratio = 1.0

    return {
        "scorable": True,
        "status": "assessed",
        "duration": duration,
        "rms": rms,
        "clipping_ratio": clipping_ratio,
        "snr_db": snr_db,
        "dynamic_range_db": snr_db,
        "voiced_ratio": voiced_ratio
    }
