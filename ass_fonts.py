"""Prepare a standalone ASS using the original MKV fonts as evidence."""

import base64
from collections import defaultdict
from functools import lru_cache
import hashlib
import io
import logging
import os
from pathlib import Path
import re
import tomllib
import unicodedata
from xml.etree import ElementTree

from fontTools import subset
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTCollection, TTFont, TTLibError


def loader_config():
    override = os.environ.get("SUBTITLE_FONT_HELPER_CONFIG")
    if override:
        return Path(override)
    local = Path(__file__).resolve().parent / "data" / "font-helper-path.txt"
    if local.is_file():
        return Path(local.read_text(encoding="utf-8-sig").strip())
    return Path(__file__).resolve().parent / "SubtitleFontHelper.toml"


LOADER_CONFIG = loader_config()
WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
FAMILY_TAG = re.compile(r"(\\fn)([^\\}]+)")
STATE_TAG = re.compile(r"\\(fn|r|p(?=\s*\d))([^\\}]*)")
ENCODING = bytes.maketrans(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
                          bytes(range(33, 97)))
NAME_IDS = (1, 4, 6, 16, 18, 21)
logging.getLogger("fontTools.subset").setLevel(logging.WARNING)


def normalize(name):
    return unicodedata.normalize("NFKC", name).strip().casefold()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_faces(path):
    if path.suffix.lower() == ".ttc":
        return TTCollection(path).fonts
    return [TTFont(path)]


def read_styles(lines):
    section = ""
    formats = {}
    styles = {}
    events = []
    for index, line in enumerate(lines):
        if line.startswith("[") and line.endswith("]"):
            section = line.casefold()
        elif line.startswith("Format:") and section in ("[v4+ styles]", "[events]"):
            formats[section] = [part.strip().casefold() for part in line[7:].split(",")]
        elif line.startswith("Style:") and section == "[v4+ styles]":
            row = line[6:].lstrip().split(",")
            fields = formats.get(section, [])
            if len(row) == len(fields) and {"name", "fontname"} <= set(fields):
                styles[row[fields.index("name")].strip()] = (index, row, fields.index("fontname"))
        elif line.startswith("Dialogue:") and section == "[events]":
            fields = formats.get(section, [])
            if {"style", "text"} <= set(fields) and fields[-1] == "text":
                row = line[9:].lstrip().split(",", len(fields) - 1)
                if len(row) == len(fields):
                    events.append((index, row, fields.index("style")))
    if not styles or not events:
        raise ValueError("无法安全解析 ASS 样式或对白")
    return styles, events


def character_usage(styles, events):
    families = {style: row[font].strip() for style, (_, row, font) in styles.items()}
    uses = defaultdict(set)
    for _, row, style_index in events:
        style = row[style_index].strip()
        family = families.get(style, families.get("Default", ""))
        drawing = False
        for part in re.split(r"(\{[^}]*\})", row[-1]):
            if part.startswith("{") and part.endswith("}"):
                for kind, value in STATE_TAG.findall(part):
                    value = value.strip()
                    if kind == "fn":
                        family = value or families.get(style, "")
                    elif kind == "r":
                        family = families.get(value or style, "")
                    elif kind == "p":
                        drawing = value != "0"
            elif part and family and not drawing:
                visible = re.sub(r"\\[nN]", "", part).replace(r"\h", "\u00a0")
                uses[family.lstrip("@")].update(map(ord, visible))
    return {family: points for family, points in uses.items() if points}


def index_faces():
    by_name = defaultdict(list)
    if not LOADER_CONFIG.is_file():
        return by_name
    with LOADER_CONFIG.open("rb") as stream:
        indexes = tomllib.load(stream).get("index_files", [])
    for config in indexes:
        index = LOADER_CONFIG.parent / os.path.expandvars(config["path"])
        if not index.is_file():
            continue
        info = index.stat()
        for name, faces in read_index((index, info.st_mtime_ns, info.st_size)).items():
            by_name[name].extend(faces)
    return by_name


@lru_cache(maxsize=8)
def read_index(signature):
    index = signature[0]
    by_name = defaultdict(list)
    for row in ElementTree.parse(index).getroot():
        if row.tag != "FontFace":
            continue
        names = tuple((item.tag, item.text) for item in row if item.text)
        face = (index.parent / row.attrib["path"], int(row.attrib["index"]),
                int(row.get("weight", "400")), int(row.get("oblique", "0")), names)
        for key in {normalize(name) for _, name in names}:
            by_name[key].append(face)
    return by_name


def font_names(font):
    return {normalize(row.toUnicode()) for row in font["name"].names if row.nameID in NAME_IDS}


def reusable_index_name(requested, source, face_number, font, names, index, hashes):
    if source not in hashes:
        hashes[source] = digest(source)
    source_hash = hashes[source]
    weight = font["OS/2"].usWeightClass
    matches = []
    for candidate in dict.fromkeys(face for name in names for face in index.get(name, [])):
        path, number, _, _, entries = candidate
        if number != face_number or not path.is_file():
            continue
        if path not in hashes:
            hashes[path] = digest(path)
        if hashes[path] == source_hash:
            matches.extend(name for kind, name in entries if kind in ("Win32FamilyName", "FullName"))
    preferred = [requested, font["name"].getDebugName(1), *matches]
    for name in dict.fromkeys(n for n in preferred if n and n in matches):
        # Once the indexed name is anchored to the original face, let the renderer
        # choose between same-name faces of the same weight, including OTF and TTF.
        if any(hashes.get(path) == source_hash and number == face_number and indexed_weight == weight
               for path, number, indexed_weight, _, _ in index[normalize(name)]):
            return name
    return None


