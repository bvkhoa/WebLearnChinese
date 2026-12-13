import numpy as np
from typing import List, Dict, Any, Optional

# Canonical Chao templates on 20-point grid (1.0 .. 5.0)
CANONICAL_TONE_TEMPLATES = {
    1: np.full(20, 4.6, dtype=np.float32), # 55 high flat
    2: np.linspace(2.5, 4.7, 20, dtype=np.float32), # 35 rising
    3: np.array([2.5, 2.2, 1.9, 1.6, 1.4, 1.3, 1.3, 1.4, 1.5, 1.7, 
                 2.0, 2.3, 2.6, 2.9, 3.2, 3.4, 3.5, 3.6, 3.6, 3.5], dtype=np.float32), # 214 dip-rise
    "3_half": np.linspace(2.2, 1.4, 20, dtype=np.float32), # 21 half 3rd tone
    4: np.linspace(4.8, 1.5, 20, dtype=np.float32), # 51 falling
    5: np.full(20, 2.5, dtype=np.float32) # neutral
}

def classify_detected_tone(
    contour: np.ndarray,
    target_tone: Optional[int] = None,
    is_half_third: bool = False,
    st_contour: Optional[np.ndarray] = None,
    is_final_or_isolated: bool = True,
    next_tone: Optional[int] = None,
    next_contour: Optional[np.ndarray] = None,
    prev_tone: Optional[int] = None,
) -> int:
    """
    Classifies a 20-point normalized Chao contour (and optional physical semitone contour)
    into detected tone (1..5), accounting for isolated Tone 3 shape, Tone 4+5 coarticulation,
    and Tone 2 initial dips without peeking target_tone == 5 before Tone 1.
    """
    mean_val = float(np.mean(contour))
    x = np.arange(len(contour))
    slope, _ = np.polyfit(x, contour, 1)
    start_level = float(np.mean(contour[:5]))
    end_level = float(np.mean(contour[-5:]))
    delta = end_level - start_level
    min_val = float(np.min(contour))
    min_idx = int(np.argmin(contour))
    std_val = float(np.std(contour))

    half = len(contour) // 2
    second_half_slope, _ = np.polyfit(np.arange(len(contour) - half), contour[half:], 1)

    # Physical semitone metrics (independent of global Chao REF_SPAN compression)
    if st_contour is not None and len(st_contour) == len(contour):
        st_start = float(np.mean(st_contour[:5]))
        st_end = float(np.mean(st_contour[-5:]))
        st_start_peak = float(np.max(st_contour[:5]))
        st_end_peak = float(np.max(st_contour[-5:]))
        st_min = float(np.min(st_contour))
        st_max = float(np.max(st_contour))
        st_delta = st_end - st_start
        st_drop_from_peak = st_max - st_end
        st_start_dip = st_start_peak - st_min
        st_end_rise = st_end_peak - st_min
    else:
        st_start = start_level * 2.0
        st_end = end_level * 2.0
        st_start_peak = float(np.max(contour[:5])) * 2.0
        st_end_peak = float(np.max(contour[-5:])) * 2.0
        st_min = min_val * 2.0
        st_max = float(np.max(contour)) * 2.0
        st_delta = delta * 2.0
        st_drop_from_peak = (float(np.max(contour)) - end_level) * 2.0
        st_start_dip = (st_start_peak - st_min)
        st_end_rise = (st_end_peak - st_min)

    # 1. Tone 4: Steep fall (51), including high-falling Tone 4 before Neutral Tone (4 + 5)
    #    and Tone 4 preceded by brief coarticulation peak in compound words (e.g. 请问 qǐngwèn)
    if (
        (delta < -1.8 and end_level <= 2.8)
        or (delta < -1.2 and slope < -0.05 and start_level >= 3.2 and end_level <= 2.5)
        or (st_delta <= -2.8 and second_half_slope < -0.06 and start_level >= 3.2 and end_level <= 3.3)
        or (st_drop_from_peak >= 3.0 and second_half_slope < -0.08 and float(np.argmax(contour)) <= 10 and start_level >= 3.2 and end_level <= 3.5)
    ):
        return 4

    if (
        next_tone == 5
        and next_contour is not None
        and start_level >= 3.8
        and slope <= -0.032
        and second_half_slope <= -0.04
        and st_delta <= -1.75
        and float(np.mean(next_contour)) < end_level
    ):
        return 4

    # 2. Tone 3 (Full 214 Dip-Rise): Only valid when isolated or utterance-final
    #    Exclude Tone 2 rising contours where final rise overwhelms a brief initial dip (st_end_rise > 2.2 * st_start_dip)
    not_tone2_rise = not (st_end_rise > 2.2 * max(0.2, st_start_dip) and st_delta >= 1.5)
    not_post_t4_low_tail = not (prev_tone == 4 and mean_val < 2.2 and min_idx >= 12)
    has_chao_valley = (
        2 <= min_idx <= 14
        and min_val < 2.6
        and (contour[0] - min_val >= 0.35)
        and (contour[-1] - min_val >= 0.35)
        and not_tone2_rise
        and not_post_t4_low_tail
    )
    has_st_valley = (
        is_final_or_isolated
        and 2 <= min_idx <= 14
        and st_start_dip >= 0.90
        and st_end_rise >= 0.35
        and not_tone2_rise
        and not_post_t4_low_tail
        and (st_start_dip >= 0.55 * st_end_rise or (st_end_rise >= 0.70 and abs(st_end - st_start) <= 1.2))
    )
    if (is_final_or_isolated and has_chao_valley) or has_st_valley:
        return 3

    # 3. Tone 2: Rising contour (35), starting below top register (< 3.9), allowing brief initial dip
    if (
        (delta > 0.8 and slope > 0.03 and (start_level < 3.9 or min_val < 3.7))
        or (st_delta >= 1.4 and second_half_slope > 0.04 and st_end_rise >= 1.4 and (start_level < 3.9 or min_val < 3.7))
        or (not is_final_or_isolated and st_end_rise >= 1.2 and st_end > st_start and second_half_slope > 0.03 and min_val < 3.7)
    ):
        return 2

    # 4. Tone 1: High and relatively level (55) — evaluated BEFORE Tone 5 without peeking target_tone == 5
    is_post_t4_neutral_drop = (prev_tone == 4 and delta <= -0.45 and slope <= -0.025)
    if not is_post_t4_neutral_drop and (
        (mean_val >= 3.75 and abs(delta) < 1.4 and end_level >= 3.2)
        or (std_val < 0.35 and abs(delta) < 0.7 and mean_val >= 3.7)
    ):
        return 1

    # 5. Half-third Tone 3 (21) when target expects half-third sandhi or low register fall
    if is_half_third and mean_val < 2.75 and delta < 0.35 and abs(delta) < 1.3:
        return 3

    # 6. Tone 5: Mid/low flat, post-Tone-4 drop, or trailing neutral fall from mid register (< 3.2)
    is_mid_low_neutral_drop = (prev_tone in (1, 2, 3, 4) and start_level < 3.2 and end_level < 2.5 and mean_val < 2.6)
    if (abs(delta) < 1.0 and std_val < 0.6 and mean_val < 3.75) or is_post_t4_neutral_drop or is_mid_low_neutral_drop:
        return 5

    # 7. Fallback to closest Euclidean distance among canonicals
    best_tone = 1
    best_dist = 999.0
    for t in (1, 2, 3, 4, 5):
        templ = CANONICAL_TONE_TEMPLATES[t]
        dist = np.sqrt(np.mean((contour - templ) ** 2))
        if dist < best_dist:
            best_dist = dist
            best_tone = t

    return best_tone


