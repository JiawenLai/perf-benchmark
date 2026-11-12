"""Bounded structural checks, not a semantic language or correctness classifier."""
import unicodedata


_SCRIPT_PREFIXES = {
    "LATIN": "latin", "CJK": "han", "IDEOGRAPHIC": "han", "HIRAGANA": "kana",
    "KATAKANA": "kana", "HANGUL": "hangul", "CYRILLIC": "cyrillic",
    "ARABIC": "arabic", "GREEK": "greek", "HEBREW": "hebrew", "DEVANAGARI": "devanagari",
}


def check_rules(text, settings):
    reasons = set()
    unexpected = 0
    letters = 0
    for character in text:
        category = unicodedata.category(character)
        if category == "Cc" and character not in "\n\r\t":
            reasons.add("control_characters")
        if character == "\ufffd":
            reasons.add("invalid_encoding")
        if settings.allowed_scripts and category.startswith("L"):
            letters += 1
            script = _SCRIPT_PREFIXES.get(unicodedata.name(character, "").split(" ")[0])
            unexpected += script is not None and script not in settings.allowed_scripts
    # Short names, quotations and code identifiers alone do not trigger a script alarm.
    if unexpected >= 32 and unexpected * 2 > letters:
        reasons.add("unexpected_script")
    # Fixed 71 candidate periods bound work to 71 * character_count comparisons.
    # This catches short loops and long power-of-two loops; it does not claim all repetition.
    periods = (*range(1, 65), 128, 256, 512, 1024, 2048, 4096, 8192)
    for period in periods:
        required = max(settings.repeat_min_chars * settings.repeat_count,
                       period * settings.repeat_count)
        if required > len(text):
            continue
        run = period
        for index in range(period, len(text)):
            run = run + 1 if text[index] == text[index - period] else period
            if run >= required:
                reasons.add("repetition_suspected")
                break
        if "repetition_suspected" in reasons:
            break
    return ("fail" if reasons else "pass", tuple(sorted(reasons)))
