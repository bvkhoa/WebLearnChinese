import io
import sys
import math
import numpy as np
import soundfile as sf

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

from app.core.tone_sandhi import parse_target_syllables
from app.core.audio_gate import decode_audio_to_mono_16k, inspect_audio_quality, normalize_pcm_for_analysis
from app.core.pitch_tracker import extract_f0_contour, normalize_to_chao_scale, segment_and_interpolate_syllables
from app.core.evaluator import score_syllable, generate_assessment_report

def test_sandhi_rules():
    print("Testing Tone Sandhi rules...")
    # 1. 3 + 3 -> 2 + 3
    nihao = parse_target_syllables("你好", "nǐ hǎo")
    assert nihao[0]["target_tone"] == 2, f"Expected 2 for 你, got {nihao[0]['target_tone']}"
    assert nihao[1]["target_tone"] == 3, f"Expected 3 for 好, got {nihao[1]['target_tone']}"
    print("  [PASS] 你好 (3+3 -> 2+3)")

    # 2. 不 + 4 -> 2
    budui = parse_target_syllables("不对", "bù duì")
    assert budui[0]["target_tone"] == 2, f"Expected 2 for 不, got {budui[0]['target_tone']}"
    print("  [PASS] 不对 (不+4 -> 2)")

    # 3. 不 + 1 -> 4
    bugao = parse_target_syllables("不高", "bù gāo")
    assert bugao[0]["target_tone"] == 4, f"Expected 4 for 不, got {bugao[0]['target_tone']}"
    print("  [PASS] 不高 (不+1 -> 4)")

    # 4. 一 + 4 -> 2
    yige = parse_target_syllables("一个", "yī gè")
    assert yige[0]["target_tone"] == 2, f"Expected 2 for 一, got {yige[0]['target_tone']}"
    print("  [PASS] 一个 (一+4 -> 2)")

    # 5. 一 + 1 -> 4
    yitian = parse_target_syllables("一天", "yī tiān")
    assert yitian[0]["target_tone"] == 4, f"Expected 4 for 一, got {yitian[0]['target_tone']}"
    print("  [PASS] 一天 (一+1 -> 4)")

    # 6. 看一看 -> neutral
    kanyikan = parse_target_syllables("看一看", "kàn yī kàn")
    assert kanyikan[1]["target_tone"] == 5, f"Expected 5 for 一, got {kanyikan[1]['target_tone']}"
    print("  [PASS] 看一看 (一 between verbs -> 5)")

def test_audio_gates():
    print("Testing Audio Quality Gates...")
    sr = 16000

    # 1. Too short
    short_pcm = np.zeros(int(0.2 * sr), dtype=np.float32)
    q = inspect_audio_quality(short_pcm, sr)
    assert not q["scorable"] and q["status"] == "not_scorable"
    print("  [PASS] Short audio rejected (< 0.35s)")

    # 2. Silence / Faint Mic Hiss
    silence_pcm = np.random.normal(0, 0.001, int(1.0 * sr)).astype(np.float32)
    q = inspect_audio_quality(silence_pcm, sr)
    assert not q["scorable"] and q["status"] == "not_scorable"
    print("  [PASS] Silence rejected (RMS < 0.012, Peak < 0.04)")

    # 3. Ambient Fan Noise / Continuous Mic Hum (Low dynamic range)
    fan_noise_pcm = (np.random.normal(0, 0.015, int(1.0 * sr)) + 0.01 * np.sin(2 * np.pi * 60 * np.linspace(0, 1.0, int(1.0 * sr)))).astype(np.float32)
    q = inspect_audio_quality(fan_noise_pcm, sr)
    assert not q["scorable"] and q["status"] == "not_scorable"
    print("  [PASS] Ambient fan / hum noise rejected (Low dynamic range contrast)")

    # 4. Clipping
    clipped_pcm = np.random.normal(0, 0.3, int(1.0 * sr)).astype(np.float32)
    clipped_pcm[:int(0.05 * len(clipped_pcm))] = 1.0 # 5% clipping
    q = inspect_audio_quality(clipped_pcm, sr)
    assert not q["scorable"] and q["status"] == "not_scorable"
    print("  [PASS] Clipping rejected (> 2% clipping)")

    # 5. Quiet short 1-syllable laptop mic utterance padded inside 3.2s clip must PASS + normalize cleanly
    n_total = int(3.2 * sr)
    quiet_short = np.random.normal(0, 0.0008, n_total).astype(np.float32)
    t_syl = np.linspace(0, 0.24, int(0.24 * sr), endpoint=False)
    syl_wave = (0.020 * np.sin(2 * np.pi * 190.0 * t_syl) + 0.012 * np.sin(2 * np.pi * 380.0 * t_syl)) * np.hanning(len(t_syl))
    s_idx = int(1.3 * sr)
    quiet_short[s_idx:s_idx + len(t_syl)] += syl_wave.astype(np.float32)
    q_quiet = inspect_audio_quality(quiet_short, sr)
    assert q_quiet["scorable"], f"Quiet short laptop mic recording wrongly rejected: {q_quiet}"
    norm_quiet = normalize_pcm_for_analysis(quiet_short)
    assert float(np.max(np.abs(norm_quiet))) >= 0.40, "Expected normalize_pcm_for_analysis to boost quiet voice"
    print("  [PASS] Quiet short laptop mic utterance accepted & normalized cleanly")

def test_audio_pipeline():
    print("Testing End-to-End Synthetic Speech Evaluation...")
    sr = 16000
    dur = 0.8
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    
    # Generate rising pitch (Tone 2)
    f0_curve = np.linspace(150, 250, len(t))
    phase = 2 * np.pi * np.cumsum(f0_curve) / sr
    audio_pcm = 0.5 * np.sin(phase) + 0.25 * np.sin(2 * phase)
    # Add envelope
    env = np.hanning(len(audio_pcm))
    audio_pcm = (audio_pcm * env).astype(np.float32)
    
    # Save as in-memory WAV
    buf = io.BytesIO()
    sf.write(buf, audio_pcm, sr, format='WAV')
    raw_bytes = buf.getvalue()
    
    pcm, decoded_sr = decode_audio_to_mono_16k(raw_bytes)
    assert len(pcm) > 0
    
    q = inspect_audio_quality(pcm, decoded_sr)
    assert q["scorable"]
    
    syllables = parse_target_syllables("茶", "chá") # Tone 2
    times, f0, voiced = extract_f0_contour(pcm, decoded_sr)
    chao = normalize_to_chao_scale(f0, voiced)
    contours = segment_and_interpolate_syllables(chao, voiced, len(syllables))
    
    res = score_syllable(contours[0], syllables[0]["target_tone"])
    assert res["detected_tone"] == 2, f"Expected detected tone 2 for rising chirp, got {res['detected_tone']}"
    assert res["tone_correct"] == True
    assert res["score"] >= 75
    
    report = generate_assessment_report("茶", "chá", [{**syllables[0], **res}], q)
    assert report["status"] == "assessed"
    assert report["overallScore"] >= 75
    # Truthful reporting contract check
    assert report.get("recognizedText") is None, "Should not fake recognizedText when non-ASR"
    assert "initialsFeedback" not in report.get("components", {}), "Should not fake initialsFeedback"
    assert "finalsFeedback" not in report.get("components", {}), "Should not fake finalsFeedback"
    assert "tonesFeedback" in report.get("components", {})
    print("  [PASS] End-to-End Evaluation of '茶' (Tone 2 correctly recognized, truthful non-ASR contract)")