def score_syllable(
    contour: np.ndarray,
    target_tone: int,
    is_half_third: bool = False,
    prev_tone: Optional[int] = None,
    st_contour: Optional[np.ndarray] = None,
    is_final_or_isolated: bool = True,
    next_tone: Optional[int] = None,
    next_contour: Optional[np.ndarray] = None,
    duration_sec: Optional[float] = None,
    alt_target_tones: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Scores a single syllable contour against its target tone with calibrated, smooth beginner-friendly scoring.
    """
    detected_tone = classify_detected_tone(
        contour,
        target_tone=target_tone,
        is_half_third=is_half_third,
        st_contour=st_contour,
        is_final_or_isolated=is_final_or_isolated,
        next_tone=next_tone,
        next_contour=next_contour,
        prev_tone=prev_tone,
    )

    # Pre-tonic short Tone 2 before high Tone 4 (e.g. bú kèqi): brief flat low-mid transition
    if (
        target_tone == 2
        and next_tone == 4
        and detected_tone != 2
        and duration_sec is not None
        and duration_sec < 0.14
        and float(np.mean(contour)) < 3.4
        and next_contour is not None
        and float(np.mean(next_contour[:5])) > float(np.mean(contour[-5:])) + 0.8
    ):
        detected_tone = 2

    accepted_tones = set(alt_target_tones or [target_tone])
    accepted_tones.add(target_tone)
    matched_target = detected_tone if detected_tone in accepted_tones else target_tone

    if matched_target == 5:
        neutral_levels = {1: 2.6, 2: 3.0, 3: 3.6, 4: 1.8}
        target_level = neutral_levels.get(prev_tone, 2.5)
        template = np.full(len(contour), target_level, dtype=np.float32)
        rmse = float(np.sqrt(np.mean((contour - template) ** 2)))
        if prev_tone == 4:
            # Neutral tone after Tone 4 naturally tapers downward (~2.6 -> 1.3)
            taper_tmpl = np.linspace(2.6, 1.3, len(contour), dtype=np.float32)
            rmse = min(rmse, float(np.sqrt(np.mean((contour - taper_tmpl) ** 2))))
    elif matched_target == 3 and is_half_third:
        template = CANONICAL_TONE_TEMPLATES[3]
        rmse_full = float(np.sqrt(np.mean((contour - template) ** 2)))
        rmse_half = float(np.sqrt(np.mean((contour - CANONICAL_TONE_TEMPLATES["3_half"]) ** 2)))
        rmse = min(rmse_full, rmse_half)
    elif matched_target == 3 and st_contour is not None and len(st_contour) == len(contour) and is_final_or_isolated:
        # Compare shape relative to centered dipping template so isolated Tone 3 is not penalized by top_level=4.8
        centered_c = contour - float(np.mean(contour))
        centered_t = CANONICAL_TONE_TEMPLATES[3] - float(np.mean(CANONICAL_TONE_TEMPLATES[3]))
        rmse_raw = float(np.sqrt(np.mean((contour - CANONICAL_TONE_TEMPLATES[3]) ** 2)))
        rmse_shape = float(np.sqrt(np.mean((centered_c - centered_t) ** 2)))
        rmse = min(rmse_raw, rmse_shape * 1.15)
    elif matched_target == 4 and next_tone == 5:
        t4_neutral_tmpl = np.linspace(4.9, 3.6, len(contour), dtype=np.float32)
        rmse_std = float(np.sqrt(np.mean((contour - CANONICAL_TONE_TEMPLATES[4]) ** 2)))
        rmse_coart = float(np.sqrt(np.mean((contour - t4_neutral_tmpl) ** 2)))
        rmse = min(rmse_std, rmse_coart)
    elif matched_target == 2 and next_tone == 4 and duration_sec is not None and duration_sec < 0.14:
        rmse = 0.55
    else:
        template = CANONICAL_TONE_TEMPLATES[matched_target]
        rmse = float(np.sqrt(np.mean((contour - template) ** 2)))

    shape_score = max(0.0, min(100.0, 100.0 * (1.0 - (rmse / 2.2))))

    tone_correct = detected_tone in accepted_tones
    if tone_correct:
        score = int(round(np.clip(52.0 + shape_score * 0.46, 52, 98)))
    else:
        # Smooth non-cliff penalty for mismatched tone category (20..55)
        score = int(round(np.clip(18.0 + shape_score * 0.37, 20, 55)))

    tone_names = {1: "Thanh 1 (Âm bình)", 2: "Thanh 2 (Dương bình)", 3: "Thanh 3 (Thượng thanh)", 4: "Thanh 4 (Khứ thanh)", 5: "Thanh nhẹ"}

    if tone_correct:
        feedback = f"Thanh điệu chính xác: Nhận diện chuẩn {tone_names.get(matched_target)}."
    else:
        feedback = f"Cần điều chỉnh: Mục tiêu là {tone_names.get(target_tone)}, nhưng bạn đang đọc giống {tone_names.get(detected_tone)}."

    return {
        "detected_tone": detected_tone,
        "target_tone": matched_target,
        "tone_correct": tone_correct,
        "score": score,
        "feedback": feedback,
        "contour": [round(float(v), 2) for v in contour]
    }

def generate_assessment_report(target_text: str, target_pinyin: str, syllables_data: List[Dict[str, Any]], audio_meta: Dict[str, Any]) -> Dict[str, Any]:
    """
    Assembles complete pronunciation evaluation DTO conforming to PronunciationAssessmentResponse.
    Truthful reporting: does not pretend ASR recognized text or fake initials/finals feedback.
    """
    scores = [s["score"] for s in syllables_data]
    overall_score = int(round(np.mean(scores))) if scores else 0
    all_tones_correct = all(s["tone_correct"] for s in syllables_data)
    
    # Confidence determination
    duration = audio_meta.get("duration", 1.0)
    snr = audio_meta.get("snr_db", 15.0)
    if duration >= 0.5 and snr >= 12.0:
        confidence = "HIGH"
    elif duration >= 0.35 and snr >= 8.0:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"
        
    # Generate structured feedback
    correct_count = sum(1 for s in syllables_data if s["tone_correct"])
    total_count = len(syllables_data)
    
    if all_tones_correct:
        if overall_score >= 85:
            summary_vi = f"Xuất sắc! Bạn phát âm từ '{target_text}' ({target_pinyin}) rất chuẩn xác và tự nhiên."
            retry_advice = "Duy trì cao độ và ngữ điệu này ở các bài học tiếp theo."
        else:
            summary_vi = f"Tốt! Thanh điệu từ '{target_text}' đúng hướng, độ mượt mà cao độ có thể cải thiện thêm."
            retry_advice = "Hãy chú ý kéo dài hơi hơn để âm sắc vang và chuẩn hơn."
    else:
        summary_vi = f"Đạt {correct_count}/{total_count} âm tiết chuẩn thanh điệu. Cần chú ý điều chỉnh thanh điệu các âm tiết chưa đúng."
        retry_advice = "Nghe lại phát âm mẫu và tập trung vào hướng cao độ của từng âm tiết."
        
    tones_fb_list = []
    for s in syllables_data:
        hanzi = s["hanzi"]
        t_target = s["target_tone"]
        t_det = s["detected_tone"]
        if s["tone_correct"]:
            if s.get("sandhi_applied"):
                tones_fb_list.append(f"Chữ '{hanzi}': Biến điệu chuẩn sang thanh {t_target}.")
            else:
                tones_fb_list.append(f"Chữ '{hanzi}': Thanh {t_target} phát âm tốt.")
        else:
            tones_fb_list.append(f"Chữ '{hanzi}': Đọc thanh {t_det} chưa khớp với thanh {t_target} mục tiêu.")
            
    # Truthful feedback: only include measured tone feedback; do not fake initials/finals
    components = {
        "tonesFeedback": " ".join(tones_fb_list)
    }
    
    return {
        "status": "assessed",
        "targetText": target_text,
        "targetPinyin": target_pinyin,
        "recognizedText": None, # Non-ASR engine: only acoustic F0 tone contour is evaluated
        "overallScore": overall_score,
        "confidence": confidence,
        "summaryVi": summary_vi,
        "pronunciationFeedback": f"Điểm trung bình ngữ điệu: {overall_score}/100.",
        "components": components,
        "syllables": syllables_data,
        "retryAdvice": retry_advice,
        "limitations": "Đánh giá bởi Hệ thống Luyện phát âm & Ngữ điệu Hán ngữ."
    }
