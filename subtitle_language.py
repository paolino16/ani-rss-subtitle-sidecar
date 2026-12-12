"""Identify a subtitle's Chinese script without changing its contents."""

from functools import lru_cache
import logging
import re


SIMPLE = re.compile(r"简|簡|(?<![a-z])(?:jpsc|chs|hans|zh[-_]cn|zh[-_]sg|simplified|gbk?)(?![a-z])", re.I)
TRADITIONAL = re.compile(r"繁|(?<![a-z])(?:jptc|cht|hant|zh[-_](?:tw|hk|mo)|traditional|big5)(?![a-z])", re.I)
CHINESE = re.compile(r"中文|中日|日中|chinese|(?<![a-z])(?:zh|zho|chi|cmn)(?![a-z])", re.I)
KANA = re.compile(r"[\u3041-\u30ff\uff66-\uff9f]")
HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]")
TEXT_FORMATS = {".ass", ".ssa", ".srt", ".vtt"}


def label_language(title, language=""):
    label = f"{title} {language}"
    simple, traditional = SIMPLE.search(label), TRADITIONAL.search(label)
    if simple and traditional:
        return "zh"
    if simple:
        return "chs"
    if traditional:
        return "cht"
    if CHINESE.search(label):
        return "zh"
    if language.lower() in ("ja", "jpn") or re.search(r"\bjapanese\b|日语|日語|日本語", title, re.I):
        return "ja"
    if language.lower() in ("en", "eng") or re.search(r"\benglish\b|英语|英語", title, re.I):
        return "en"
    return "und"


@lru_cache(maxsize=1)
def converters():
    from opencc import OpenCC
    return OpenCC("s2t"), OpenCC("t2s")


def sample_lines(path):
    raw = path.read_bytes()
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = raw.decode(encoding)
    if path.suffix.lower() in (".ass", ".ssa"):
        lines = []
        event_fields = []
        in_events = False
        for line in text.splitlines():
            if line.startswith("["):
                in_events = line.strip().casefold() == "[events]"
            if in_events and line.casefold().startswith("format:"):
                event_fields = [x.strip().casefold() for x in line.split(":", 1)[1].split(",")]
            if in_events and line.casefold().startswith("dialogue:"):
                count = len(event_fields) if event_fields and event_fields[-1] == "text" else 10
                fields = line.split(":", 1)[1].split(",", count - 1)
                if len(fields) == count:
                    plain = re.sub(r"\{[^}]*\}", "", fields[-1])
                    lines.extend(re.split(r"\\[nN]", plain))
    else:
        lines = [re.sub(r"<[^>]*>", "", line) for line in text.splitlines() if "-->" not in line]
    lines = [line for line in lines if not KANA.search(line) and HAN.search(line)]
    step = max(1, len(lines) // 120)
    return lines[::step]


def content_language(path):
    if path.suffix.lower() not in TEXT_FORMATS:
        return None
    try:
        lines = sample_lines(path)
        to_traditional, to_simple = converters()
    except (ImportError, OSError, UnicodeError, ValueError):
        logging.info("Subtitle text could not be classified: %s", path.name)
        return None
    simple = traditional = 0
    for char in {char for line in lines for char in HAN.findall(line)}:
        simple_change = to_traditional.convert(char) != char
        traditional_change = to_simple.convert(char) != char
        simple += simple_change and not traditional_change
        traditional += traditional_change and not simple_change
    if simple >= 3 and simple >= 3 * max(1, traditional):
        return "chs"
    if traditional >= 3 and traditional >= 3 * max(1, simple):
        return "cht"
    return None
