import re
import unicodedata
from typing import List, Dict, Any, Tuple, Optional
import pypinyin
from pypinyin import pinyin, Style

PINYIN_TONE_MARKS = {
    'ā': ('a', 1), 'á': ('a', 2), 'ǎ': ('a', 3), 'à': ('a', 4),
    'ē': ('e', 1), 'é': ('e', 2), 'ě': ('e', 3), 'è': ('e', 4),
    'ī': ('i', 1), 'í': ('i', 2), 'ǐ': ('i', 3), 'ì': ('i', 4),
    'ō': ('o', 1), 'ó': ('o', 2), 'ǒ': ('o', 3), 'ò': ('o', 4),
    'ū': ('u', 1), 'ú': ('u', 2), 'ǔ': ('u', 3), 'ù': ('u', 4),
    'ǖ': ('v', 1), 'ǘ': ('v', 2), 'ǚ': ('v', 3), 'ǜ': ('v', 4),
    'ń': ('n', 2), 'ň': ('n', 3), 'ǹ': ('n', 4),
    'ḿ': ('m', 2),
}

# Combining diacritics fallback
_COMBINING_TONE_MAP = {
    '\u0304': 1, # macron (Tone 1)
    '\u0301': 2, # acute (Tone 2)
    '\u030c': 3, # caron (Tone 3)
    '\u0300': 4  # grave (Tone 4)
}

def extract_tone_from_pinyin_syllable(syl: str) -> Tuple[str, int]:
    """
    Extracts base pinyin without tone mark and tone number (1..5).
    5 or 0 is neutral tone. Normalizes to NFC to handle NFD diacritics safely.
    """
    syl = unicodedata.normalize('NFC', syl.strip().lower())
    tone = 5
    clean_chars = []
    for char in syl:
        if char in PINYIN_TONE_MARKS:
            clean, t = PINYIN_TONE_MARKS[char]
            clean_chars.append(clean)
            tone = t
        elif char in _COMBINING_TONE_MAP:
            tone = _COMBINING_TONE_MAP[char]
        elif char.isdigit():
            t_num = int(char)
            if 1 <= t_num <= 5:
                tone = t_num
        elif char == 'ü':
            clean_chars.append('v')
        elif char in ("'", "’", "-", " "):
            continue
        else:
            clean_chars.append(char)
    clean_syl = "".join(clean_chars)
    if tone == 0:
        tone = 5
    return clean_syl, tone

# Build set of valid Mandarin base syllables once from pypinyin dictionary
_TONE_MARK_TRANS = str.maketrans('āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜńňǹḿ', 'aaaaeeeeiiiioooouuuuvvvvnnnm')
_VALID_BASE_SYLLABLES = set()
for _v in pypinyin.pinyin_dict.pinyin_dict.values():
    for _syl in _v.split(','):
        _base = re.sub(r'[0-5]', '', _syl).translate(_TONE_MARK_TRANS).lower()
        if _base:
            _VALID_BASE_SYLLABLES.add(_base)

def _to_base_pinyin(s: str) -> str:
    s_norm = unicodedata.normalize('NFC', s)
    return re.sub(r'[^a-zv]', '', s_norm.translate(_TONE_MARK_TRANS).lower().replace('ü', 'v'))

