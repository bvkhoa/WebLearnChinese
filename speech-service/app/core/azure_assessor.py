import base64
import io
import json
import logging
import math
import os
import re
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pypinyin
from pypinyin import Style
import soundfile as sf

logger = logging.getLogger("speech_service.azure")

# Mandarin Pinyin Initials (21 standard initials + y, w orthographic initials)
_DIGRAPH_INITIALS = ("zh", "ch", "sh")
_MONOGRAPH_INITIALS = (
    "b", "p", "m", "f",
    "d", "t", "n", "l",
    "g", "k", "h",
    "j", "q", "x",
    "r", "z", "c", "s",
    "y", "w"
)

# High-similarity initial pairs (real L2 minimal-pair confusions: aspiration, retroflex/alveolar, palatal, n/l, f/h)
_HIGH_SIM_INITIAL_GROUPS = [
    {"b", "p"},
    {"d", "t"},
    {"g", "k"},
    {"j", "q"},
    {"q", "x"},
    {"j", "x"},
    {"z", "zh"},
    {"c", "ch"},
    {"s", "sh"},
    {"z", "c"},
    {"zh", "ch"},
    {"n", "l"},
    {"f", "h"},
]

# Narrow medium-similarity initial pairs (acoustically adjacent sibilants/affricates/liquids ONLY;
# unrelated consonants like b/k, f/x, h/sh, x/l must NOT receive partial credit)
_MED_SIM_INITIAL_GROUPS = [
    {"s", "x"},
    {"sh", "x"},
    {"c", "s"},
    {"z", "s"},
    {"ch", "sh"},
    {"zh", "sh"},
    {"zh", "r"},
    {"r", "l"},
    {"m", "n"},
]

# Strict L2 minimal-pair final confusions (front/back nasal pairs, close vowel rounding,
# apical z/zh vowels, back-mid o/uo/e, and same-rime medial glide drops)
_HIGH_SIM_FINAL_PAIRS = {
    frozenset(("an", "ang")),
    frozenset(("ian", "iang")),
    frozenset(("uan", "uang")),
    frozenset(("en", "eng")),
    frozenset(("in", "ing")),
    frozenset(("uen", "ueng")),
    frozenset(("uen", "ong")),
    frozenset(("eng", "ong")),
    frozenset(("ing", "iong")),
    frozenset(("vn", "in")),
    frozenset(("van", "ian")),
    frozenset(("van", "uan")),
    frozenset(("i", "v")),
    frozenset(("u", "v")),
    frozenset(("ie", "ve")),
    frozenset(("_ih_z", "_ih_zh")),
    frozenset(("o", "uo")),
    frozenset(("e", "o")),
    frozenset(("e", "uo")),
    frozenset(("er", "e")),
    frozenset(("a", "ia")),
    frozenset(("a", "ua")),
    frozenset(("ai", "uai")),
    frozenset(("ei", "uei")),
    frozenset(("ao", "iao")),
    frozenset(("ou", "iou")),
    frozenset(("an", "ian")),
    frozenset(("an", "uan")),
    frozenset(("ang", "iang")),
    frozenset(("ang", "uang")),
    frozenset(("en", "uen")),
    frozenset(("eng", "ueng")),
    frozenset(("ong", "iong")),
}

# Canonical Mandarin final decomposition into (medial, nucleus, coda)
# Prevents medial glides (e.g. 'i' in 'ie', 'u' in 'uang') from falsely matching unrelated vowels
_MANDARIN_FINAL_PARTS: Dict[str, Tuple[str, str, str]] = {
    "a": ("", "a", ""),
    "ia": ("i", "a", ""),
    "ua": ("u", "a", ""),
    "o": ("", "o", ""),
    "uo": ("u", "o", ""),
    "e": ("", "e", ""),
    "ie": ("i", "e", ""),
    "ve": ("v", "e", ""),
    "er": ("", "er", ""),
    "i": ("", "i", ""),
    "u": ("", "u", ""),
    "v": ("", "v", ""),
    "_ih_z": ("", "_ih_z", ""),
    "_ih_zh": ("", "_ih_zh", ""),
    "ai": ("", "a", "i"),
    "uai": ("u", "a", "i"),
    "ei": ("", "e", "i"),
    "uei": ("u", "e", "i"),
    "ao": ("", "a", "u"),
    "iao": ("i", "a", "u"),
    "ou": ("", "o", "u"),
    "iou": ("i", "o", "u"),
    "an": ("", "a", "n"),
    "ian": ("i", "a", "n"),
    "uan": ("u", "a", "n"),
    "van": ("v", "a", "n"),
    "en": ("", "e", "n"),
    "in": ("", "i", "n"),
    "uen": ("u", "e", "n"),
    "vn": ("", "v", "n"),
    "ang": ("", "a", "ng"),
    "iang": ("i", "a", "ng"),
    "uang": ("u", "a", "ng"),
    "eng": ("", "e", "ng"),
    "ing": ("", "i", "ng"),
    "ueng": ("u", "e", "ng"),
    "ong": ("", "o", "ng"),
    "iong": ("i", "o", "ng"),
}

# Common Whisper noise/gibberish hallucination phrases when fed non-Chinese audio
_WHISPER_HALLUCINATION_PHRASES = (
    "字幕",
    "谢谢观看",
    "感谢观看",
    "请订阅",
    "点赞",
    "索兰娅",
    "明镜",
    "优优独播",
    "amara.org",
    "subtitles",
)


def _read_dotenv_fallback() -> Dict[str, str]:
    """
    Lightweight, zero-dependency .env reader for local convenience.
    Checks speech-service/.env and repository root .env if environment variables are not set.
    """
    env_map: Dict[str, str] = {}
    try:
        current_dir = Path(__file__).resolve().parent
        speech_service_dir = current_dir.parent.parent
        repo_root_dir = speech_service_dir.parent
        candidates = [speech_service_dir / ".env", repo_root_dir / ".env"]

        for dotenv_path in candidates:
            if dotenv_path.is_file():
                for raw_line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key and key not in env_map:
                        env_map[key] = val
    except Exception as exc:
        logger.debug(f"Could not read .env fallback: {exc}")
    return env_map


def get_azure_config() -> Tuple[str, str, bool]:
    """
    Resolves (api_key, region_or_provider, is_enabled) from environment variables or .env file.
    Supports both:
    - Microsoft Azure Speech Key (AZURE_SPEECH_KEY + AZURE_SPEECH_REGION)
    - Groq Cloud Whisper Large-v3 Key (GROQ_API_KEY or gsk_... key in AZURE_SPEECH_KEY)
    """
    enabled_raw = os.getenv("AZURE_SPEECH_ENABLED")
    if enabled_raw is not None and enabled_raw.strip().lower() in ("false", "0", "no", "off"):
        return "", "", False

    api_key = (os.getenv("AZURE_SPEECH_KEY") or "").strip()
    region = (os.getenv("AZURE_SPEECH_REGION") or "").strip()
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()

    dotenv_vals = _read_dotenv_fallback()
    if enabled_raw is None:
        dotenv_enabled = dotenv_vals.get("AZURE_SPEECH_ENABLED", "true").strip().lower()
        if dotenv_enabled in ("false", "0", "no", "off"):
            return "", "", False

    if not api_key:
        api_key = dotenv_vals.get("AZURE_SPEECH_KEY", "").strip()
    if not region:
        region = dotenv_vals.get("AZURE_SPEECH_REGION", "southeastasia").strip()
    if not groq_key:
        groq_key = dotenv_vals.get("GROQ_API_KEY", "").strip()

    placeholders = {
        "your_azure_speech_key_here",
        "your_groq_api_key_here",
        "your-key-here",
        "changeme",
        "none",
        "null",
        ""
    }

    if api_key.lower() in placeholders:
        api_key = ""
    if groq_key.lower() in placeholders:
        groq_key = ""

    if api_key.startswith("gsk_"):
        return api_key, "groq-cloud", True
    if not api_key and groq_key:
        return groq_key, "groq-cloud", True

    if api_key and region and region.lower() not in placeholders:
        return api_key, region, True

    return "", "", False