def test_flat_tone_1_probe():
    print("Testing Tone 1 Flat Pitch Probes across vocal registers (Male 130Hz, Female 220Hz, Child 330Hz)...")
    sr = 16000
    dur = 0.8
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    
    # Test pitches representing male (130Hz), female (220Hz), and child (330Hz)
    test_freqs = [(130.0, "Male 130Hz"), (220.0, "Female 220Hz"), (330.0, "Child 330Hz")]
    
    for freq, label in test_freqs:
        phase = 2 * np.pi * freq * t
        audio_pcm = 0.5 * np.sin(phase) + 0.25 * np.sin(2 * phase)
        env = np.hanning(len(audio_pcm))
        audio_pcm = (audio_pcm * env).astype(np.float32)
        
        buf = io.BytesIO()
        sf.write(buf, audio_pcm, sr, format='WAV')
        pcm, decoded_sr = decode_audio_to_mono_16k(buf.getvalue())
        
        q = inspect_audio_quality(pcm, decoded_sr)
        assert q["scorable"], f"Audio gate rejected flat signal {label}: {q}"
        
        times, f0, voiced = extract_f0_contour(pcm, decoded_sr)
        assert np.sum(voiced) >= 10, f"Should have plenty of voiced frames for {label}"
        
        chao = normalize_to_chao_scale(f0, voiced)
        contours = segment_and_interpolate_syllables(chao, voiced, 1)
        
        # Must detect Tone 1 and NOT Tone 3!
        res = score_syllable(contours[0], 1)
        assert res["detected_tone"] == 1, f"Expected Tone 1 for {label}, but got Tone {res['detected_tone']}"
        assert res["tone_correct"] is True, f"Tone 1 should be scored correct for {label}"
        assert res["score"] >= 80, f"Expected high score for Tone 1 {label}, got {res['score']}"
        print(f"  [PASS] {label} correctly classified as Tone 1 (score={res['score']}, detected_tone={res['detected_tone']})")

def test_all_tones_synthetic():
    print("Testing Synthetic Shapes for all Mandarin Tones (1, 2, 3, 4, 5)...")
    sr = 16000
    dur = 0.8
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)

    # Tone 1: Natural human Tone 1 with gentle pitch declination (238 Hz -> 208 Hz, ~2.3 st drift)
    # Must NOT be misclassified as Tone 4!
    f1_drift = np.linspace(238, 208, len(t))
    p1 = (0.5 * np.sin(2 * np.pi * np.cumsum(f1_drift) / sr) * np.hanning(len(t))).astype(np.float32)
    _, f0_1, v_1 = extract_f0_contour(p1, sr)
    chao_1 = normalize_to_chao_scale(f0_1, v_1)
    c1 = segment_and_interpolate_syllables(chao_1, v_1, 1)[0]
    res1 = score_syllable(c1, 1)
    assert res1["detected_tone"] == 1, f"Expected Tone 1 for natural declination, got Tone {res1['detected_tone']}"
    assert res1["tone_correct"] is True
    assert res1["score"] >= 80
    print(f"  [PASS] Natural Tone 1 with 2.3st declination classified correctly (score={res1['score']})")

    # Tone 4: Falling pitch (320 Hz -> 150 Hz)
    f4 = np.linspace(320, 150, len(t))
    p4 = (0.5 * np.sin(2 * np.pi * np.cumsum(f4) / sr) * np.hanning(len(t))).astype(np.float32)
    times, f0, voiced = extract_f0_contour(p4, sr)
    chao = normalize_to_chao_scale(f0, voiced)
    c4 = segment_and_interpolate_syllables(chao, voiced, 1)[0]
    res4 = score_syllable(c4, 4)
    assert res4["detected_tone"] == 4, f"Expected Tone 4, got {res4['detected_tone']}"
    assert res4["tone_correct"] is True
    print(f"  [PASS] Tone 4 correctly classified (score={res4['score']})")

    # Tone 2: Rising pitch (180 Hz -> 280 Hz)
    f2 = np.linspace(180, 280, len(t))
    p2 = (0.5 * np.sin(2 * np.pi * np.cumsum(f2) / sr) * np.hanning(len(t))).astype(np.float32)
    _, f0_2, v_2 = extract_f0_contour(p2, sr)
    chao_2 = normalize_to_chao_scale(f0_2, v_2)
    c2 = segment_and_interpolate_syllables(chao_2, v_2, 1)[0]
    res2 = score_syllable(c2, 2)
    assert res2["detected_tone"] == 2, f"Expected Tone 2, got {res2['detected_tone']}"
    assert res2["tone_correct"] is True
    print(f"  [PASS] Tone 2 correctly classified (score={res2['score']})")

    # Tone 3: Canonical 214 dip-rise (starts mid-low 200 Hz, dips to 140 Hz, rises to 240 Hz)
    # Must NOT be misclassified as Tone 2!
    t_half = dur / 2.0
    f3_dip = np.where(t < t_half,
                      200.0 - 60.0 * (t / t_half),
                      140.0 + 100.0 * ((t - t_half) / t_half))
    p3 = (0.5 * np.sin(2 * np.pi * np.cumsum(f3_dip) / sr) * np.hanning(len(t))).astype(np.float32)
    times, f0, voiced = extract_f0_contour(p3, sr)
    chao = normalize_to_chao_scale(f0, voiced)
    c3 = segment_and_interpolate_syllables(chao, voiced, 1)[0]
    res3 = score_syllable(c3, 3)
    assert res3["detected_tone"] == 3, f"Expected Tone 3 (214 dip-rise), got Tone {res3['detected_tone']}"
    assert res3["tone_correct"] is True
    print(f"  [PASS] Tone 3 canonical 214 dip-rise correctly classified (score={res3['score']})")

    # Tone 5: Neutral tone after Tone 4 (bàba 2nd syl at low pitch ~1.8)
    c_neutral_after_4 = np.full(20, 1.8, dtype=np.float32)
    res_n4 = score_syllable(c_neutral_after_4, 5, prev_tone=4)
    assert res_n4["detected_tone"] == 5, f"Expected Tone 5 after Tone 4, got Tone {res_n4['detected_tone']}"
    assert res_n4["tone_correct"] is True
    assert res_n4["score"] >= 80, f"Expected high score for neutral tone after 4, got {res_n4['score']}"
    print(f"  [PASS] Tone 5 neutral tone after Tone 4 correctly classified (score={res_n4['score']})")

    # Tone 5: Neutral tone after Tone 1 (māma 2nd syl at mid-low pitch ~2.6)
    c_neutral_after_1 = np.full(20, 2.6, dtype=np.float32)
    res_n1 = score_syllable(c_neutral_after_1, 5, prev_tone=1)
    assert res_n1["detected_tone"] == 5, f"Expected Tone 5 after Tone 1, got Tone {res_n1['detected_tone']}"
    assert res_n1["tone_correct"] is True
    assert res_n1["score"] >= 80
    print(f"  [PASS] Tone 5 neutral tone after Tone 1 correctly classified (score={res_n1['score']})")