def segment_pinyin_string(pinyin_str: str, expected_count: int, hanzi_chars: Optional[List[str]] = None, allow_erhua: bool = False) -> List[str]:
    """
    Splits a Pinyin string (which may lack spaces, e.g. 'àihào', 'bàba', 'xièxie', 'diànshìjī', 'xie4xie')
    into exactly expected_count syllables matching Hanzi characters.
    Preserves database tone marks, numbers, and neutral tone.
    """
    if not pinyin_str or expected_count <= 0:
        return []
        
    p_str = unicodedata.normalize('NFC', pinyin_str.strip())
    
    # 1. If already space/hyphen/apostrophe separated and matches expected_count
    parts = [p for p in re.split(r'[\s\-\'\’]+', p_str) if p]
    if len(parts) == expected_count and not any(_to_base_pinyin(p) == 'r' for p in parts):
        return parts
        
    if expected_count == 1:
        return [p_str]
        
    # 2. Backtracking search to partition concatenated string into expected_count valid syllables
    clean = p_str.lower()
    clean_no_punct = re.sub(r'[\'\’\-]', '', clean)
    
    def search(s: str, remaining: int) -> Optional[List[str]]:
        if remaining == 0:
            return [] if not s else None
        # Candidate cannot begin with a digit
        if s and s[0].isdigit():
            return None
        # Search candidate length from 1 up to 9 chars
        for end in range(1, min(len(s) + 1, 10)):
            # If the candidate ends right before a tone digit (1..5), that digit belongs to current syllable!
            # Do NOT leave an orphaned leading digit for the next syllable.
            if end < len(s) and s[end].isdigit():
                continue
            candidate = s[:end]
            base_c = _to_base_pinyin(candidate)
            is_valid_erhua = (
                allow_erhua
                and remaining == 1
                and len(base_c) >= 3
                and base_c.endswith('r')
                and base_c[:-1] in _VALID_BASE_SYLLABLES
            )
            if base_c in _VALID_BASE_SYLLABLES or is_valid_erhua:
                sub = search(s[end:], remaining - 1)
                if sub is not None:
                    return [candidate] + sub
        return None

    res = search(clean_no_punct, expected_count)
    if res and len(res) == expected_count:
        return res
        
    # 3. Fallback: return parts if count matches and has no orphaned 'r'
    return parts if (len(parts) == expected_count and not any(_to_base_pinyin(p) == 'r' for p in parts)) else []

def _get_underlying_tone(char: str, current_base_tone: int) -> int:
    """
    If current_base_tone is 5 (neutral tone), resolves lexical underlying tone from pypinyin dictionary.
    E.g., 个 has base 4 (ge4), 是 has base 4 (shi4).
    """
    if current_base_tone != 5:
        return current_base_tone
    try:
        p_res = pypinyin.pinyin(char, style=Style.TONE3)
        if p_res and p_res[0]:
            match = re.search(r'[1-5]', p_res[0][0])
            if match:
                return int(match.group(0))
    except Exception:
        pass
    return current_base_tone

def parse_target_syllables(hanzi: str, expected_pinyin: str = "") -> List[Dict[str, Any]]:
    """
    Parses Hanzi characters and matching Pinyin into structured syllable definitions.
    Uses intelligent segmentation so database pinyin without spaces is never discarded.
    """
    hanzi = unicodedata.normalize('NFC', hanzi)
    expected_pinyin = unicodedata.normalize('NFC', expected_pinyin)

    # Strip variant annotations like 人(亻), 玉(王/玊), or slash alternatives
    hanzi_clean_str = re.sub(r'\([^)]*\)|（[^）]*）', '', hanzi).strip()
    if '/' in hanzi_clean_str:
        hanzi_clean_str = hanzi_clean_str.split('/')[0].strip()

    pinyin_raw_clean = re.sub(r'\([^)]*\)|（[^）]*）', '', expected_pinyin).strip()
    pinyin_variants = [v.strip() for v in pinyin_raw_clean.split('/') if v.strip()] if '/' in pinyin_raw_clean else ([pinyin_raw_clean] if pinyin_raw_clean else [])
    pinyin_clean_str = pinyin_variants[0] if pinyin_variants else ""

    clean_hanzi = [c for c in hanzi_clean_str if '\u4e00' <= c <= '\u9fff' or '\u3400' <= c <= '\u4dbf']
    if not clean_hanzi:
        clean_hanzi = list(hanzi_clean_str or hanzi.strip())

    pinyin_parts = segment_pinyin_string(pinyin_clean_str, len(clean_hanzi), clean_hanzi)

    # Handle Erhua (e.g., 玩儿 / wánr, 一点儿 / yīdiǎnr) where trailing 儿 merges into preceding syllable
    if len(pinyin_parts) != len(clean_hanzi) and len(clean_hanzi) >= 2 and clean_hanzi[-1] == "儿" and pinyin_clean_str:
        erhua_parts = segment_pinyin_string(pinyin_clean_str, len(clean_hanzi) - 1, clean_hanzi[:-1], allow_erhua=True)
        if len(erhua_parts) == len(clean_hanzi) - 1:
            last_base = _to_base_pinyin(erhua_parts[-1])
            if len(last_base) >= 3 and last_base.endswith('r') and last_base[:-1] in _VALID_BASE_SYLLABLES:
                clean_hanzi = clean_hanzi[:-2] + [clean_hanzi[-2] + "儿"]
                pinyin_parts = erhua_parts

    # If pinyin cannot be segmented or wasn't provided, only then fallback to pypinyin
    if len(pinyin_parts) != len(clean_hanzi):
        generated = pinyin("".join(clean_hanzi), style=Style.TONE)
        if len(generated) == len(clean_hanzi):
            pinyin_parts = [g[0] for g in generated]
        else:
            pinyin_parts = [g[0] for g in pinyin(clean_hanzi, style=Style.TONE)]

    # Collect alternative per-syllable readings from slash variants (e.g. 谁 shéi/shuí, 匸 xǐ/xì)
    alt_parts_per_variant: List[List[str]] = []
    for var_str in pinyin_variants[1:]:
        v_parts = segment_pinyin_string(var_str, len(clean_hanzi), clean_hanzi)
        if len(v_parts) == len(clean_hanzi):
            alt_parts_per_variant.append(v_parts)

    syllables = []
    for i, char in enumerate(clean_hanzi):
        p_str = pinyin_parts[i] if i < len(pinyin_parts) else ""
        clean_syl, base_tone = extract_tone_from_pinyin_syllable(p_str)
        alt_clean_pinyins = [clean_syl] if clean_syl else []
        alt_tones = [base_tone]
        for v_parts in alt_parts_per_variant:
            ac_syl, ac_tone = extract_tone_from_pinyin_syllable(v_parts[i])
            if ac_syl and ac_syl not in alt_clean_pinyins:
                alt_clean_pinyins.append(ac_syl)
            if ac_tone not in alt_tones:
                alt_tones.append(ac_tone)
        syllables.append({
            "index": i,
            "hanzi": char,
            "raw_pinyin": p_str,
            "clean_pinyin": clean_syl,
            "alt_clean_pinyins": alt_clean_pinyins,
            "base_tone": base_tone,
            "target_tone": base_tone,
            "alt_target_tones": alt_tones,
            "sandhi_applied": False,
            "sandhi_note": "Giữ nguyên thanh điệu chuẩn"
        })
        
    return apply_tone_sandhi(syllables)