def is_azure_configured() -> bool:
    """Returns True if Cloud Speech AI (Azure or Groq) is configured and enabled."""
    _, _, configured = get_azure_config()
    return configured


def _get_cloud_timeout_sec(default: float = 12.0) -> float:
    """
    Resolves cloud Speech AI HTTP timeout (seconds) from SPEECH_CLOUD_TIMEOUT_SEC.
    Defaults to 12.0s so Render/cloud outbound TLS handshakes do not prematurely fall back to local DSP.
    """
    raw = (os.getenv("SPEECH_CLOUD_TIMEOUT_SEC") or "").strip()
    if not raw:
        raw = _read_dotenv_fallback().get("SPEECH_CLOUD_TIMEOUT_SEC", "").strip()
    if raw:
        try:
            val = float(raw)
            return max(2.0, min(25.0, val))
        except ValueError:
            pass
    return default


def split_pinyin_initial_final(clean_pinyin: str) -> Tuple[str, str]:
    """
    Splits a base Pinyin syllable (without tone marks/digits, e.g. 'qing', 'zhuang', 'ai')
    into (initial, final). Returns ('', clean_pinyin) for zero-initial syllables.
    """
    s = (clean_pinyin or "").strip().lower()
    if not s:
        return "", ""

    for dg in _DIGRAPH_INITIALS:
        if s.startswith(dg):
            return dg, s[len(dg):]

    for mg in _MONOGRAPH_INITIALS:
        if s.startswith(mg):
            return mg, s[len(mg):]

    return "", s


def _normalize_final(initial: str, final: str) -> str:
    """
    Normalizes Pinyin orthographic abbreviations to canonical phonological finals
    so e.g. 'ui' == 'uei', 'iu' == 'iou', 'un' == 'uen', 'j/q/x/y + u' == 'v',
    and apical vowels z/c/s+i ('_ih_z') & zh/ch/sh/r+i ('_ih_zh') stay distinct from palatal 'i'.
    """
    f = (final or "").strip().lower().replace("ü", "v")
    ini = (initial or "").strip().lower()

    # Strip erhua suffix (e.g. wanr -> wan, dianr -> dian) except standalone 'er'
    if len(f) >= 2 and f != "er" and f.endswith("r"):
        f = f[:-1]

    # Apical vowels (distinct phonemes from palatal [i] and diphthong [ie])
    if f == "i":
        if ini in ("z", "c", "s"):
            return "_ih_z"
        if ini in ("zh", "ch", "sh", "r"):
            return "_ih_zh"

    if ini == "y":
        if f == "i":
            return "i"
        if f in ("u", "v"):
            return "v"
        if f in ("e", "ue", "ve"):
            return "ie" if f == "e" else "ve"
        if f == "an":
            return "ian"
        if f == "in":
            return "in"
        if f == "ing":
            return "ing"
        if f == "ao":
            return "iao"
        if f == "ou":
            return "iou"
        if f == "ong":
            return "iong"
        if f and not f.startswith("i") and not f.startswith("v"):
            return "i" + f

    if ini == "w":
        if f == "u":
            return "u"
        if f == "o":
            return "uo"
        if f == "ai":
            return "uai"
        if f == "ei":
            return "uei"
        if f == "an":
            return "uan"
        if f == "en":
            return "uen"
        if f == "ang":
            return "uang"
        if f == "eng":
            return "ueng"

    if ini in ("j", "q", "x") and f.startswith("u"):
        f = "v" + f[1:]

    if f == "ui":
        f = "uei"
    elif f == "iu":
        f = "iou"
    elif f == "un":
        f = "uen"
    elif ini in ("b", "p", "m", "f") and f == "o":
        f = "uo"

    return f


def _decompose_mandarin_final(norm_final: str) -> Tuple[str, str, str]:
    """Decomposes a canonical Mandarin final into (medial, nucleus, coda)."""
    if norm_final in _MANDARIN_FINAL_PARTS:
        return _MANDARIN_FINAL_PARTS[norm_final]
    # Defensive fallback for rare/non-standard finals
    coda = ""
    rest = norm_final
    if rest.endswith("ng"):
        coda = "ng"
        rest = rest[:-2]
    elif rest.endswith("n"):
        coda = "n"
        rest = rest[:-1]
    medial = ""
    if len(rest) >= 2 and rest[0] in ("i", "u", "v"):
        medial = rest[0]
        rest = rest[1:]
    return medial, rest, coda


def score_initial_similarity(t_ini: str, r_ini: str, acoustic_conf: float = 0.88) -> float:
    """
    Computes strict Mandarin articulatory similarity score (0..100) between target initial and recognized initial.
    """
    t = (t_ini or "").strip().lower()
    r = (r_ini or "").strip().lower()

    if t == r:
        return float(np.clip(84.0 + 14.0 * acoustic_conf, 84.0, 98.0))

    # Orthographic glide equivalence ONLY between zero-initial and its own glide (NOT y vs w)
    if {t, r} in ({"", "y"}, {"", "w"}):
        return float(np.clip(74.0 + 12.0 * acoustic_conf, 74.0, 86.0))

    # Extraneous consonant initial on zero-initial target (or dropping initial completely)
    if t == "" or r == "":
        return float(np.clip(10.0 + 8.0 * acoustic_conf, 10.0, 18.0))

    for grp in _HIGH_SIM_INITIAL_GROUPS:
        if t in grp and r in grp:
            return float(np.clip(70.0 + 12.0 * acoustic_conf, 70.0, 82.0))

    for grp in _MED_SIM_INITIAL_GROUPS:
        if t in grp and r in grp:
            return float(np.clip(36.0 + 10.0 * acoustic_conf, 36.0, 46.0))

    return float(np.clip(8.0 + 8.0 * acoustic_conf, 8.0, 16.0))