def test_vad_syllable_segmentation():
    print("Testing VAD-aware Syllable Segmentation with silence gap and noise click...")
    sr = 16000
    # Two syllables of 0.35s each, separated by 0.15s of silence
    f1 = np.full(int(0.35 * sr), 240.0)
    p1 = 2 * np.pi * np.cumsum(f1) / sr
    syl1 = (0.5 * np.sin(p1) * np.hanning(len(f1))).astype(np.float32)
    silence = np.zeros(int(0.15 * sr), dtype=np.float32)
    f2 = np.linspace(160, 240, int(0.35 * sr))
    p2 = 2 * np.pi * np.cumsum(f2) / sr
    syl2 = (0.5 * np.sin(p2) * np.hanning(len(f2))).astype(np.float32)
    
    # Prepend a 40ms noise click (extraneous blip)
    noise_click = (0.1 * np.sin(2 * np.pi * 300.0 * np.linspace(0, 0.04, int(0.04 * sr))) * np.hanning(int(0.04 * sr))).astype(np.float32)
    leading_gap = np.zeros(int(0.08 * sr), dtype=np.float32)
    multi_syl_audio = np.concatenate([noise_click, leading_gap, syl1, silence, syl2])
    
    times, f0, voiced = extract_f0_contour(multi_syl_audio, sr)
    chao = normalize_to_chao_scale(f0, voiced)
    contours = segment_and_interpolate_syllables(chao, voiced, 2)
    assert len(contours) == 2, f"Expected 2 syllable contours, got {len(contours)}"
    # Syllable 1 should be flat (Tone 1)
    res1 = score_syllable(contours[0], 1)
    assert res1["detected_tone"] == 1, f"Expected Tone 1 for first syllable, got {res1['detected_tone']}"
    # Syllable 2 should be rising (Tone 2)
    res2 = score_syllable(contours[1], 2)
    assert res2["detected_tone"] == 2, f"Expected Tone 2 for second syllable, got {res2['detected_tone']}"
    print("  [PASS] VAD segmented two syllables accurately across silence gap and rejected leading click")

def test_unspaced_database_pinyin():
    print("Testing Database Concatenated & Numbered Pinyin Parsing...")
    import unicodedata

    # 1. àihào (爱好) -> 2 syllables, tones 4 & 4
    aihao = parse_target_syllables("爱好", "àihào")
    assert len(aihao) == 2, f"Expected 2 syllables, got {len(aihao)}"
    assert aihao[0]["clean_pinyin"] == "ai" and aihao[0]["target_tone"] == 4
    assert aihao[1]["clean_pinyin"] == "hao" and aihao[1]["target_tone"] == 4
    print("  [PASS] '爱好' with unspaced 'àihào' parsed correctly (4 + 4)")

    # 2. NFD Unicode decomposed pinyin
    nfd_pinyin = unicodedata.normalize('NFD', 'àihào')
    aihao_nfd = parse_target_syllables("爱好", nfd_pinyin)
    assert len(aihao_nfd) == 2
    assert aihao_nfd[0]["target_tone"] == 4 and aihao_nfd[1]["target_tone"] == 4
    print("  [PASS] '爱好' with NFD Unicode decomposed 'àihào' normalized and parsed correctly")

    # 3. bàba (爸爸) -> 2 syllables, tone 4 & neutral tone 5 preserved!
    baba = parse_target_syllables("爸爸", "bàba")
    assert len(baba) == 2, f"Expected 2 syllables, got {len(baba)}"
    assert baba[0]["clean_pinyin"] == "ba" and baba[0]["target_tone"] == 4
    assert baba[1]["clean_pinyin"] == "ba" and baba[1]["target_tone"] == 5, f"Expected neutral tone 5 for 2nd ba, got {baba[1]['target_tone']}"
    print("  [PASS] '爸爸' with unspaced 'bàba' preserved neutral tone 5 on second syllable")

    # 4. Numbered pinyin: xie4xie (谢谢) -> tone 4 & neutral tone 5
    xiexie_num = parse_target_syllables("谢谢", "xie4xie")
    assert len(xiexie_num) == 2
    assert xiexie_num[0]["target_tone"] == 4 and xiexie_num[1]["target_tone"] == 5
    print("  [PASS] '谢谢' with numbered 'xie4xie' parsed without tone reversal")

    # 5. Tone sandhi before neutral tone: 一个 (yīge) -> 2 + 5
    yige = parse_target_syllables("一个", "yīge")
    assert len(yige) == 2
    assert yige[0]["target_tone"] == 2, f"Expected Tone 2 for 一 before neutral 个 (ge4), got {yige[0]['target_tone']}"
    print("  [PASS] '一个' with neutral 'yīge' applied Tone 2 sandhi for '一'")

    # 6. Tone sandhi before neutral tone: 不是 (bùshi) -> 2 + 5
    bushi = parse_target_syllables("不是", "bùshi")
    assert len(bushi) == 2
    assert bushi[0]["target_tone"] == 2, f"Expected Tone 2 for 不 before neutral 是 (shi4), got {bushi[0]['target_tone']}"
    print("  [PASS] '不是' with neutral 'bùshi' applied Tone 2 sandhi for '不'")

    # 7. diànshìjī (电视机) -> 3 syllables, tones 4, 4, 1
    dianshiji = parse_target_syllables("电视机", "diànshìjī")
    assert len(dianshiji) == 3, f"Expected 3 syllables, got {len(dianshiji)}"
    assert dianshiji[0]["target_tone"] == 4
    assert dianshiji[1]["target_tone"] == 4
    assert dianshiji[2]["target_tone"] == 1
    print("  [PASS] '电视机' with unspaced 'diànshìjī' parsed correctly (4 + 4 + 1)")

