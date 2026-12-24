"""位号的统一写法。存储和比较都经过这里，图面原文另留在证据中。"""

import re
import unicodedata

# U+2010 至 U+2015 各类连字符与破折号，U+2212 减号。
DASHES = dict.fromkeys([*range(0x2010, 0x2016), 0x2212], "-")


def normalize_tag(value):
    """NFKC，破折号统一为 ASCII 短横线，转大写并去首尾空白。"""
    if not isinstance(value, str):
        raise ValueError(f"位号须为字符串，实为 {type(value).__name__}")
    text = unicodedata.normalize("NFKC", value).translate(DASHES)
    return re.sub(r"\s+", " ", text).strip().upper()


def compact_tag(value):
    """比较用的键，只保留字母和数字。"""
    return re.sub("[^A-Z0-9]", "", normalize_tag(value))