def score_final_similarity(
    t_ini: str,
    t_fin: str,
    r_ini: str,
    r_fin: str,
    acoustic_conf: float = 0.88
) -> float:
    """
    Computes strict Mandarin phonological similarity (0..100) between target final and recognized final
    using canonical (medial, nucleus, coda) structure so unrelated finals never get inflated credit.
    """
    tf = _normalize_final(t_ini, t_fin)
    rf = _normalize_final(r_ini, r_fin)

    if not tf or not rf:
        return 10.0

    if tf == rf:
        return float(np.clip(84.0 + 14.0 * acoustic_conf, 84.0, 98.0))

    pair_key = frozenset((tf, rf))
    if pair_key in _HIGH_SIM_FINAL_PAIRS:
        return float(np.clip(70.0 + 12.0 * acoustic_conf, 70.0, 82.0))

    t_med, t_nuc, t_coda = _decompose_mandarin_final(tf)
    r_med, r_nuc, r_coda = _decompose_mandarin_final(rf)

    # Same nuclear vowel AND same coda (differing only in medial glide, e.g. ia vs ua)
    if t_nuc == r_nuc and t_coda == r_coda:
        # 'e' [ɤ] vs 'ie'/'ve' [ɛ] has distinct vowel quality compared to open 'a' glides
        if t_nuc == "e" and (t_med == "" or r_med == ""):
            return float(np.clip(34.0 + 8.0 * acoustic_conf, 34.0, 42.0))
        return float(np.clip(56.0 + 10.0 * acoustic_conf, 56.0, 66.0))

    # Same nuclear vowel with front/back nasal confusion across different medials (e.g. an vs iang)
    both_nasal = t_coda in ("n", "ng") and r_coda in ("n", "ng")
    if t_nuc == r_nuc and both_nasal:
        return float(np.clip(48.0 + 10.0 * acoustic_conf, 48.0, 58.0))

    # Same nuclear vowel ONLY, different coda (e.g. a vs ao, a vs an, i vs in) -> clearly wrong final
    if t_nuc == r_nuc:
        return float(np.clip(26.0 + 10.0 * acoustic_conf, 26.0, 36.0))

    # Different nuclear vowel (e.g. ie vs i, ie vs _ih_zh, ie vs ao, uei vs uo) -> unrelated final
    return float(np.clip(8.0 + 8.0 * acoustic_conf, 8.0, 16.0))


_DIGIT_TO_HANZI = {
    "0": "零", "1": "一", "2": "二", "3": "三", "4": "四",
    "5": "五", "6": "六", "7": "七", "8": "八", "9": "九", "10": "十",
}


def prepare_asr_wav_and_offset(
    pcm: np.ndarray,
    sr: int = 16000,
    pad_silence_sec: float = 0.20
) -> Tuple[bytes, float]:
    """
    Trims excess leading/trailing silence (> 40ms) from PCM audio before adding fixed padding
    so Whisper never receives seconds of dead air on short isolated syllables.
    Returns (wav_bytes, offset_sec) where t_original = t_asr - offset_sec.
    """
    if len(pcm) == 0 or sr <= 0:
        return pcm_to_wav_16k_bytes(pcm, sr, pad_silence_sec=pad_silence_sec), float(pad_silence_sec)

    active_idx = np.where(np.abs(pcm) >= 0.015)[0]
    if len(active_idx) > 0:
        margin = int(0.040 * sr)
        trim_start = max(0, int(active_idx[0]) - margin)
        trim_end = min(len(pcm), int(active_idx[-1]) + 1 + margin)
        trimmed = pcm[trim_start:trim_end]
    else:
        trim_start = 0
        trimmed = pcm

    wav_bytes = pcm_to_wav_16k_bytes(trimmed, sr, pad_silence_sec=pad_silence_sec)
    offset_sec = float(pad_silence_sec) - (float(trim_start) / float(sr))
    return wav_bytes, offset_sec


def pcm_to_wav_16k_bytes(pcm: np.ndarray, sr: int = 16000, pad_silence_sec: float = 0.22) -> bytes:
    """
    Converts a 16kHz mono float32 numpy array into standard 16-bit PCM WAV bytes in memory.
    Adds 220ms of leading/trailing silence padding so short 1-syllable recordings never get
    their initial consonant clipped by Whisper's Mel-spectrogram window.
    Strictly adheres to Zero-Storage policy (100% RAM buffer).
    """
    buf = io.BytesIO()
    clipped = np.clip(pcm, -1.0, 1.0)
    if pad_silence_sec > 0 and sr > 0:
        pad_samples = int(pad_silence_sec * sr)
        pad = np.zeros(pad_samples, dtype=np.float32)
        clipped = np.concatenate([pad, clipped, pad])
    sf.write(buf, clipped, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def build_pronunciation_assessment_header(reference_text: str) -> str:
    """
    Builds the Base64-encoded JSON header required by Azure Pronunciation Assessment REST API.
    """
    config = {
        "ReferenceText": reference_text,
        "GradingSystem": "HundredMark",
        "Granularity": "Phoneme",
        "Dimension": "Comprehensive",
        "EnableMiscue": "True"
    }
    raw_json = json.dumps(config, ensure_ascii=False).encode("utf-8")
    return base64.b64encode(raw_json).decode("ascii")


def call_azure_pronunciation_api(
    wav_bytes: bytes,
    target_text: str,
    api_key: str,
    region: str,
    timeout_sec: Optional[float] = None
) -> Optional[Dict[str, Any]]:
    """
    Calls Microsoft Azure Cognitive Services Speech Pronunciation Assessment REST API (zh-CN).
    Returns parsed JSON dictionary on HTTP 200, or None on network/auth/quota failure to trigger fallback.
    """
    effective_timeout = float(timeout_sec) if timeout_sec is not None else _get_cloud_timeout_sec()
    url = (
        f"https://{region}.stt.speech.microsoft.com/speech/recognition/"
        f"conversation/cognitiveservices/v1?language=zh-CN&format=detailed"
    )
    pron_header = build_pronunciation_assessment_header(target_text)

    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "audio/wav; codecs=audio/pcm; samplerate=16000",
        "Accept": "application/json;text/xml",
        "Pronunciation-Assessment": pron_header,
        "User-Agent": "WebLearnChinese-SpeechEngine/1.0"
    }

    req = urllib.request.Request(url, data=wav_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=effective_timeout) as response:
            status_code = response.getcode()
            raw_body = response.read().decode("utf-8", errors="replace")
            if status_code == 200 and raw_body:
                return json.loads(raw_body)
            logger.warning(f"Azure Speech API returned non-200 status {status_code}: {raw_body[:200]}")
            return None
    except urllib.error.HTTPError as http_err:
        err_body = ""
        try:
            err_body = http_err.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        logger.warning(f"Azure Speech API HTTPError {http_err.code} ({http_err.reason}): {err_body}")
        return None
    except Exception as exc:
        logger.warning(f"Azure Speech API call failed or timed out ({exc}); returning None.")
        return None


def _build_gibberish_nbest_payload(
    evaluated_syllables: List[Dict[str, Any]],
    recognized_display: str = "(Không nhận diện được từ hợp lệ)"
) -> Dict[str, Any]:
    """
    Builds a strict low-score NBest response when the speaker utters gibberish, non-Chinese speech,
    or completely unrecognizable sounds so it is never rewarded with artificial points.
    """
    words_out: List[Dict[str, Any]] = []
    for syl in evaluated_syllables:
        t_hanzi = syl.get("hanzi", "")
        t_clean = syl.get("clean_pinyin", "")
        t_ini, t_fin = split_pinyin_initial_final(t_clean)
        phonemes_list = []
        if t_ini:
            phonemes_list.append({"Phoneme": t_ini, "AccuracyScore": 8.0})
        phonemes_list.append({"Phoneme": t_fin or t_clean, "AccuracyScore": 8.0})
        words_out.append({
            "Word": t_hanzi,
            "AccuracyScore": 8.0,
            "ErrorType": "Mispronunciation",
            "Phonemes": phonemes_list
        })

    return {
        "RecognitionStatus": "Success",
        "Provider": "groq-whisper-large-v3",
        "NBest": [
            {
                "Confidence": 0.25,
                "Display": recognized_display,
                "AccuracyScore": 8.0,
                "FluencyScore": 10.0,
                "CompletenessScore": 0.0,
                "PronScore": 8.0,
                "Words": words_out
            }
        ]
    }