def test_f0_voiced_gate():
    print("Testing F0 Voiced Frames Gate (< 3 frames rejected)...")
    f0 = np.zeros(20, dtype=np.float32)
    voiced = np.zeros(20, dtype=bool)
    # Only 2 voiced frames
    voiced[5:7] = True
    f0[5:7] = 200.0
    chao = normalize_to_chao_scale(f0, voiced)
    assert np.all(chao == 0.0), "Should return zeros when voiced frames < 3"
    print("  [PASS] normalize_to_chao_scale returns zeros on insufficient voiced frames (< 3)")

def test_async_endpoint():
    print("Testing FastAPI evaluate_reading handler directly (Offline & Hybrid modes)...")
    import asyncio
    import json
    import os
    from fastapi import UploadFile
    from app.main import evaluate_reading

    async def _run():
        old_enabled = os.environ.get("AZURE_SPEECH_ENABLED")
        try:
            # 1. Test offline local DSP mode explicitly
            os.environ["AZURE_SPEECH_ENABLED"] = "false"
            sr, dur = 16000, 0.8
            t = np.linspace(0, dur, int(sr * dur), endpoint=False)
            audio_pcm = (0.5 * np.sin(2 * np.pi * 220.0 * t) * np.hanning(int(sr * dur))).astype(np.float32)
            buf = io.BytesIO()
            sf.write(buf, audio_pcm, sr, format='WAV')
            
            upload = UploadFile(filename='test.wav', file=io.BytesIO(buf.getvalue()))
            resp = await evaluate_reading(audio=upload, targetText='妈', expectedPinyin='mā')
            data = json.loads(resp.body.decode('utf-8'))
            assert data['status'] == 'assessed'
            assert data['overallScore'] >= 80
            assert data['syllables'][0]['detected_tone'] == 1
            assert data.get('recognizedText') is None
            assert 'initialsFeedback' not in data.get('components', {})
        finally:
            if old_enabled is None:
                os.environ.pop("AZURE_SPEECH_ENABLED", None)
            else:
                os.environ["AZURE_SPEECH_ENABLED"] = old_enabled

    asyncio.run(_run())
    print("  [PASS] FastAPI evaluate_reading handler passed end-to-end")

def test_azure_hybrid_assessor():
    print("Testing Azure Speech AI Hybrid Assessor & Phoneme Decomposition...")
    import base64
    import json
    from app.core.azure_assessor import (
        split_pinyin_initial_final,
        build_pronunciation_assessment_header,
        pcm_to_wav_16k_bytes,
        merge_azure_and_local_assessment
    )

    # 1. Pinyin initial/final decomposition
    assert split_pinyin_initial_final("zhuang") == ("zh", "uang")
    assert split_pinyin_initial_final("qing") == ("q", "ing")
    assert split_pinyin_initial_final("hao") == ("h", "ao")
    assert split_pinyin_initial_final("ai") == ("", "ai")
    print("  [PASS] Pinyin Initial/Final splitter handles digraphs, monographs, and zero-initials")

    # 2. Base64 Pronunciation-Assessment header
    b64_hdr = build_pronunciation_assessment_header("你好")
    decoded_hdr = json.loads(base64.b64decode(b64_hdr).decode("utf-8"))
    assert decoded_hdr["ReferenceText"] == "你好"
    assert decoded_hdr["Granularity"] == "Phoneme"
    assert decoded_hdr["GradingSystem"] == "HundredMark"
    print("  [PASS] Azure Pronunciation-Assessment Base64 UTF-8 header verified")

    # 3. In-memory WAV conversion
    pcm_sample = np.zeros(8000, dtype=np.float32)
    wav_bytes = pcm_to_wav_16k_bytes(pcm_sample, 16000)
    assert wav_bytes[:4] == b"RIFF" and len(wav_bytes) > 16000
    print("  [PASS] In-memory PCM to 16kHz 16-bit WAV conversion verified (Zero-Storage)")

    # 4. Merge high-accuracy Azure response with local Chao 5-Scale syllables
    syllables = parse_target_syllables("你好", "nǐ hǎo")
    local_evaluated = [
        {**syllables[0], "detected_tone": 2, "tone_correct": True, "score": 90, "feedback": "OK", "contour": [3.0]*20},
        {**syllables[1], "detected_tone": 3, "tone_correct": True, "score": 88, "feedback": "OK", "contour": [2.0]*20}
    ]
    mock_azure_success = {
        "RecognitionStatus": "Success",
        "NBest": [{
            "Confidence": 0.95,
            "Display": "你好。",
            "AccuracyScore": 93.0,
            "FluencyScore": 96.0,
            "CompletenessScore": 100.0,
            "PronScore": 94.0,
            "Words": [
                {
                    "Word": "你",
                    "AccuracyScore": 95.0,
                    "ErrorType": "None",
                    "Phonemes": [
                        {"Phoneme": "n", "AccuracyScore": 96.0},
                        {"Phoneme": "i 3", "AccuracyScore": 94.0}
                    ]
                },
                {
                    "Word": "好",
                    "AccuracyScore": 91.0,
                    "ErrorType": "None",
                    "Phonemes": [
                        {"Phoneme": "h", "AccuracyScore": 92.0},
                        {"Phoneme": "au 3", "AccuracyScore": 90.0}
                    ]
                }
            ]
        }]
    }
    merged = merge_azure_and_local_assessment("你好", "nǐ hǎo", local_evaluated, {"snr_db": 18.0}, mock_azure_success)
    assert merged is not None
    assert merged["status"] == "assessed"
    assert merged["recognizedText"] == "你好"
    assert merged["overallScore"] >= 85
    assert merged["confidence"] == "HIGH"
    assert "initialsFeedback" in merged["components"] and "94/100" in merged["components"]["initialsFeedback"]
    assert "finalsFeedback" in merged["components"] and "92/100" in merged["components"]["finalsFeedback"]
    assert "tonesFeedback" in merged["components"]
    print("  [PASS] Hybrid Azure + Local Chao-5-Scale fusion populates recognizedText, initials, finals, and tones")

    # 5. Mispronunciation guard (< 45 score -> SM-2 Rating 1 Requeue)
    mock_azure_mispronounced = {
        "RecognitionStatus": "Success",
        "NBest": [{
            "Confidence": 0.60,
            "Display": "米号",
            "AccuracyScore": 30.0,
            "FluencyScore": 50.0,
            "CompletenessScore": 0.0,
            "PronScore": 32.0,
            "Words": [
                {"Word": "你", "AccuracyScore": 30.0, "ErrorType": "Mispronunciation", "Phonemes": []},
                {"Word": "好", "AccuracyScore": 30.0, "ErrorType": "Mispronunciation", "Phonemes": []}
            ]
        }]
    }
    merged_low = merge_azure_and_local_assessment("你好", "nǐ hǎo", local_evaluated, {"snr_db": 15.0}, mock_azure_mispronounced)
    assert merged_low is not None
    assert merged_low["overallScore"] < 45, f"Expected < 45 for mispronounced word, got {merged_low['overallScore']}"
    print("  [PASS] Mispronunciation guard caps score < 45 to trigger SM-2 Rating 1 (Requeue)")