def apply_tone_sandhi(syllables: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Applies deterministic Mandarin tone sandhi rules to a sequence of syllables.
    Rules:
    1. Third tone sandhi: 3 + 3 -> 2 + 3 (and 3 + 3 + 3)
    2. '不' (bù, base 4):
       - before tone 4 (or neutral tone derived from tone 4) -> tone 2 (bú)
       - before tones 1, 2, 3 -> tone 4 (bù)
       - in question (shì bu shì) -> tone 5 (bu)
    3. '一' (yī, base 1):
       - single word, numbers, or ordinals -> stays tone 1
       - before tone 4 (or neutral tone derived from tone 4) -> tone 2 (yí)
       - before tones 1, 2, 3 -> tone 4 (yì)
       - between reduplicated verbs -> tone 5 (yi)
    4. Half 3rd tone (bàn shàng 21): tone 3 before non-tone 3
    """
    n = len(syllables)
    if n <= 1:
        return syllables
        
    # Check for '不' sandhi
    for i in range(n):
        syl = syllables[i]
        if syl["hanzi"] == "不":
            # Check if in A-not-A question e.g., 好不好, 是不是
            if i > 0 and i < n - 1 and syllables[i-1]["hanzi"] == syllables[i+1]["hanzi"]:
                syl["target_tone"] = 5
                syl["sandhi_applied"] = True
                syl["sandhi_note"] = "Biến điệu chữ '不' trong câu hỏi chính phản thành thanh nhẹ (bu)"
            elif syl.get("base_tone") == 5:
                syl["target_tone"] = 5
                syl["sandhi_note"] = "Giữ nguyên thanh nhẹ chữ '不' (bu)"
            elif i < n - 1:
                next_tone = _get_underlying_tone(syllables[i+1]["hanzi"], syllables[i+1]["base_tone"])
                if next_tone == 4:
                    syl["target_tone"] = 2
                    syl["sandhi_applied"] = True
                    syl["sandhi_note"] = f"Biến điệu chữ '不' trước thanh 4 ('{syllables[i+1]['hanzi']}') thành thanh 2 (bú)"
                else:
                    syl["target_tone"] = 4
                    syl["sandhi_note"] = "Chữ '不' trước thanh 1, 2, 3 giữ nguyên thanh 4 (bù)"

    # Check for '一' sandhi
    _YI_PREV_KEEP_T1 = ("第", "周", "十", "初", "百", "千", "万", "零", "统", "唯", "单", "专", "之")
    _YI_NEXT_KEEP_T1 = ("月", "号", "楼", "班", "一", "二", "三", "四", "五", "六", "七", "八", "九")
    for i in range(n):
        syl = syllables[i]
        if syl["hanzi"] == "一":
            # Check if between repeated verbs e.g., 看一看, 想一想
            if i > 0 and i < n - 1 and syllables[i-1]["hanzi"] == syllables[i+1]["hanzi"]:
                syl["target_tone"] = 5
                syl["sandhi_applied"] = True
                syl["sandhi_note"] = "Biến điệu chữ '一' kẹp giữa động từ lặp lại thành thanh nhẹ (yi)"
            elif syl.get("base_tone") == 5:
                syl["target_tone"] = 5
                syl["sandhi_note"] = "Giữ nguyên thanh nhẹ chữ '一' (yi)"
            elif i < n - 1:
                prev_char = syllables[i-1]["hanzi"] if i > 0 else ""
                prev2 = (syllables[i-2]["hanzi"] + syllables[i-1]["hanzi"]) if i >= 2 else ""
                next_char = syllables[i+1]["hanzi"]
                if prev_char in _YI_PREV_KEEP_T1 or prev2 in ("星期", "礼拜") or next_char in _YI_NEXT_KEEP_T1:
                    syl["target_tone"] = 1
                    syl["sandhi_note"] = "Chữ '一' mang nghĩa số thứ tự/số đếm/từ cố định giữ nguyên thanh 1 (yī)"
                else:
                    next_tone = _get_underlying_tone(syllables[i+1]["hanzi"], syllables[i+1]["base_tone"])
                    if next_tone == 4:
                        syl["target_tone"] = 2
                        syl["sandhi_applied"] = True
                        syl["sandhi_note"] = f"Biến điệu chữ '一' trước thanh 4 ('{syllables[i+1]['hanzi']}') thành thanh 2 (yí)"
                    elif next_tone in (1, 2, 3):
                        syl["target_tone"] = 4
                        syl["sandhi_applied"] = True
                        syl["sandhi_note"] = f"Biến điệu chữ '一' trước thanh {next_tone} ('{syllables[i+1]['hanzi']}') thành thanh 4 (yì)"

    # Check for Third Tone Sandhi (3 + 3)
    # Right-to-left scan for consecutive tone 3s
    i = 0
    while i < n - 1:
        if syllables[i]["target_tone"] == 3 and syllables[i+1]["target_tone"] == 3:
            # Check 3 consecutive 3s e.g., 3 + 3 + 3
            if i + 2 < n and syllables[i+2]["target_tone"] == 3:
                # 3 + 3 + 3 -> 2 + 2 + 3
                syllables[i]["target_tone"] = 2
                syllables[i]["sandhi_applied"] = True
                syllables[i]["sandhi_note"] = "Biến điệu 3+3+3: Âm tiết đầu biến thành thanh 2"
                syllables[i+1]["target_tone"] = 2
                syllables[i+1]["sandhi_applied"] = True
                syllables[i+1]["sandhi_note"] = "Biến điệu 3+3+3: Âm tiết giữa biến thành thanh 2"
                i += 2
            else:
                # 3 + 3 -> 2 + 3
                syllables[i]["target_tone"] = 2
                syllables[i]["sandhi_applied"] = True
                syllables[i]["sandhi_note"] = f"Biến điệu hai thanh 3: '{syllables[i]['hanzi']}' biến thành thanh 2 trước '{syllables[i+1]['hanzi']}'"
                i += 1
        elif syllables[i]["target_tone"] == 3 and syllables[i+1]["target_tone"] != 3:
            # Half 3rd tone (bàn shàng)
            syllables[i]["sandhi_note"] = "Thanh 3 đứng trước âm tiết khác đọc trầm nửa thanh (bàn shàng 21)"
            i += 1
        else:
            i += 1

    return syllables