def call_groq_whisper_pronunciation_api(
    wav_bytes: bytes,
    target_text: str,
    evaluated_syllables: List[Dict[str, Any]],
    api_key: str,
    timeout_sec: Optional[float] = None,
    asr_offset_sec: float = 0.0
) -> Optional[Dict[str, Any]]:
    """
    Calls Groq Cloud Whisper Large-v3 API (falling back to whisper-large-v3-turbo on transient error)
    and performs Mandarin Articulatory Phoneme Alignment (Initials & Finals GOP estimation),
    returning an Azure-compatible NBest assessment structure.
    """
    effective_timeout = float(timeout_sec) if timeout_sec is not None else _get_cloud_timeout_sec()
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    primary_model = (os.getenv("GROQ_WHISPER_MODEL") or "whisper-large-v3").strip()
    models_to_try = [primary_model]
    if primary_model != "whisper-large-v3-turbo":
        models_to_try.append("whisper-large-v3-turbo")

    groq_json: Optional[Dict[str, Any]] = None
    for idx_m, model_name in enumerate(models_to_try):
        boundary = f"----WebLearnBoundary{uuid.uuid4().hex}"
        parts: List[bytes] = []

        def _add_field(name: str, value: str):
            parts.append(f"--{boundary}\r\n".encode("utf-8"))
            parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
            parts.append(f"{value}\r\n".encode("utf-8"))

        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(
            b'Content-Disposition: form-data; name="file"; filename="reading.wav"\r\n'
            b"Content-Type: audio/wav\r\n\r\n"
        )
        parts.append(wav_bytes)
        parts.append(b"\r\n")

        _add_field("model", model_name)
        _add_field("language", "zh")
        _add_field("prompt", "请用简体中文记录朗读的汉字或词语。")
        _add_field("response_format", "verbose_json")
        _add_field("timestamp_granularities[]", "word")
        _add_field("timestamp_granularities[]", "segment")
        _add_field("temperature", "0")

        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body_bytes = b"".join(parts)

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
            "User-Agent": "WebLearnChinese-SpeechEngine/1.0"
        }

        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=effective_timeout) as response:
                status_code = response.getcode()
                raw_body = response.read().decode("utf-8", errors="replace")
                if status_code == 200 and raw_body:
                    groq_json = json.loads(raw_body)
                    break
                logger.warning(f"Groq Whisper ({model_name}) returned non-200 status {status_code}: {raw_body[:200]}")
        except urllib.error.HTTPError as http_err:
            err_body = ""
            try:
                err_body = http_err.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            logger.warning(f"Groq Whisper ({model_name}) HTTPError {http_err.code} ({http_err.reason}): {err_body}")
            if http_err.code not in (429, 500, 502, 503, 504) or idx_m == len(models_to_try) - 1:
                return None
        except Exception as exc:
            logger.warning(f"Groq Whisper ({model_name}) call failed ({exc}).")
            if idx_m == len(models_to_try) - 1:
                return None

    if not groq_json:
        return None

    raw_text = str(groq_json.get("text") or "").strip()
    # Strip prompt prefix if echoed by Whisper
    for prefix in (
        "请用简体中文记录朗读的汉字或词语。",
        "请用简体中文记录朗读的汉字或词语",
        "简体中文普通话词汇朗读：",
        "简体中文普通话词汇朗读:",
        "普通话词汇朗读：",
    ):
        if raw_text.startswith(prefix):
            raw_text = raw_text[len(prefix):].strip()

    target_clean_text = "".join(s.get("hanzi", "") for s in evaluated_syllables) or target_text

    # Convert Arabic digits emitted by Whisper (e.g. '1.', '10') into Chinese numerals when target contains numerals
    norm_text = raw_text
    if any(ch in target_clean_text for ch in "零一二三四五六七八九十"):
        norm_text = re.sub(r"\b10\b", "十", norm_text)
        norm_text = re.sub(r"[0-9]", lambda m: _DIGIT_TO_HANZI.get(m.group(0), m.group(0)), norm_text)

    clean_rec = "".join(c for c in norm_text if "\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf")

    segments = groq_json.get("segments") or []
    if segments:
        avg_logprob = float(np.mean([float(s.get("avg_logprob", -0.30)) for s in segments]))
        no_speech = float(np.mean([float(s.get("no_speech_prob", 0.08)) for s in segments]))
        # Smooth acoustic confidence so slight beginner hesitation isn't over-penalized
        acoustic_conf = float(np.clip(math.exp(max(avg_logprob, -0.85)) * (1.0 - 0.35 * no_speech), 0.45, 0.98))
    else:
        avg_logprob = -0.30
        no_speech = 0.08
        acoustic_conf = 0.85

    # Extract word timestamps mapped back to original PCM timeline
    raw_words_ts = groq_json.get("words") or []
    word_hints: List[Tuple[float, float]] = []
    for rw in raw_words_ts:
        w_str = "".join(c for c in str(rw.get("word") or "") if "\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf")
        if len(w_str) == 1 and rw.get("start") is not None and rw.get("end") is not None:
            s_t = max(0.0, float(rw["start"]) - asr_offset_sec)
            e_t = max(s_t + 0.02, float(rw["end"]) - asr_offset_sec)
            word_hints.append((s_t, e_t))

    # 1. Reject gibberish / non-Chinese speech / Whisper background hallucinations
    # Isolated 1-syllable words naturally exhibit lower Whisper logprob due to homophone ambiguity
    logprob_floor = -2.10 if len(evaluated_syllables) <= 1 else -1.65
    if not clean_rec or no_speech > 0.72 or avg_logprob < logprob_floor:
        display_str = raw_text.strip(" 。，！？、.!?,;；：:") or "(Không nhận diện được tiếng Trung)"
        return _build_gibberish_nbest_payload(evaluated_syllables, display_str)

    if any(h in raw_text.lower() for h in _WHISPER_HALLUCINATION_PHRASES) and target_clean_text not in clean_rec:
        return _build_gibberish_nbest_payload(evaluated_syllables, "(Âm thanh không rõ chữ)")

    if len(clean_rec) > max(5, len(evaluated_syllables) * 3) and target_clean_text not in clean_rec:
        return _build_gibberish_nbest_payload(evaluated_syllables, clean_rec[:12] + "...")

    # Pass full clean_rec string to pypinyin so polyphones (e.g. 银行 -> yin2 hang2) resolve in context!
    rec_chars = list(clean_rec)
    rec_pinyins_raw = pypinyin.pinyin(clean_rec, style=Style.TONE3, neutral_tone_with_five=True) if clean_rec else []
    rec_tokens: List[Tuple[str, int]] = []
    target_uses_erhua = any(
        len(s.get("hanzi", "")) >= 2 and s.get("hanzi", "").endswith("儿")
        for s in evaluated_syllables
    )
    for idx_ch, p in enumerate(rec_pinyins_raw):
        raw_p = (p[0].lower().replace("ü", "v") if p and p[0] else "")
        tone_m = re.search(r"[1-5]", raw_p)
        r_tone = int(tone_m.group(0)) if tone_m else 5
        r_clean = re.sub(r"[0-5]", "", raw_p)
        if target_uses_erhua and idx_ch < len(rec_chars) and rec_chars[idx_ch] == "儿" and rec_tokens:
            prev_clean, prev_tone = rec_tokens[-1]
            if not prev_clean.endswith("r"):
                rec_tokens[-1] = (prev_clean + "r", prev_tone)
                continue
        rec_tokens.append((r_clean, r_tone))

    def _eval_pair(syl: Dict[str, Any], cand_clean: str, cand_tone: int) -> Tuple[float, float, float, bool]:
        variants = syl.get("alt_clean_pinyins") or [syl.get("clean_pinyin", "")]
        r_ini, r_fin = split_pinyin_initial_final(cand_clean)
        best_res: Optional[Tuple[float, float, float, bool]] = None

        for t_clean in variants:
            t_ini, t_fin = split_pinyin_initial_final(t_clean)
            cand_fin_s = score_final_similarity(t_ini, t_fin, r_ini, r_fin, acoustic_conf)
            has_extra_initial = False
            if t_ini:
                cand_init_s = score_initial_similarity(t_ini, r_ini, acoustic_conf)
                cand_w_acc = 0.45 * cand_init_s + 0.55 * cand_fin_s
            elif r_ini not in ("", "y", "w"):
                has_extra_initial = True
                cand_init_s = score_initial_similarity("", r_ini, acoustic_conf)
                cand_w_acc = min(0.45 * cand_init_s + 0.55 * cand_fin_s, 48.0)
            else:
                cand_init_s = cand_fin_s
                cand_w_acc = cand_fin_s

            if cand_init_s < 25.0 and t_ini:
                cand_w_acc = min(cand_w_acc, 38.0)
            elif cand_init_s < 35.0 and t_ini:
                cand_w_acc = min(cand_w_acc, 48.0)

            if cand_fin_s < 25.0:
                cand_w_acc = min(cand_w_acc, 25.0)

            # Both initial and final failed (or orthographic y/w glide with wrong final,
            # or non-exact initial with completely wrong final) -> unrelated syllable
            is_true_consonant_init = t_ini not in ("", "y", "w")
            if (
                ((not is_true_consonant_init or cand_init_s < 48.0) and cand_fin_s < 40.0)
                or (cand_fin_s < 25.0 and cand_init_s < 84.0)
            ):
                cand_init_s = 10.0
                cand_fin_s = 10.0
                cand_w_acc = 10.0

            if best_res is None or cand_w_acc > best_res[0]:
                best_res = (cand_w_acc, cand_init_s, cand_fin_s, has_extra_initial)

        return best_res if best_res is not None else (10.0, 10.0, 10.0, False)

    # Monotonic DP alignment (Needleman-Wunsch) penalizing omissions, insertions, and out-of-order swaps
    T = len(evaluated_syllables)
    R = len(rec_tokens)
    SKIP_PENALTY = 5.0
    dp = [[0.0] * (R + 1) for _ in range(T + 1)]
    back = [[None] * (R + 1) for _ in range(T + 1)]
    for i in range(1, T + 1):
        dp[i][0] = dp[i - 1][0] - SKIP_PENALTY
        back[i][0] = "omit"
    for j in range(1, R + 1):
        dp[0][j] = dp[0][j - 1] - SKIP_PENALTY
        back[0][j] = "ins"

    pair_cache: Dict[Tuple[int, int], Tuple[float, float, float, bool]] = {}
    for i in range(1, T + 1):
        t_tone = evaluated_syllables[i - 1].get("target_tone", 5)
        for j in range(1, R + 1):
            cand_clean, cand_tone = rec_tokens[j - 1]
            res = _eval_pair(evaluated_syllables[i - 1], cand_clean, cand_tone)
            pair_cache[(i - 1, j - 1)] = res
            tone_bonus = 2.0 if cand_tone == t_tone else 0.0
            match_val = dp[i - 1][j - 1] + res[0] + tone_bonus
            omit_val = dp[i - 1][j] - SKIP_PENALTY
            ins_val = dp[i][j - 1] - SKIP_PENALTY
            if match_val >= omit_val and match_val >= ins_val:
                dp[i][j] = match_val
                back[i][j] = "match"
            elif omit_val >= ins_val:
                dp[i][j] = omit_val
                back[i][j] = "omit"
            else:
                dp[i][j] = ins_val
                back[i][j] = "ins"

    aligned_rec_for_target: List[Optional[int]] = [None] * T
    matched_rec_count = 0
    ci, cj = T, R
    while ci > 0 or cj > 0:
        move = back[ci][cj]
        if move == "match":
            aligned_rec_for_target[ci - 1] = cj - 1
            matched_rec_count += 1
            ci -= 1
            cj -= 1
        elif move == "omit":
            ci -= 1
        else:
            cj -= 1

    extra_insertions = max(0, R - matched_rec_count)

    words_out: List[Dict[str, Any]] = []
    word_scores: List[float] = []
    matched_count = 0

    for idx, syl in enumerate(evaluated_syllables):
        t_hanzi = syl.get("hanzi", "")
        t_clean = syl.get("clean_pinyin", "")
        t_ini, t_fin = split_pinyin_initial_final(t_clean)
        r_idx = aligned_rec_for_target[idx]

        if r_idx is None:
            # Omitted target syllable (missing or swapped out of order)
            best_w_acc = 0.0
            best_init_s = 0.0
            best_fin_s = 0.0
            err_type = "Omission"
            phonemes_list = []
            if t_ini:
                phonemes_list.append({"Phoneme": t_ini, "AccuracyScore": 0.0})
            phonemes_list.append({"Phoneme": t_fin or t_clean, "AccuracyScore": 0.0})
        else:
            best_w_acc, best_init_s, best_fin_s, has_extra_initial = pair_cache[(idx, r_idx)]
            if best_w_acc >= 55.0:
                matched_count += 1
                err_type = "None"
            else:
                err_type = "Mispronunciation"

            phonemes_list = []
            if t_ini:
                phonemes_list.append({"Phoneme": t_ini, "AccuracyScore": round(best_init_s, 1)})
                phonemes_list.append({"Phoneme": t_fin or t_clean, "AccuracyScore": round(best_fin_s, 1)})
            elif has_extra_initial:
                phonemes_list.append({"Phoneme": "(extra_initial)", "AccuracyScore": round(best_init_s, 1)})
                phonemes_list.append({"Phoneme": t_fin or t_clean, "AccuracyScore": round(best_fin_s, 1)})
            else:
                phonemes_list.append({"Phoneme": t_fin or t_clean, "AccuracyScore": round(best_fin_s, 1)})

        words_out.append({
            "Word": t_hanzi,
            "AccuracyScore": round(best_w_acc, 1),
            "ErrorType": err_type,
            "Phonemes": phonemes_list
        })
        word_scores.append(best_w_acc)

    raw_overall_acc = float(np.mean(word_scores)) if word_scores else 0.0
    total_spoken_or_target = max(1, len(evaluated_syllables) + extra_insertions)
    insertion_scale = float(len(evaluated_syllables)) / float(total_spoken_or_target)
    overall_acc = raw_overall_acc * insertion_scale
    completeness = 100.0 * float(matched_count) / float(total_spoken_or_target)

    if overall_acc < 35.0:
        fluency = overall_acc
        pron_score = overall_acc
    else:
        fluency = float(np.clip((78.0 + 18.0 * acoustic_conf) * insertion_scale, 35.0, 96.0))
        pron_score = 0.75 * overall_acc + 0.15 * fluency + 0.10 * max(completeness, overall_acc)

    # Display canonical targetHanzi ONLY when both pinyin AND tone match (distinguishes 买 mǎi vs 卖 mài)
    rec_exact_homophone = (
        len(rec_tokens) == len(evaluated_syllables)
        and all(
            rec_tokens[i][0] in (evaluated_syllables[i].get("alt_clean_pinyins") or [evaluated_syllables[i].get("clean_pinyin")])
            and rec_tokens[i][1] in set(
                (evaluated_syllables[i].get("alt_target_tones") or [])
                + [evaluated_syllables[i].get("target_tone"), evaluated_syllables[i].get("base_tone")]
            )
            for i in range(len(evaluated_syllables))
        )
    )
    display_text = target_clean_text if rec_exact_homophone else clean_rec

    return {
        "RecognitionStatus": "Success",
        "Provider": "groq-whisper-large-v3",
        "NBest": [
            {
                "Confidence": round(acoustic_conf, 2),
                "Display": display_text,
                "AccuracyScore": round(overall_acc, 1),
                "FluencyScore": round(fluency, 1),
                "CompletenessScore": round(completeness, 1),
                "PronScore": round(pron_score, 1),
                "ExtraInsertionCount": extra_insertions,
                "WordTimestamps": word_hints if len(word_hints) == len(evaluated_syllables) else [],
                "Words": words_out
            }
        ]
    }