def test_remediated_speech_invariants():
    print("Testing Remediated Speech Engine Invariants (Sandhi, Gate, YIN, Evaluator, DP, Hybrid Unavailable)...")
    import io
    import json
    import os
    import urllib.request
    import json
    from unittest.mock import patch
    from app.core.evaluator import classify_detected_tone
    from app.core.azure_assessor import (
        score_initial_similarity,
        call_groq_whisper_pronunciation_api,
        merge_azure_and_local_assessment,
        assess_with_azure_hybrid,
    )

    # 1. Tone sandhi fixes: variants, '/', 'ü' -> 'v', erhua, 不 neutral, 一 exceptions
    rad_var = parse_target_syllables("人(亻)", "rén")
    assert len(rad_var) == 1 and rad_var[0]["hanzi"] == "人" and rad_var[0]["target_tone"] == 2
    slash_var = parse_target_syllables("玉(王/玊)", "yù/sù")
    assert len(slash_var) == 1 and slash_var[0]["hanzi"] == "玉" and slash_var[0]["target_tone"] == 4
    slash_py = parse_target_syllables("好", "hǎo/hào")
    assert slash_py[0]["target_tone"] == 3
    v_neutral = parse_target_syllables("女", "lü")
    assert v_neutral[0]["clean_pinyin"] == "lv" and v_neutral[0]["target_tone"] == 5

    wanr = parse_target_syllables("玩儿", "wánr")
    assert len(wanr) == 1 and wanr[0]["hanzi"] == "玩儿" and wanr[0]["clean_pinyin"] == "wanr"
    wanr_apos = parse_target_syllables("玩儿", "wán'r")
    assert len(wanr_apos) == 1 and wanr_apos[0]["hanzi"] == "玩儿" and wanr_apos[0]["clean_pinyin"] == "wanr"
    yidianr = parse_target_syllables("一点儿", "yīdiǎnr")
    assert len(yidianr) == 2 and yidianr[1]["hanzi"] == "点儿" and yidianr[1]["clean_pinyin"] == "dianr"
    yidianr_apos = parse_target_syllables("一点儿", "yī diǎn'r")
    assert len(yidianr_apos) == 2 and yidianr_apos[1]["hanzi"] == "点儿" and yidianr_apos[1]["clean_pinyin"] == "dianr"
    yinhang_empty = parse_target_syllables("银行", "")
    assert len(yinhang_empty) == 2 and yinhang_empty[1]["clean_pinyin"] == "hang", f"Expected hang for 银行 with empty pinyin, got {yinhang_empty}"
    nver = parse_target_syllables("女儿", "nǚ'ér")
    assert len(nver) == 2 and nver[0]["clean_pinyin"] == "nv" and nver[1]["clean_pinyin"] == "er"

    duibuqi = parse_target_syllables("对不起", "duìbuqǐ")
    assert duibuqi[1]["target_tone"] == 5, f"Expected neutral 不 in 对不起, got {duibuqi[1]['target_tone']}"
    chabuduo = parse_target_syllables("差不多", "chàbuduō")
    assert chabuduo[1]["target_tone"] == 5, f"Expected neutral 不 in 差不多, got {chabuduo[1]['target_tone']}"

    xingqiyi = parse_target_syllables("星期一", "xīngqīyī")
    assert xingqiyi[2]["target_tone"] == 1
    chuyi = parse_target_syllables("初一", "chūyī")
    assert chuyi[1]["target_tone"] == 1
    yiyue = parse_target_syllables("一月", "yīyuè")
    assert yiyue[0]["target_tone"] == 1
    yibai = parse_target_syllables("一百", "yībǎi")
    assert yibai[0]["target_tone"] == 4
    print("  [PASS] Sandhi invariants (variants, '/', ü->v, erhua, neutral 不, 一 exceptions)")

    # 2. Continuous sustained speech must pass audio gate; fan noise still fails
    sr = 16000
    t = np.linspace(0, 0.9, int(0.9 * sr), endpoint=False)
    continuous_speech = (0.18 * np.sin(2 * np.pi * 180.0 * t) + 0.12 * np.sin(2 * np.pi * 360.0 * t)).astype(np.float32)
    q_cont = inspect_audio_quality(continuous_speech, sr)
    assert q_cont["scorable"], f"Continuous speech rejected: {q_cont}"
    _, f0_cont, v_cont = extract_f0_contour(continuous_speech, sr)
    assert np.sum(v_cont) >= 20, "Continuous speech should have voiced YIN frames"
    print("  [PASS] Audio gate & YIN accept continuous voiced speech without silence gaps")

    # 3. YIN octave safety when 2nd harmonic is stronger than fundamental (140 Hz + strong 280 Hz)
    t_oct = np.linspace(0, 0.6, int(0.6 * sr), endpoint=False)
    strong_h2_pcm = (
        (0.25 * np.sin(2 * np.pi * 140.0 * t_oct) + 0.50 * np.sin(2 * np.pi * 280.0 * t_oct))
        * np.hanning(len(t_oct))
    ).astype(np.float32)
    _, f0_oct, v_oct = extract_f0_contour(strong_h2_pcm, sr)
    med_f0 = float(np.median(f0_oct[v_oct]))
    assert 130.0 <= med_f0 <= 150.0, f"Expected YIN F0 ~140Hz (no octave jump to 280Hz), got {med_f0:.1f}Hz"
    print(f"  [PASS] YIN resisted octave jump on strong-H2 harmonic signal ({med_f0:.1f} Hz)")

    # 4. Evaluator: no target_tone==5 peek before Tone 1; no mean(contour) self-comparison; is_half_third forwarded
    high_flat = np.full(20, 4.6, dtype=np.float32)
    assert classify_detected_tone(high_flat, target_tone=5) == 1, "High flat 4.6 must classify as Tone 1 even when target_tone=5"
    res_iso_n = score_syllable(high_flat, target_tone=5, prev_tone=None)
    assert res_iso_n["tone_correct"] is False and res_iso_n["score"] < 40, f"Isolated neutral self-matched high pitch: {res_iso_n}"
    low_half_third = np.linspace(2.2, 1.5, 20, dtype=np.float32)
    assert classify_detected_tone(low_half_third, target_tone=3, is_half_third=True) == 3
    print("  [PASS] Evaluator avoids Tone 5 peeking, self-comparison, and supports is_half_third")

    # 5. Tightened initials & extraneous initial on zero-initial
    assert score_initial_similarity("", "y", 0.9) >= 75.0
    assert score_initial_similarity("", "k", 0.9) < 25.0
    assert score_initial_similarity("b", "m", 0.9) < 25.0

    class _FakeResp:
        def __init__(self, payload: dict):
            self._data = json.dumps(payload).encode("utf-8")
        def getcode(self):
            return 200
        def read(self):
            return self._data
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    # 6. Polyphone 银行 + tone preservation 买 vs 卖 + DP omission/insertion/swap + zero-initial extra consonant
    def _mock_groq_for_text(rec_text: str, target_hanzi: str, target_py: str):
        syls = parse_target_syllables(target_hanzi, target_py)
        ev = [{**s, "detected_tone": s["target_tone"], "tone_correct": True, "score": 90, "contour": [3.0]*20} for s in syls]
        fake_json = {"text": rec_text, "segments": [{"avg_logprob": -0.15, "no_speech_prob": 0.02}]}
        with patch.object(urllib.request, "urlopen", return_value=_FakeResp(fake_json)):
            cloud = call_groq_whisper_pronunciation_api(b"RIFF0000", target_hanzi, ev, "gsk_test")
        return cloud, merge_azure_and_local_assessment(target_hanzi, target_py, ev, {"snr_db": 18.0}, cloud)

    _, r_yinhang = _mock_groq_for_text("银行", "银行", "yínháng")
    assert r_yinhang["overallScore"] >= 85 and r_yinhang["recognizedText"] == "银行", f"Polyphone 银行 failed: {r_yinhang}"

    _, r_rad_var = _mock_groq_for_text("人", "人(亻)", "rén")
    assert r_rad_var["recognizedText"] == "人", f"Variant annotation leaked into recognizedText: {r_rad_var['recognizedText']}"

    # Azure Words with Insertion entry must not shift subsequent target syllables
    mock_azure_insertion = {
        "RecognitionStatus": "Success",
        "NBest": [{
            "Confidence": 0.90,
            "Display": "啊你好",
            "AccuracyScore": 85.0,
            "FluencyScore": 85.0,
            "CompletenessScore": 100.0,
            "Words": [
                {"Word": "啊", "AccuracyScore": 0.0, "ErrorType": "Insertion", "Phonemes": []},
                {"Word": "你", "AccuracyScore": 95.0, "ErrorType": "None", "Phonemes": [{"Phoneme": "n", "AccuracyScore": 95.0}, {"Phoneme": "i", "AccuracyScore": 95.0}]},
                {"Word": "好", "AccuracyScore": 94.0, "ErrorType": "None", "Phonemes": [{"Phoneme": "h", "AccuracyScore": 94.0}, {"Phoneme": "ao", "AccuracyScore": 94.0}]},
            ]
        }]
    }
    syls_nh = parse_target_syllables("你好", "nǐ hǎo")
    ev_nh = [{**s, "detected_tone": s["target_tone"], "tone_correct": True, "score": 90, "contour": [3.0]*20} for s in syls_nh]
    merged_ins = merge_azure_and_local_assessment("你好", "nǐ hǎo", ev_nh, {"snr_db": 18.0}, mock_azure_insertion)
    assert merged_ins["syllables"][0]["error_type"] == "None" and merged_ins["syllables"][1]["error_type"] == "None"
    assert merged_ins["overallScore"] < 75, f"Azure Insertion word must penalize overallScore, got {merged_ins['overallScore']}"

    _, r_mai = _mock_groq_for_text("卖", "买", "mǎi")
    assert r_mai["recognizedText"] == "卖", f"Must preserve tone-distinct ASR output 卖 instead of 买, got {r_mai['recognizedText']}"

    _, r_omit = _mock_groq_for_text("你好", "你好吗", "nǐ hǎo ma")
    assert r_omit["syllables"][2]["error_type"] == "Omission" and r_omit["syllables"][2]["score"] == 0

    _, r_insert = _mock_groq_for_text("你好啊", "你好", "nǐ hǎo")
    assert r_insert["overallScore"] < 75, f"Extra insertion must penalize score, got {r_insert['overallScore']}"

    _, r_swap = _mock_groq_for_text("好你", "你好", "nǐ hǎo")
    assert r_swap["overallScore"] < 65, f"Swapped syllable order must be penalized, got {r_swap['overallScore']}"

    _, r_extra_ini = _mock_groq_for_text("开", "爱", "ài")
    assert r_extra_ini["overallScore"] < 55, f"Extraneous consonant on zero-initial must fail, got {r_extra_ini['overallScore']}"

    # 7. merge_azure_and_local_assessment: NO w_acc >= 80 fake tone override & NO target_text fallback when empty Display
    syl_ma = parse_target_syllables("妈", "mā")
    ev_wrong_tone = [{**syl_ma[0], "detected_tone": 4, "tone_correct": False, "score": 25, "contour": [4.5]*20}]
    mock_good_seg_wrong_tone = {
        "RecognitionStatus": "Success",
        "NBest": [{
            "Confidence": 0.95,
            "Display": "",
            "AccuracyScore": 92.0,
            "FluencyScore": 92.0,
            "CompletenessScore": 100.0,
            "Words": [{"Word": "妈", "AccuracyScore": 92.0, "ErrorType": "None", "Phonemes": [{"Phoneme": "m", "AccuracyScore": 92.0}, {"Phoneme": "a", "AccuracyScore": 92.0}]}]
        }]
    }
    merged_no_override = merge_azure_and_local_assessment("妈", "mā", ev_wrong_tone, {"snr_db": 18.0}, mock_good_seg_wrong_tone)
    assert merged_no_override["recognizedText"] is None, f"Empty Display must remain None, got {merged_no_override['recognizedText']}"
    assert merged_no_override["syllables"][0]["tone_correct"] is False, "Must NOT force tone_correct=True via w_acc>=80"
    assert merged_no_override["syllables"][0]["tone_score"] == 25, "Must NOT floor local_tone_score at 60/78"

    # 8. Hybrid Cloud error -> engine_unavailable (no DSP fallback when configured)
    old_en = os.environ.get("AZURE_SPEECH_ENABLED")
    old_groq = os.environ.get("GROQ_API_KEY")
    try:
        os.environ["AZURE_SPEECH_ENABLED"] = "true"
        os.environ["GROQ_API_KEY"] = "gsk_dummy_configured_key"
        with patch.object(urllib.request, "urlopen", side_effect=TimeoutError("Cloud timeout")):
            unavail = assess_with_azure_hybrid(continuous_speech, sr, "妈", "mā", ev_wrong_tone, {"snr_db": 18.0})
        assert unavail is not None and unavail["status"] == "engine_unavailable"
        assert unavail["overallScore"] is None
    finally:
        if old_en is None:
            os.environ.pop("AZURE_SPEECH_ENABLED", None)
        else:
            os.environ["AZURE_SPEECH_ENABLED"] = old_en
        if old_groq is None:
            os.environ.pop("GROQ_API_KEY", None)
        else:
            os.environ["GROQ_API_KEY"] = old_groq

    print("  [PASS] Azure/Groq polyphone, tone preservation, DP omission/insertion/swap, no fake tone override, engine_unavailable")