def reusable_system_name(filename, face_number, original, points):
    path = WINDOWS_FONTS / filename
    if not path.is_file():
        return None
    candidates = read_faces(path)
    if face_number >= len(candidates):
        return None
    candidate = candidates[face_number]
    if (candidate["head"].unitsPerEm != original["head"].unitsPerEm or
            candidate["OS/2"].usWeightClass != original["OS/2"].usWeightClass):
        return None
    original_map, candidate_map = original.getBestCmap(), candidate.getBestCmap()
    if not points <= candidate_map.keys():
        return None
    original_glyphs, candidate_glyphs = original.getGlyphSet(), candidate.getGlyphSet()

    def outline(glyphs, name):
        pen = DecomposingRecordingPen(glyphs)
        glyphs[name].draw(pen)
        return glyphs[name].width, pen.value

    if all(outline(original_glyphs, original_map[point]) ==
           outline(candidate_glyphs, candidate_map[point]) for point in points):
        return candidate["name"].getDebugName(4)
    return None


def embedded_subset(path, face_number, codes, source_hash):
    # Different subsets of the same font deliberately get different internal names.
    key = hashlib.sha256((source_hash + ":" + str(face_number) + ":" +
                          ",".join(map(str, sorted(codes)))).encode()).hexdigest()[:16]
    alias = "AniRss " + key
    ps_name = "AniRss-" + key
    font = TTFont(path, fontNumber=face_number)
    cutter = subset.Subsetter()
    cutter.populate(unicodes=codes)
    cutter.subset(font)
    if not codes <= font.getBestCmap().keys():
        raise ValueError("字体子集缺少需要的字符")
    names = font["name"]
    replaced = {1, 3, 4, 6, 16, 18, 20, 21, 25}
    old_subfamily = names.getDebugName(2) or "Regular"
    names.names = [name for name in names.names if name.nameID not in replaced]
    for tag, value in {1: alias, 2: old_subfamily, 3: alias, 4: alias,
                       6: ps_name, 16: alias, 17: old_subfamily}.items():
        names.setName(value, tag, 3, 1, 0x409)
        names.setName(value, tag, 1, 0, 0)
    suffix = ".otf" if "CFF " in font or "CFF2" in font else ".ttf"
    if "CFF " in font:
        cff = font["CFF "].cff
        top = cff.topDictIndex[0]
        cff.fontNames[0] = ps_name
        top.FamilyName = alias
        top.FullName = alias
    with io.BytesIO() as stream:
        font.save(stream)
        data = stream.getvalue()
    encoded = base64.b64encode(data).rstrip(b"=").translate(ENCODING).decode("ascii")
    body = "\n".join(encoded[i:i + 80] for i in range(0, len(encoded), 80))
    return alias, f"fontname: anirss-{key}{suffix}\n{body}\n\n"


def prepare_ass(target, attachments):
    """Resolve only uniquely identified source faces. Keep unfamiliar ASS unchanged."""
    text = target.read_text(encoding="utf-8-sig")
    if re.search(r"^\[Fonts\]\s*$", text, re.I | re.M):
        return
    lines = text.splitlines()
    styles, events = read_styles(lines)
    points_by_family = character_usage(styles, events)
    faces = []
    for path, filename in attachments:
        try:
            faces.extend((path, filename, number, font, font_names(font))
                         for number, font in enumerate(read_faces(path)))
        except (OSError, ValueError, KeyError, TTLibError):
            logging.exception("Could not read original ASS attachment: %s", filename)
    try:
        index = index_faces()
    except (OSError, ValueError, KeyError, ElementTree.ParseError):
        logging.exception("Could not read subtitle daemon font index")
        index = {}
    hashes, mapping, embeds = {}, {}, {}
    for family, points in points_by_family.items():
        visible = {point for point in points if not chr(point).isspace()}
        candidates = [face for face in faces
                      if normalize(family) in face[4] and visible <= (face[3].getBestCmap() or {}).keys()]
        if len(candidates) != 1:
            logging.warning("ASS font unresolved: %s (%d original faces)", family, len(candidates))
            continue
        path, filename, number, font, names = candidates[0]
        covered = points & font.getBestCmap().keys()
        try:
            reusable = (reusable_index_name(family, path, number, font, names, index, hashes)
                        or reusable_system_name(filename, number, font, covered))
            if reusable:
                mapping[family] = reusable
                logging.info("ASS font reusable: %s -> %s", family, reusable)
                continue
            alias, data = embedded_subset(path, number, covered, hashes[path])
            mapping[family] = alias
            embeds[alias] = data
            logging.info("ASS font embedded: %s -> %s (%d characters)", family, alias, len(covered))
        except (OSError, ValueError, KeyError, TTLibError):
            logging.exception("Could not prepare ASS font: %s", family)
    if not mapping:
        return

    def replace(name):
        family = name.strip().lstrip("@")
        if family not in mapping:
            return name
        return ("@" if name.strip().startswith("@") else "") + mapping[family]

    for index, row, font in styles.values():
        row[font] = replace(row[font])
        lines[index] = "Style: " + ",".join(row)
    for index, row, _ in events:
        row[-1] = re.sub(r"\{[^}]*\}", lambda block: FAMILY_TAG.sub(
            lambda match: match[1] + replace(match[2]), block[0]), row[-1])
        lines[index] = "Dialogue: " + ",".join(row)
    if embeds:
        section = next(i for i, line in enumerate(lines) if line.casefold() == "[events]")
        lines.insert(section, "\n[Fonts]\n" + "".join(embeds.values()).rstrip() + "\n")
    temporary = target.with_suffix(".fonts.tmp")
    try:
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