def merge_azure_and_local_assessment(
    target_text: str,
    target_pinyin: str,
    evaluated_syllables: List[Dict[str, Any]],
    audio_meta: Dict[str, Any],
    azure_data: Dict[str, Any],
    resegment_fn: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """
    Fuses Cloud Neural Pronunciation Assessment (Phoneme Initials, Finals, Fluency, Completeness, ASR)
    with Local Chao 5-Scale Tone Sandhi contours into the canonical PronunciationAssessmentResponse schema.
    Uses balanced 3-dimension weighting (30% Initial + 35% Final + 35% Tone) with zero cliff-edge drops
    for beginners, while strictly rejecting unrelated gibberish (< 35 phonetic accuracy).
    """
    if not azure_data or not isinstance(azure_data, dict):
        return None

    rec_status = azure_data.get("RecognitionStatus", "")
    nbest_list = azure_data.get("NBest")
    if rec_status != "Success" or not isinstance(nbest_list, list) or len(nbest_list) == 0:
        logger.info(f"Cloud AI RecognitionStatus='{rec_status}' with empty NBest; rejecting as not_scorable instead of DSP fallback.")
        return {
            "status": "not_scorable",
            "targetText": target_text,
            "targetPinyin": target_pinyin,
            "recognizedText": None,
            "overallScore": None,
            "confidence": "LOW",
            "summaryVi": "Hệ thống nhận diện giọng nói AI không nghe rõ từ mục tiêu trong bản ghi âm.",
            "components": {
                "tonesFeedback": "Không thể tách thanh điệu vì bản ghi âm chưa rõ lời nói."
            },
            "syllables": [],
            "retryAdvice": "Vui lòng giữ micro gần hơn, đọc to rõ ràng từ mục tiêu và thử lại.",
            "limitations": f"Cloud ASR trả về trạng thái '{rec_status}'."
        }

    nbest = nbest_list[0]
    word_timestamps = nbest.get("WordTimestamps") or []
    if resegment_fn is not None and len(word_timestamps) == len(evaluated_syllables) and len(evaluated_syllables) > 1:
        try:
            evaluated_syllables = resegment_fn(word_timestamps)
        except Exception as exc:
            logger.debug(f"Could not resegment syllables with word timestamps: {exc}")

    raw_display = str(nbest.get("Display") or nbest.get("Lexical") or "").strip()
    cleaned_display = raw_display.strip(" 。，！？、.!?,;；：:")
    recognized_text = cleaned_display if cleaned_display else None

    accuracy_score = float(nbest.get("AccuracyScore", 0.0))
    fluency_score = float(nbest.get("FluencyScore", accuracy_score))
    completeness_score = float(nbest.get("CompletenessScore", 100.0))
    azure_conf = float(nbest.get("Confidence", 0.85))
    extra_insertions = int(nbest.get("ExtraInsertionCount", 0) or 0)

    raw_words = nbest.get("Words") or []
    insertion_word_count = sum(1 for w in raw_words if str(w.get("ErrorType", "")) == "Insertion")
    extra_insertions = max(extra_insertions, insertion_word_count)
    words = [w for w in raw_words if str(w.get("ErrorType", "")) != "Insertion"]

    enriched_syllables: List[Dict[str, Any]] = []
    init_scores: List[Tuple[str, str, int]] = []   # (hanzi, initial_str, score)
    final_scores: List[Tuple[str, str, int]] = []  # (hanzi, final_str, score)

    for idx, syl in enumerate(evaluated_syllables):
        syl_copy = dict(syl)
        hanzi_char = syl_copy.get("hanzi", "")
        clean_py = syl_copy.get("clean_pinyin", "")
        initial_py, final_py = split_pinyin_initial_final(clean_py)

        # Strict sequential index alignment (do not scan out-of-order words)
        matched_word = words[idx] if idx < len(words) else None

        local_tone_score = float(syl_copy.get("score", 70))

        if matched_word is not None:
            w_acc = float(matched_word.get("AccuracyScore", accuracy_score))
            err_type = str(matched_word.get("ErrorType", "None"))
            phonemes = matched_word.get("Phonemes") or []

            if err_type == "Omission":
                w_acc = 0.0
                init_s = 0.0 if initial_py else None
                fin_s = 0.0
                local_tone_score = 0.0
                syl_copy["tone_correct"] = False
            elif initial_py:
                if len(phonemes) >= 2:
                    init_s = float(phonemes[0].get("AccuracyScore", w_acc))
                    fin_s = float(np.mean([float(p.get("AccuracyScore", w_acc)) for p in phonemes[1:]]))
                elif len(phonemes) == 1:
                    init_s = float(phonemes[0].get("AccuracyScore", w_acc))
                    fin_s = init_s
                else:
                    init_s = w_acc
                    fin_s = w_acc
            else:
                if len(phonemes) >= 2:
                    # Extraneous consonant initial reported for zero-initial target
                    init_s = float(phonemes[0].get("AccuracyScore", w_acc))
                    fin_s = float(np.mean([float(p.get("AccuracyScore", w_acc)) for p in phonemes[1:]]))
                elif len(phonemes) == 1:
                    init_s = None
                    fin_s = float(phonemes[0].get("AccuracyScore", w_acc))
                    if w_acc < 60.0:
                        fin_s = min(fin_s, w_acc)
                else:
                    init_s = None
                    fin_s = w_acc
        else:
            w_acc = 0.0
            err_type = "Omission"
            init_s = 0.0 if initial_py else None
            fin_s = 0.0
            local_tone_score = 0.0
            syl_copy["tone_correct"] = False

        # Suppress tone score when syllable is omitted or mismatched (< 45 phonetic accuracy)
        # Preserve authentic local Chao 5-Scale tone classification & score when >= 45 (no fake w_acc override)
        if err_type == "Omission" or w_acc < 45.0:
            syl_copy["tone_correct"] = False
            local_tone_score = min(local_tone_score, w_acc)
            syl_copy["feedback"] = "Chưa phát âm đúng âm tiết mục tiêu nên chưa chấm được thanh điệu."
        elif err_type == "Mispronunciation" and w_acc < 55.0:
            local_tone_score = min(local_tone_score, w_acc)

        # Balanced 3-Dimension Syllable Score:
        # 30% Initial (Thanh mẫu) + 35% Final (Vận mẫu) + 35% Tone (Thanh điệu)
        if init_s is not None:
            hybrid_syl_score = int(round(0.30 * init_s + 0.35 * fin_s + 0.35 * local_tone_score))
            if init_s < 35.0:
                hybrid_syl_score = min(hybrid_syl_score, int(round(30.0 + 0.4 * init_s)))
        else:
            hybrid_syl_score = int(round(0.65 * fin_s + 0.35 * local_tone_score))

        if err_type == "Omission" or w_acc < 45.0:
            hybrid_syl_score = min(hybrid_syl_score, int(round(w_acc)))

        syl_copy["initial"] = initial_py
        syl_copy["final"] = final_py
        syl_copy["initial_score"] = int(round(init_s)) if init_s is not None else None
        syl_copy["final_score"] = int(round(fin_s))
        syl_copy["azure_accuracy"] = round(w_acc, 1)
        syl_copy["error_type"] = err_type
        syl_copy["tone_score"] = int(round(local_tone_score))
        syl_copy["score"] = int(np.clip(hybrid_syl_score, 0, 100))

        if initial_py and syl_copy["initial_score"] is not None:
            init_scores.append((hanzi_char, initial_py, syl_copy["initial_score"]))
        if final_py:
            final_scores.append((hanzi_char, final_py, syl_copy["final_score"]))

        enriched_syllables.append(syl_copy)

    # Overall score is the mean of the 3-dimension syllable scores, scaled down for extra inserted syllables
    overall_score = int(round(np.mean([s["score"] for s in enriched_syllables]))) if enriched_syllables else int(round(accuracy_score))
    if extra_insertions > 0 and enriched_syllables:
        overall_score = int(round(overall_score * (float(len(enriched_syllables)) / float(len(enriched_syllables) + extra_insertions))))
    local_tone_avg = float(np.mean([s["tone_score"] for s in enriched_syllables])) if enriched_syllables else accuracy_score

    # Strictly cap when zero target syllables matched (wrong word / unrelated speech)
    if completeness_score == 0.0 and accuracy_score < 45.0:
        overall_score = min(overall_score, int(round(accuracy_score)))
    elif enriched_syllables:
        all_tones_ok = all(s["tone_correct"] for s in enriched_syllables)
        if not all_tones_ok:
            # Clear syllable pronunciation with mismatched tone -> beginner-friendly "Tốt thấp" [62..68],
            # never Easy (>= 85) and never pushed into Again (< 45) if all syllables were clearly spoken
            min_syl_acc = min(float(s.get("azure_accuracy", 0.0)) for s in enriched_syllables)
            if min_syl_acc >= 75.0 and extra_insertions == 0:
                overall_score = int(np.clip(overall_score, 62, 68))
            elif min_syl_acc >= 55.0:
                overall_score = min(overall_score, 68)

    # Determine Confidence
    if azure_conf >= 0.80 and audio_meta.get("snr_db", 15.0) >= 10.0:
        confidence = "HIGH"
    elif azure_conf >= 0.50:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    # 1. Build Initials Feedback (Thanh mẫu)
    if init_scores:
        avg_init = int(round(np.mean([x[2] for x in init_scores])))
        details = [f"'{ini}-' ({hz}: {sc}đ)" for hz, ini, sc in init_scores]
        weak_inits = [f"'{ini}-' ({hz})" for hz, ini, sc in init_scores if sc < 70]
        if avg_init >= 85:
            initials_feedback = f"Chuẩn xác ({avg_init}/100): Phát âm rõ phụ âm đầu {', '.join(details)}."
        elif avg_init >= 65:
            initials_feedback = f"Khá tốt ({avg_init}/100): {', '.join(details)}. Chú ý vị trí đầu lưỡi và độ bật hơi rõ hơn một chút."
        elif avg_init >= 40:
            weak_str = ", ".join(weak_inits) if weak_inits else ", ".join(details)
            initials_feedback = f"Cần cải thiện ({avg_init}/100): Phụ âm đầu {weak_str} hơi lệch, chú ý phân biệt âm bật hơi/quặt lưỡi."
        else:
            weak_str = ", ".join(weak_inits) if weak_inits else ", ".join(details)
            initials_feedback = f"Chưa đạt ({avg_init}/100): Phụ âm đầu {weak_str} không khớp với từ mục tiêu."
    else:
        initials_feedback = "Âm tiết mở đầu bằng nguyên âm (không có phụ âm thanh mẫu), khởi âm rõ ràng."

    # 2. Build Finals Feedback (Vận mẫu)
    if final_scores:
        avg_fin = int(round(np.mean([x[2] for x in final_scores])))
        details = [f"'-{fin}' ({hz}: {sc}đ)" for hz, fin, sc in final_scores]
        weak_fins = [f"'-{fin}' ({hz})" for hz, fin, sc in final_scores if sc < 70]
        if avg_fin >= 85:
            finals_feedback = f"Tròn vành rõ chữ ({avg_fin}/100): Nguyên âm vần {', '.join(details)}."
        elif avg_fin >= 65:
            finals_feedback = f"Khá tốt ({avg_fin}/100): {', '.join(details)}. Mở khẩu hình rộng và giữ hơi đều hơn một chút."
        elif avg_fin >= 40:
            weak_str = ", ".join(weak_fins) if weak_fins else ", ".join(details)
            finals_feedback = f"Cần điều chỉnh khẩu hình ({avg_fin}/100): Phần vần {weak_str} phát âm chưa tròn âm."
        else:
            weak_str = ", ".join(weak_fins) if weak_fins else ", ".join(details)
            finals_feedback = f"Chưa đạt ({avg_fin}/100): Phần vần {weak_str} không khớp với từ mục tiêu."
    else:
        finals_feedback = f"Độ chính xác nguyên âm đạt {int(round(accuracy_score))}/100."

    # 3. Build Tones Feedback (Thanh điệu & Biến điệu)
    tones_fb_list: List[str] = []
    for s in enriched_syllables:
        hz = s["hanzi"]
        t_target = s["target_tone"]
        t_det = s["detected_tone"]
        if s["azure_accuracy"] < 45.0 or s.get("error_type") == "Omission":
            tones_fb_list.append(f"Chữ '{hz}': Chưa phát âm đúng âm tiết nên không tính điểm thanh điệu ({s['score']}đ).")
        elif s.get("error_type") == "Mispronunciation":
            tones_fb_list.append(f"Chữ '{hz}': Âm tiết phát âm còn lệch so với mẫu nên thanh điệu chưa đạt ({s['score']}đ).")
        elif s["tone_correct"]:
            if s.get("sandhi_applied"):
                tones_fb_list.append(f"Chữ '{hz}': Biến điệu chuẩn sang thanh {t_target} ({s['score']}đ).")
            else:
                tones_fb_list.append(f"Chữ '{hz}': Thanh {t_target} phát âm chuẩn ({s['score']}đ).")
        else:
            tones_fb_list.append(f"Chữ '{hz}': Thanh điệu gần đúng (đang nghiêng về thanh {t_det} so với thanh {t_target} chuẩn — {s['score']}đ).")

    tones_feedback = " ".join(tones_fb_list)

    # 4. Build Summary & Retry Advice in Vietnamese
    all_tones_correct = all(s["tone_correct"] for s in enriched_syllables)
    fluency_int = int(round(fluency_score))
    acc_int = int(round(accuracy_score))

    if overall_score >= 85 and all_tones_correct:
        summary_vi = f"Phát âm rất chuẩn từ '{target_text}' ({target_pinyin})!"
        retry_advice = "Duy trì khẩu hình, độ bật hơi và ngữ điệu tự nhiên này ở các từ tiếp theo."
    elif overall_score >= 70:
        summary_vi = f"Phát âm từ '{target_text}' ({target_pinyin}) khá rõ ràng!"
        retry_advice = "Bạn đọc rất sát mẫu rồi, chú ý giữ nguyên âm và cao độ thanh điệu ổn định hơn để đạt trên 90 điểm."
    elif overall_score >= 45:
        summary_vi = f"Đã phát âm gần đúng từ '{target_text}' ({target_pinyin}), cần chỉnh nhẹ khẩu hình hoặc thanh điệu."
        retry_advice = "Hãy xem gợi ý Thanh mẫu / Vận mẫu bên dưới để chỉnh nhẹ âm bị lệch ở lần ôn tiếp theo."
    else:
        if completeness_score == 0.0 and overall_score < 25 and recognized_text:
            summary_vi = f"Bạn đang đọc nhầm sang từ khác ('{recognized_text}') thay vì từ mục tiêu '{target_text}' ({target_pinyin})."
        else:
            summary_vi = f"Phát âm chưa khớp với từ mục tiêu '{target_text}' ({target_pinyin})."
        retry_advice = "Vui lòng nghe kỹ lại âm mẫu, đọc đúng từ mục tiêu và thử lại (thẻ sẽ được ôn lại trong phiên)."

    return {
        "status": "assessed",
        "targetText": target_text,
        "targetPinyin": target_pinyin,
        "recognizedText": recognized_text,
        "overallScore": overall_score,
        "confidence": confidence,
        "summaryVi": summary_vi,
        "pronunciationFeedback": f"Đánh giá AI Đa tầng (Âm vị: {acc_int}/100, Lưu loát: {fluency_int}/100, Thanh điệu: {int(round(local_tone_avg))}/100).",
        "components": {
            "initialsFeedback": initials_feedback,
            "finalsFeedback": finals_feedback,
            "tonesFeedback": tones_feedback
        },
        "syllables": enriched_syllables,
        "retryAdvice": retry_advice,
        "limitations": "Đánh giá bởi Mạng Nơ-ron Âm học AI kết hợp Chao 5-Scale Tone Sandhi."
    }


def _build_engine_unavailable_report(target_text: str, target_pinyin: str, reason: str) -> Dict[str, Any]:
    return {
        "status": "engine_unavailable",
        "targetText": target_text,
        "targetPinyin": target_pinyin,
        "recognizedText": None,
        "overallScore": None,
        "confidence": "LOW",
        "summaryVi": "Hệ thống chấm phát âm AI đám mây (ASR) tạm thời gián đoạn hoặc quá thời gian chờ.",
        "pronunciationFeedback": "Không thể kết nối máy chủ nhận diện giọng nói AI. Điểm số chưa được ghi nhận để bảo toàn lịch ôn tập SRS.",
        "components": {
            "tonesFeedback": "Chưa thể đánh giá vì dịch vụ nhận diện giọng nói đám mây đang gián đoạn."
        },
        "syllables": [],
        "retryAdvice": "Vui lòng thử ghi âm lại sau ít giây hoặc kiểm tra kết nối mạng.",
        "limitations": reason
    }


def assess_with_azure_hybrid(
    pcm: np.ndarray,
    sr: int,
    target_text: str,
    target_pinyin: str,
    evaluated_syllables: List[Dict[str, Any]],
    audio_meta: Dict[str, Any],
    resegment_fn: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """
    Entry point for Hybrid Cloud AI (Azure Speech or Groq Whisper Large-v3) + Local DSP assessment.
    When Cloud AI is disabled (AZURE_SPEECH_ENABLED=false or unconfigured), returns None so the caller uses Local DSP.
    When Cloud AI is enabled/configured, any Cloud ASR error or timeout returns status='engine_unavailable'
    rather than substituting pure local DSP scores into SRS scheduling.
    """
    api_key, region_or_provider, configured = get_azure_config()
    if not configured:
        return None

    try:
        if region_or_provider == "groq-cloud" or api_key.startswith("gsk_"):
            wav_bytes, asr_offset = prepare_asr_wav_and_offset(pcm, sr, pad_silence_sec=0.20)
            cloud_json = call_groq_whisper_pronunciation_api(
                wav_bytes=wav_bytes,
                target_text=target_text,
                evaluated_syllables=evaluated_syllables,
                api_key=api_key,
                asr_offset_sec=asr_offset,
            )
        else:
            wav_bytes = pcm_to_wav_16k_bytes(pcm, sr)
            cloud_json = call_azure_pronunciation_api(
                wav_bytes=wav_bytes,
                target_text=target_text,
                api_key=api_key,
                region=region_or_provider
            )
        if cloud_json is None:
            logger.warning(f"Cloud ASR ({region_or_provider}) failed or timed out for '{target_text}'; returning engine_unavailable.")
            return _build_engine_unavailable_report(
                target_text,
                target_pinyin,
                f"Cloud ASR ({region_or_provider}) không phản hồi hoặc quá thời gian chờ."
            )
        return merge_azure_and_local_assessment(
            target_text=target_text,
            target_pinyin=target_pinyin,
            evaluated_syllables=evaluated_syllables,
            audio_meta=audio_meta,
            azure_data=cloud_json,
            resegment_fn=resegment_fn,
        )
    except Exception as exc:
        logger.warning(f"Unexpected error in assess_with_azure_hybrid: {exc}")
        return _build_engine_unavailable_report(
            target_text,
            target_pinyin,
            f"Lỗi kết nối Cloud ASR: {str(exc)}"
        )