def test_v2_calibration_and_slash_variants():
    print("Testing Tone Engine V2 Calibration, Slash Variants, Digit Normalization & 'Tốt thấp' Cap...")
    import json
    from unittest.mock import patch
    import urllib.request
    from app.core.evaluator import classify_detected_tone
    from app.core.azure_assessor import call_groq_whisper_pronunciation_api, merge_azure_and_local_assessment

    # 1. Slash variant support: 谁 (shéi/shuí) and 匸 (xǐ/xì)
    syl_shui = parse_target_syllables("谁", "shéi/shuí")
    assert set(syl_shui[0].get("alt_clean_pinyins") or []) >= {"shei", "shui"}
    syl_xi = parse_target_syllables("匸", "xǐ/xì")
    assert set(syl_xi[0].get("alt_target_tones") or []) >= {3, 4}

    res_xi_t4 = score_syllable(np.linspace(4.8, 1.5, 20, dtype=np.float32), syl_xi[0]["target_tone"], alt_target_tones=syl_xi[0].get("alt_target_tones"))
    assert res_xi_t4["tone_correct"] is True and res_xi_t4["detected_tone"] == 4

    # 2. Isolated Tone 3 (请 qǐng) with shallow Chao span (3.6..4.8) but clear semitone V-valley
    c_qing = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [4.59, 4.0, 3.66, 3.67, 3.89, 4.25, 4.74]).astype(np.float32)
    st_qing = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [1.2, 0.01, -0.67, -0.66, -0.21, 0.51, 1.48]).astype(np.float32)
    assert classify_detected_tone(c_qing, target_tone=3, st_contour=st_qing, is_final_or_isolated=True) == 3

    # 3. 4 + 5 coarticulated Tone 4 (谢谢) & 1 + 5 neutral tail (没关系 系)
    c_xie1 = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [5.0, 4.97, 4.91, 4.81, 4.63, 4.38, 3.92]).astype(np.float32)
    st_xie1 = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [2.5, 2.3, 2.0, 1.7, 1.2, 0.7, -0.1]).astype(np.float32)
    c_xie2 = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [2.63, 2.33, 1.99, 1.53, 1.2, 1.0, 1.85]).astype(np.float32)
    assert classify_detected_tone(c_xie1, target_tone=4, st_contour=st_xie1, is_final_or_isolated=False, next_tone=5, next_contour=c_xie2) == 4
    assert classify_detected_tone(c_xie2, target_tone=5, is_final_or_isolated=True, prev_tone=4) == 5

    c_xi_tail = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [2.93, 2.61, 2.15, 1.73, 1.38, 1.01, 1.0]).astype(np.float32)
    assert classify_detected_tone(c_xi_tail, target_tone=5, is_final_or_isolated=True, prev_tone=1) == 5

    # 4. Non-final Tone 2 with brief initial dip (没关系 没)
    c_mei = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [1.53, 1.46, 1.11, 1.0, 1.16, 1.54, 1.68]).astype(np.float32)
    st_mei = np.interp(np.linspace(0, 1, 20), np.linspace(0, 1, 7), [0.2, 0.0, -0.7, -1.0, -0.6, 0.2, 0.8]).astype(np.float32)
    assert classify_detected_tone(c_mei, target_tone=2, st_contour=st_mei, is_final_or_isolated=False, next_tone=1) == 2

    # 5. Groq digit normalization ('1.' -> '一') + 1-syllable logprob=-1.55 not rejected + 'Tốt thấp' [62..68] cap on wrong tone
    class _FakeResp:
        def __init__(self, payload: dict):
            self._data = json.dumps(payload).encode("utf-8")
        def getcode(self): return 200
        def read(self): return self._data
        def __enter__(self): return self
        def __exit__(self, *args): return False

    syl_yi = parse_target_syllables("一", "yī")
    ev_yi = [{**syl_yi[0], "detected_tone": 1, "tone_correct": True, "score": 90, "contour": [4.6]*20}]
    with patch.object(urllib.request, "urlopen", return_value=_FakeResp({"text": "1.", "segments": [{"avg_logprob": -1.55, "no_speech_prob": 0.0}]})):
        c_yi = call_groq_whisper_pronunciation_api(b"RIFF0000", "一", ev_yi, "gsk_test")
    m_yi = merge_azure_and_local_assessment("一", "yī", ev_yi, {"snr_db": 18.0}, c_yi)
    assert m_yi["overallScore"] >= 80 and m_yi["recognizedText"] == "一", f"Digit '1.' failed for 一: {m_yi}"

    syl_ma = parse_target_syllables("马", "mǎ")
    ev_ma_wrong_tone = [{**syl_ma[0], "detected_tone": 1, "tone_correct": False, "score": 25, "contour": [4.6]*20}]
    with patch.object(urllib.request, "urlopen", return_value=_FakeResp({"text": "妈", "segments": [{"avg_logprob": -0.2, "no_speech_prob": 0.0}]})):
        c_ma = call_groq_whisper_pronunciation_api(b"RIFF0000", "马", ev_ma_wrong_tone, "gsk_test")
    m_ma = merge_azure_and_local_assessment("马", "mǎ", ev_ma_wrong_tone, {"snr_db": 18.0}, c_ma)
    assert 62 <= m_ma["overallScore"] <= 68, f"Expected beginner-friendly Tốt thấp [62..68], got {m_ma['overallScore']}"
    assert m_ma["syllables"][0]["tone_correct"] is False
    print("  [PASS] Tone Engine V2, slash variants, digit mapping, and 'Tốt thấp' [62..68] cap verified")


def test_v3_mandarin_wrong_word_discrimination():
    print("Testing V3 Mandarin Phonological Discrimination (Wrong Chinese Words vs Legitimate L2 Accents)...")
    import json
    from unittest.mock import patch
    import urllib.request
    from app.core.azure_assessor import (
        score_initial_similarity,
        score_final_similarity,
        call_groq_whisper_pronunciation_api,
        merge_azure_and_local_assessment,
    )

    # 1. Direct phonological unit checks (apical -i, medial glide isolation, unrelated consonants)
    assert score_final_similarity("x", "ie", "l", "i", 0.9) < 20.0, "ie vs i must NOT match on medial glide 'i'"
    assert score_final_similarity("x", "ie", "sh", "i", 0.9) < 20.0, "ie vs apical shi must NOT match"
    assert score_final_similarity("sh", "ui", "h", "uo", 0.9) < 20.0, "uei vs uo must NOT match on medial 'u'"
    assert score_final_similarity("h", "ao", "zh", "uang", 0.9) < 40.0, "ao vs uang must NOT score high"
    assert score_initial_similarity("x", "l", 0.9) < 20.0
    assert score_initial_similarity("sh", "h", 0.9) < 20.0
    assert score_initial_similarity("b", "k", 0.9) < 20.0
    # Legitimate L2 confusions still get fair partial credit
    assert score_final_similarity("q", "ing", "q", "in", 0.9) >= 70.0, "in/ing minimal pair must get fair credit"
    assert score_final_similarity("sh", "i", "s", "i", 0.9) >= 70.0, "apical shi/si minimal pair must get fair credit"
    assert score_initial_similarity("s", "sh", 0.9) >= 70.0, "s/sh minimal pair must get fair credit"

    class _FakeResp:
        def __init__(self, payload: dict):
            self._data = json.dumps(payload).encode("utf-8")
        def getcode(self): return 200
        def read(self): return self._data
        def __enter__(self): return self
        def __exit__(self, *args): return False

    def _eval_case(rec_text: str, target_hanzi: str, target_py: str, tone_score: int = 90, tone_ok: bool = True):
        syls = parse_target_syllables(target_hanzi, target_py)
        ev = [{**s, "detected_tone": s["target_tone"], "tone_correct": tone_ok, "score": tone_score, "contour": [3.0]*20} for s in syls]
        fake_json = {"text": rec_text, "segments": [{"avg_logprob": -0.25, "no_speech_prob": 0.03}]}
        with patch.object(urllib.request, "urlopen", return_value=_FakeResp(fake_json)):
            cloud = call_groq_whisper_pronunciation_api(b"RIFF0000", target_hanzi, ev, "gsk_test")
        return merge_azure_and_local_assessment(target_hanzi, target_py, ev, {"snr_db": 18.0}, cloud)

    # 2. Completely wrong Chinese words MUST score very low (<= 15) and NEVER praise finals or tones
    wrong_word_pairs = [
        ("历史考", "谢谢", "xièxie"),
        ("你是狗", "谢谢", "xièxie"),
        ("你好", "谢谢", "xièxie"),
        ("火", "水", "shuǐ"),
        ("二", "一", "yī"),
        ("三", "一", "yī"),
        ("谢谢", "请问", "qǐngwèn"),
        ("历史", "中国", "zhōngguó"),
    ]
    for rec, tgt, py in wrong_word_pairs:
        rep = _eval_case(rec, tgt, py)
        assert rep["overallScore"] <= 15, f"Wrong Chinese word '{rec}' for '{tgt}' ({py}) scored too high: {rep['overallScore']} ({rep['components']})"
        assert "Khá tốt" not in rep["components"]["finalsFeedback"], f"Wrong word '{rec}' praised finals: {rep['components']['finalsFeedback']}"
        assert "phát âm chuẩn" not in rep["components"]["tonesFeedback"], f"Wrong word '{rec}' praised tones: {rep['components']['tonesFeedback']}"
        assert "đọc nhầm sang từ khác" in rep["summaryVi"], f"Expected clear wrong-word summary for '{rec}' vs '{tgt}', got: {rep['summaryVi']}"

    # 3. Same vowel but completely wrong initial (妈 mā vs 爸 bà) must fail (< 45 -> SM-2 Requeue)
    rep_maba = _eval_case("爸", "妈", "mā")
    assert rep_maba["overallScore"] < 45, f"Expected < 45 for 爸 vs 妈, got {rep_maba['overallScore']}"

    # 4. Exact match & legitimate L2 minimal-pair accents still score accurately
    rep_exact = _eval_case("谢谢", "谢谢", "xièxie")
    assert rep_exact["overallScore"] >= 90, f"Exact match 谢谢 dropped: {rep_exact['overallScore']}"

    rep_l2_init = _eval_case("四", "是", "shì")
    assert 72 <= rep_l2_init["overallScore"] <= 92, f"L2 s/sh accent 四 for 是 out of range: {rep_l2_init['overallScore']}"

    rep_l2_nasal = _eval_case("寝", "请", "qǐng")
    assert 72 <= rep_l2_nasal["overallScore"] <= 92, f"L2 in/ing accent 寝 for 请 out of range: {rep_l2_nasal['overallScore']}"

    print("  [PASS] V3 Mandarin phonological discrimination verified across wrong-word & L2 minimal-pair matrix")


if __name__ == "__main__":
    test_sandhi_rules()
    test_audio_gates()
    test_audio_pipeline()
    test_flat_tone_1_probe()
    test_all_tones_synthetic()
    test_vad_syllable_segmentation()
    test_unspaced_database_pinyin()
    test_f0_voiced_gate()
    test_async_endpoint()
    test_azure_hybrid_assessor()
    test_remediated_speech_invariants()
    test_v2_calibration_and_slash_variants()
    test_v3_mandarin_wrong_word_discrimination()
    print("\nALL SPEECH ENGINE TESTS PASSED SUCCESSFULLY! ✓")
