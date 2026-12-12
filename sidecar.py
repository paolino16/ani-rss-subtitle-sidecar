import argparse
import hashlib
import http.cookiejar
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPCookieProcessor, urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
ANI = Path.home() / "ani-rss"
PORT = 17790
CATEGORY = "ani-rss-subtitle-only"
VIDEO = {".mkv", ".mp4", ".m4v", ".webm"}
SUBTITLES = {".ass", ".ssa", ".srt", ".sup", ".vtt"}
CODECS = {"ass": "ass", "ssa": "ssa", "subrip": "srt", "hdmv_pgs_subtitle": "sup", "webvtt": "vtt"}
ADD_CONFIRM_SECONDS = 60
WINDOWS_PROCESS_INIT_FAILURE = 0xC0000142
SUBTITLE_PROCESS_RETRY = "字幕工具暂时无法启动，稍后重试"
DOWNLOAD_LOOKUP_ERRORS = {
    "qBittorrent 拒绝该种子",
    "下载任务未出现，请检查 qBittorrent 后重试",
    "qBittorrent 尚未返回对应哈希的任务",
    "存在其他用途的同哈希任务，未接管",
    SUBTITLE_PROCESS_RETRY,
}
SCRIPT_NAME = "ani-rss-subtitles.user.js"
PUBLIC_SCRIPT = ROOT / "userscript" / SCRIPT_NAME
PAIRING_MARKER = "const initialPairing = '';"
STORE_LOCK = threading.Lock()
CONVERSION_LOCK = threading.Lock()
POLL_LOCK = threading.Lock()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def state():
    path = DATA / "state.json"
    return read_json(path) if path.exists() else {"rules": {}, "jobs": {}}


def update(section, key, changes):
    with STORE_LOCK:
        doc = state()
        doc[section].setdefault(key, {}).update(changes)
        write_json(DATA / "state.json", doc)
        return doc[section][key]


class ServiceUnavailable(RuntimeError):
    """A transport error where it is safe to look up the task again."""


def fetch_bytes(open_request, request, service, timeout, limit=-1):
    try:
        with open_request(request, timeout=timeout) as response:
            return response.read(limit)
    except HTTPError as error:
        if error.code not in (408, 429, 500, 502, 503, 504):
            raise
        raise ServiceUnavailable(f"{service} 返回 HTTP {error.code}") from error
    except (URLError, TimeoutError, ConnectionError) as error:
        reason = getattr(error, "reason", error)
        code = getattr(reason, "winerror", None) or getattr(reason, "errno", None)
        message = "拒绝连接" if code in (10061, 111) else "连接失败"
        raise ServiceUnavailable(f"{service} {message}" + (f" ({code})" if code else "")) from error


class Clients:
    def __init__(self):
        self.config = read_json(ANI / "config.v2.json")
        self.ani = "http://localhost:7789/api/"
        self.qb = self.config["downloadToolHost"].rstrip("/")
        if self.config.get("downloadToolType") != "qBittorrent":
            raise ValueError("当前仅支持 qBittorrent")
        self.local = build_opener()
        self.qsession = None

    def ani_post(self, route, body=None):
        headers = {"api-key": self.config["apiKey"], "Content-Type": "application/json"}
        request = Request(self.ani + route, headers=headers,
                          data=json.dumps(body, ensure_ascii=False).encode() if body is not None else b"")
        payload = json.loads(fetch_bytes(self.local.open, request, "ANI-RSS", 35))
        if payload.get("code") != 200:
            raise RuntimeError(payload.get("message", "ANI-RSS 请求失败"))
        return payload.get("data")

    def qb_call(self, endpoint, fields=None, torrent_bytes=None):
        if self.qsession is None:
            self.qsession = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
            result = self.qb_call("auth/login", {
                "username": self.config["downloadToolUsername"],
                "password": self.config["downloadToolPassword"]})
            if result not in (b"", b"Ok."):
                raise RuntimeError("qBittorrent 登录失败")
        headers = {"Referer": self.qb + "/"}
        data = urlencode(fields).encode() if fields is not None else None
        if torrent_bytes is not None:
            boundary = secrets.token_hex(18)
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
                     for key, value in fields.items()]
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="torrents"; filename="subtitle.torrent"\r\n'
                      'Content-Type: application/x-bittorrent\r\n\r\n'.encode(),
                      torrent_bytes, f'\r\n--{boundary}--\r\n'.encode()]
            data = b"".join(parts)
            headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        request = Request(self.qb + "/api/v2/" + endpoint, data=data, headers=headers)
        return fetch_bytes(self.qsession.open, request, "qBittorrent", 20)

    def torrent(self, info_hash):
        rows = json.loads(self.qb_call("torrents/info?" + urlencode({"hashes": info_hash})))
        return next(iter(rows), None)

    @staticmethod
    def subscriptions():
        # Read the complete persisted object, including fields absent from the list DTO.
        return read_json(ANI / "ani.v2.json")

    def candidates(self, subscription, rule):
        source = rule["source"]
        if self.config.get("fileExist"):
            # Upstream preview can write a deduplication record when a same-episode file exists.
            raise RuntimeError("当前 ANI-RSS 开启了自动跳过，暂停使用其预览接口")
        # The HTTP listener opens before subscription deserialization finishes.
        # Previewing during that window can race the upstream date parser.
        if not self.ani_post("listAni")["total"]:
            raise RuntimeError("ANI-RSS 正在加载订阅，等待下次检查")
        clone = {**subscription, "url": source["url"], "subgroup": source.get("matchLabel", source["label"]),
                 "offset": source["offset"], "standbyRssList": []}
        return self.ani_post("previewAni", clone)["items"]


def find_subscription(client, sub_id):
    return next((a for a in client.subscriptions() if str(a["id"]) == sub_id), None)


def source_key(sub_id, url):
    return hashlib.sha256((sub_id + "\n" + url).encode()).hexdigest()[:24]


def version_character(char):
    return unicodedata.category(char)[0] in "LMN" or char in " _-&·."


def subtitle_version(label, mode, custom=""):
    if mode == "group":
        value = unicodedata.normalize("NFKC", label)
        value = "".join(char if version_character(char) else "-" for char in value)
        value = re.sub(r"\.{2,}", ".", value[:60]).strip(" .-_&·")
        return value or "字幕源"
    value = unicodedata.normalize("NFKC", custom).strip()
    if not 1 <= len(value) <= 60 or not all(version_character(char) for char in value) or any(
            not piece.strip() for piece in value.split(".")):
        raise ValueError("后缀长度须为 1–60，可用中文、字母、数字、空格及 - _ & ·，句点只能用于分段")
    return value


def public_rules(sub_id):
    with STORE_LOCK:
        doc = state()
    return [{k: v for k, v in rule.items() if k != "pilotHash"}
            | {"jobs": [{k: j.get(k) for k in ("episode", "status", "detail", "retryAt")}
                        for j in doc["jobs"].values() if j["rule"] == rule["id"] and j["status"] != "removed"][-8:]}
            for rule in doc["rules"].values() if rule["subscription"] == sub_id]


def install_rule(sub_id, url, start, language="chs", version=""):
    if not isinstance(start, int) or start < 1 or language not in ("chs", "cht"):
        raise ValueError("请填写有效的起始集数和字幕语言")
    with CONVERSION_LOCK:
        client = Clients()
        subscription = find_subscription(client, sub_id)
        if subscription is None:
            raise ValueError("找不到订阅")
        before = subscription.get("standbyRssList") or []
        source = next((x for x in before if x["url"] == url), None)
        rules = state()["rules"]
        existing = next((rule for rule in rules.values()
                         if rule["subscription"] == sub_id and rule["source"]["url"] == url), None)
        key = existing["id"] if existing else source_key(sub_id, url)
        if existing is None and key in rules:
            key = secrets.token_hex(12)
        if source is None and existing and existing["status"] == "active":
            return existing
        if source is None and not existing:
            raise ValueError("请先在 ANI-RSS 保存备用源")
        if existing and existing["status"] == "paused":
            raise ValueError("这条规则已暂停，请用状态按钮恢复")
        if not existing:
            label = str(source.get("label") or "字幕源")
            mode = "custom" if version else "group"
            version = subtitle_version(label, mode, version)
            if any(other["subscription"] == sub_id and
                   other["version"].casefold() == version.casefold() for other in rules.values()):
                raise ValueError("该字幕文件后缀已被此订阅的另一个字幕源使用，请先调整其命名")
            rule = {"id": key, "subscription": sub_id, "source": source, "version": version,
                    "versionMode": mode, "start": start, "language": language, "status": "converting"}
            update("rules", key, rule)
        if source is not None:
            client.ani_post("setAni?move=false", {**subscription,
                "standbyRssList": [x for x in before if x["url"] != url]})
        fresh = find_subscription(client, sub_id)
        if fresh is None or any(x["url"] == url for x in fresh.get("standbyRssList") or []):
            raise RuntimeError("尚未核实备用源已从 ANI-RSS 移出，后台不会下载")
        return update("rules", key, {"status": "active", "detail": "等待 RSS"})


def edit_rule(sub_id, args):
    if not all(isinstance(args[name], str) for name in ("label", "url", "version")):
        raise ValueError("字幕组、RSS 和后缀必须是文本")
    label, url, version = (args[name].strip() for name in ("label", "url", "version"))
    mode = args.get("versionMode", "custom")
    offset, start, language = (args[name] for name in ("offset", "start", "language"))
    address = urlsplit(url)
    if not label or len(label) > 100:
        raise ValueError("请填写 1–100 个字符的字幕组名")
    if (address.scheme not in ("https", "http") or not address.hostname or
            address.username or address.password or any(c.isspace() for c in url) or len(url) > 4096):
        raise ValueError("请填写有效的 HTTP 或 HTTPS RSS 地址")
    if type(offset) is not int or abs(offset) > 10000:
        raise ValueError("偏移必须为 -10000 到 10000 之间的整数")
    if type(start) is not int or not 1 <= start <= 10000 or language not in ("chs", "cht"):
        raise ValueError("请填写有效的起始集数和字幕语言")
    if mode not in ("custom", "group"):
        raise ValueError("请选择跟随字幕组名或自定义后缀")
    version = subtitle_version(label, mode, version)
    with POLL_LOCK, CONVERSION_LOCK:
        doc = state()
        rule = doc["rules"].get(args["rule"])
        if not rule or rule["subscription"] != sub_id or rule["status"] == "converting":
            raise ValueError("找不到可编辑的字幕源")
        subscription = find_subscription(Clients(), sub_id)
        if not subscription:
            raise ValueError("原订阅已不存在")
        if url == subscription["url"] or any(row["url"] == url for row in subscription.get("standbyRssList") or []):
            raise ValueError("这条 RSS 已在原生主源或备用源中使用")
        if any(other["id"] != rule["id"] and other["subscription"] == sub_id
               and (other["source"]["url"] == url or other["version"].casefold() == version.casefold())
               for other in doc["rules"].values()):
            raise ValueError("该 RSS 或字幕文件后缀已被另一个字幕源使用")
        source = {"label": label, "url": url, "offset": offset}
        if url == rule["source"]["url"]:
            match_label = rule["source"].get("matchLabel", rule["source"]["label"])
            if match_label != label:
                source["matchLabel"] = match_label
        changes = {"source": source, "start": start, "language": language,
                   "version": version, "versionMode": mode}
        if all(rule.get(key, "custom" if key == "versionMode" else None) == value
               for key, value in changes.items()):
            return
        changes_selection = ((url, offset, start, language) !=
                             (rule["source"]["url"], rule["source"].get("offset", 0),
                              rule["start"], rule["language"]))
        if changes_selection and any(job["rule"] == rule["id"] and job["status"] in
                                     ("adding", "downloading", "waiting") for job in doc["jobs"].values()):
            raise ValueError("这条来源还有进行中的任务，暂不能改 RSS、偏移、集数或语言；仍可编辑后缀")
        update("rules", rule["id"], changes | {"detail": "设置已保存"})


def run_subtitle_tool(command, timeout):
    for attempt in range(3):
        try:
            return subprocess.run(command, capture_output=True, check=True, timeout=timeout,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.CalledProcessError as error:
            if error.returncode & 0xFFFFFFFF != WINDOWS_PROCESS_INIT_FAILURE:
                raise
            if attempt == 2:
                raise RuntimeError(SUBTITLE_PROCESS_RETRY) from error
            time.sleep(0.3)


def probe(path):
    result = run_subtitle_tool(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)], 60)
    return json.loads(result.stdout)["streams"]


def checked_child(root, relative):
    resolved = (root / relative).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("文件路径超出任务目录")
    return resolved


def extract_embedded(video, candidates, streams, output, attachments):
    if not candidates:
        return
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    if not attachments and any(row["path"].suffix == ".ass" for row in candidates):
        for item in streams:
            if item.get("codec_type") != "attachment":
                continue
            filename = Path(item.get("tags", {}).get("filename") or "").name
            if Path(filename).suffix.lower() not in (".ttf", ".otf", ".ttc", ".woff", ".woff2"):
                continue
            font = output / "fonts" / (str(item["index"]) + "-" + filename)
            font.parent.mkdir(exist_ok=True)
            command.extend(["-dump_attachment:" + str(item["index"]), str(font)])
            attachments.append((font, filename))
    command.extend(["-i", str(video)])
    for row in candidates:
        command.extend(["-map", "0:" + str(row["stream"]), "-c:s", "copy", str(row["path"])])
    run_subtitle_tool(command, 300)


def download_files(client, job, root, verify_sizes=False):
    entries = json.loads(client.qb_call("torrents/files?" + urlencode({"hash": job["hash"]})))
    files = []
    for entry in entries:
        if entry.get("progress", 0) < 1 or Path(entry["name"]).suffix.lower() not in VIDEO | SUBTITLES:
            continue
        file = checked_child(root, entry["name"])
        if verify_sizes and (not file.is_file() or file.stat().st_size != entry.get("size")):
            raise ValueError("已有下载的本地文件缺失或大小不一致，未提取")
        files.append(file)
    return files


def extract(client, job, rule, scratch, files=None):
    from subtitle_language import content_language, label_language

    if files is None:
        files = download_files(client, job, scratch)
    external = [{"path": path, "language": label_language(path.stem)} for path in files
                if path.suffix.lower() in SUBTITLES]
    preferred = rule["language"]
    chosen = [row for row in external if row["language"] == preferred]
    videos = [path for path in files if path.suffix.lower() in VIDEO]
    if len(videos) > 1 and len(chosen) != 1:
        raise ValueError("种子包含多个视频，无法安全确定字幕对应哪一集")
    output = scratch / "extracted"
    output.mkdir(exist_ok=True)
    attachments = []
    extracted = set()

    if not chosen:
        video = videos[0] if videos else None
        streams = probe(video) if video else []
        embedded = []
        for track in streams:
            codec = track.get("codec_name")
            if track.get("codec_type") != "subtitle" or codec not in CODECS:
                continue
            tags = {k.lower(): str(v) for k, v in track.get("tags", {}).items()}
            index = track["index"]
            embedded.append({"path": output / f"stream-{index}.{CODECS[codec]}",
                             "stream": index,
                             "language": label_language(tags.get("title", ""), tags.get("language", ""))})
        candidates = external + embedded
        if not candidates:
            raise ValueError("未找到可提取的字幕文件或轨道")
        chosen = [row for row in candidates if row["language"] == preferred]
        if not chosen:
            unknown = [row for row in candidates if row["language"] in ("zh", "und")]
            probe_tracks = [row for row in unknown if "stream" in row and row["path"].suffix != ".sup"]
            extract_embedded(video, probe_tracks, streams, output, attachments)
            extracted.update(row["stream"] for row in probe_tracks)
            for row in unknown:
                detected = content_language(row["path"])
                if detected:
                    row["language"] = detected
            chosen = [row for row in candidates if row["language"] == preferred]
            if not chosen:
                chosen = candidates
                logging.info("EP%s subtitle language uncertain; keeping all %d tracks",
                             job["episode"], len(chosen))
        extract_embedded(video, [row for row in chosen if "stream" in row and row["stream"] not in extracted],
                         streams, output, attachments)

    results = []
    for number, row in enumerate(chosen, 1):
        source = row["path"]
        track_suffix = f".track{number:02d}" if len(chosen) > 1 else ""
        target = output / f"track{track_suffix}{source.suffix.lower()}"
        shutil.copyfile(source, target)
        if target.stat().st_size == 0:
            raise ValueError("提取结果为空")
        if "stream" in row and target.suffix == ".ass" and attachments:
            try:
                from ass_fonts import prepare_ass
                prepare_ass(target, attachments)
            except (ImportError, OSError, ValueError, KeyError):
                logging.exception("ASS font preparation failed, keeping original track")
        results.append({"subtitle": str(target), "language": row["language"], "suffix": track_suffix})
    return results


def attach(client, subscription, job, rule, tracks):
    playlist = client.ani_post("playList", {"url": subscription["url"]})
    stamp = f"S{int(subscription['season']):02d}E{int(job['episode']):02d}"
    group = "[" + subscription["subgroup"] + "]"
    videos = [Path(row["filename"]) for row in playlist if row["episode"] == job["episode"]
              and stamp.casefold() in Path(row["filename"]).stem.casefold()
              and group.casefold() in Path(row["filename"]).stem.casefold()]
    if len(videos) != 1 or not videos[0].is_file():
        return None
    outputs = []
    pending = []
    for track in tracks:
        subtitle = Path(track["subtitle"])
        suffix = f".{track['language']}.{rule['version']}{track.get('suffix', '')}{subtitle.suffix}"
        destination = videos[0].with_suffix(suffix)
        contents = subtitle.read_bytes()
        if destination.exists():
            if destination.read_bytes() != contents:
                raise ValueError("同名字幕已经存在且内容不同，已保留原文件")
        else:
            pending.append((destination, contents))
        outputs.append(destination)
    for destination, contents in pending:
        temp = destination.with_name(destination.name + "." + secrets.token_hex(8) + ".tmp")
        try:
            temp.write_bytes(contents)
            # Windows rename fails if another process created the destination in the meantime.
            temp.rename(destination)
        finally:
            temp.unlink(missing_ok=True)
    return outputs


def torrent_file(url, expected):
    request = Request(url, headers={"User-Agent": "ANI-RSS Subtitle Sidecar"})
    data = fetch_bytes(urlopen, request, "种子源 " + (urlsplit(url).hostname or ""), 25, 8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024 or not data.startswith(b"d"):
        raise ValueError("返回内容不是支持的种子文件")

    def end_at(i):
        byte = data[i]
        if byte == ord("i"):
            return data.index(b"e", i) + 1
        if byte in (ord("l"), ord("d")):
            i += 1
            while data[i] != ord("e"):
                i = end_at(i)
            return i + 1
        colon = data.index(b":", i)
        return colon + 1 + int(data[i:colon])

    try:
        i = 1
        while data[i] != ord("e"):
            key_end = end_at(i)
            value_end = end_at(key_end)
            if data[i:key_end] == b"4:info":
                if hashlib.sha1(data[key_end:value_end]).hexdigest() == expected:
                    return data
                break
            i = value_end
    except (IndexError, RecursionError, ValueError):
        pass
    raise ValueError("种子哈希与 RSS 不一致")


def is_subtitle_download(info):
    return info.get("category") == CATEGORY or any(
        tag.strip().startswith("ani-sub-") for tag in info.get("tags", "").split(","))


def owned_download(info, job, scratch):
    tags = [tag.strip() for tag in info.get("tags", "").split(",")]
    if info.get("category") != CATEGORY or "ani-sub-" + job["id"] not in tags:
        raise ValueError("存在其他用途的同哈希任务，未接管")
    if Path(info["save_path"]).resolve() != scratch.resolve():
        raise ValueError("任务保存路径已变化，未操作下载文件")


def cleanup_download(client, job):
    if not job.get("cleanupPending"):
        return
    jid = job["id"]
    scratch = DATA / "downloads" / jid
    try:
        if not re.fullmatch(r"[a-f0-9]{24}", jid):
            raise ValueError("无效的字幕下载任务编号")
        videos = [checked_child(scratch, relative) for relative in job["cleanupFiles"]]
        if not videos or any(file.suffix.lower() not in VIDEO for file in videos):
            raise ValueError("临时视频清单无效")
        output = scratch / "extracted"
        tracks = job.get("tracks") or [{"subtitle": job.get("subtitle", "")}]
        for track in tracks:
            subtitle = checked_child(output, track["subtitle"])
            if not subtitle.is_file() or subtitle.stat().st_size == 0:
                raise ValueError("提取的字幕不存在，暂不删除临时视频")
        info = client.torrent(job["hash"])
        if info is not None:
            owned_download(info, job, scratch)
            client.qb_call("torrents/delete", {"hashes": job["hash"], "deleteFiles": "false"})
            if client.torrent(job["hash"]) is not None:
                raise RuntimeError("qBittorrent 任务仍存在，稍后重试")
        for file in videos:
            file.unlink(missing_ok=True)
        update("jobs", jid, {"cleanupPending": False, "cleanupError": ""})
        logging.info("Removed %s temporary video(s) for EP%s", len(videos), job["episode"])
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        if str(error) != job.get("cleanupError"):
            update("jobs", jid, {"cleanupError": str(error)})
            logging.warning("Temporary video cleanup %s: %s", jid, error)


def advance(client, subscription, rule, job):
    jid = job["id"]
    status = job["status"]
    if status in ("attached", "removed"):
        return
    if job["episode"] < rule["start"] or job["episode"] in (subscription.get("notDownload") or []):
        return
    if job.get("retryAt", 0) > time.time():
        return
    if status == "error":
        detail = job.get("detail", "")
        legacy_process_failure = detail.endswith(f"returned non-zero exit status {WINDOWS_PROCESS_INIT_FAILURE}.")
        if detail not in DOWNLOAD_LOOKUP_ERRORS and not legacy_process_failure:
            return
    scratch = DATA / "downloads" / jid
    if job.get("tracks"):
        tracks = job["tracks"]
    elif job.get("subtitle"):
        tracks = [{"subtitle": job["subtitle"], "language": rule["language"]}]
    else:
        info = client.torrent(job["hash"])
        if info is None and status == "error":
            return
        if info is None and status == "adding":
            if time.time() - job.get("submittedAt", 0) < ADD_CONFIRM_SECONDS:
                return
            if job.get("addUnconfirmed"):
                update("jobs", jid, {"status": "queued", "detail": "未查到下载任务，准备重试",
                                     "addUnconfirmed": False})
                return
            raise RuntimeError("qBittorrent 尚未返回对应哈希的任务")
        if info is None and status == "queued":
            scratch.mkdir(parents=True, exist_ok=True)
            categories = json.loads(client.qb_call("torrents/categories"))
            if CATEGORY not in categories:
                client.qb_call("torrents/createCategory", {"category": CATEGORY, "savePath": ""})
            fields = {"savepath": str(scratch), "autoTMM": "false",
                      "category": CATEGORY, "tags": "ani-sub-" + jid}
            magnet = urlsplit(job["url"]).scheme == "magnet"
            torrent_bytes = None if magnet else torrent_file(job["url"], job["hash"])
            if magnet:
                fields["urls"] = job["url"]
            update("jobs", jid, {"status": "adding", "submittedAt": time.time(),
                                 "retryAt": 0, "addUnconfirmed": False, "detail": "等待 qBittorrent 确认"})
            try:
                if magnet:
                    client.qb_call("torrents/add", fields)
                else:
                    client.qb_call("torrents/add", fields, torrent_bytes)
            except ServiceUnavailable:
                update("jobs", jid, {"addUnconfirmed": True})
                raise
            except OSError as error:
                logging.warning("qBittorrent add response for %s: %s; checking the hash", jid, error)
            return
        if info is None:
            raise RuntimeError("下载任务未出现，请检查 qBittorrent 后重试")
        owned = is_subtitle_download(info)
        if owned:
            try:
                owned_download(info, job, scratch)
            except ValueError:
                if status == "error":
                    return
                raise
        if info.get("progress", 0) < 1:
            if info.get("state") in ("error", "missingFiles"):
                raise RuntimeError("qBittorrent 报告下载失败")
            detail = "下载中" if owned else "等待已有下载完成"
            if info.get("state") == "stalledDL":
                detail = "等待下载连接"
            elif info.get("state") in ("pausedDL", "stoppedDL"):
                detail = "下载器已暂停"
            if status != "downloading" or job.get("detail") != detail:
                update("jobs", jid, {"status": "downloading", "detail": detail, "retryAt": 0, "retryCount": 0})
            return
        root = scratch if owned else Path(info["save_path"])
        if not root.is_absolute() or not root.is_dir():
            raise ValueError("已有下载的保存路径无法读取，未提取")
        files = download_files(client, job, root, verify_sizes=not owned)
        scratch.mkdir(parents=True, exist_ok=True)
        tracks = extract(client, job, rule, scratch, files)
        videos = [str(file.relative_to(scratch.resolve())) for file in files
                  if owned and file.suffix.lower() in VIDEO]
        job = update("jobs", jid, {"status": "waiting", "tracks": tracks, "detail": "等待主视频",
                                   "retryAt": 0, "retryCount": 0,
                                   "cleanupFiles": videos, "cleanupPending": bool(videos),
                                   "downloadOrigin": "sidecar" if owned else "existing"})
        logging.info("Extracted %d subtitle(s) for %s EP%s using %s download",
                     len(tracks), jid, job["episode"], job["downloadOrigin"])
        cleanup_download(client, job)
    outputs = attach(client, subscription, job, rule, tracks)
    if outputs is not None:
        update("jobs", jid, {"status": "attached", "output": str(outputs[0]), "retryAt": 0, "retryCount": 0,
                             "outputs": list(map(str, outputs)), "detail": f"已挂载 {len(outputs)} 条字幕"})
        logging.info("Attached EP%s %s", job["episode"], outputs)
    elif job.get("retryAt"):
        update("jobs", jid, {"status": "waiting", "retryAt": 0, "retryCount": 0, "detail": "等待主视频"})


def poll(fetch=True):
    if not POLL_LOCK.acquire(blocking=False):
        return
    try:
        client = Clients()
        with STORE_LOCK:
            doc = state()
        for job in doc["jobs"].values():
            cleanup_download(client, job)
        for key, rule in doc["rules"].items():
            if rule["status"] != "active":
                continue
            sub = find_subscription(client, rule["subscription"])
            if not sub or not sub.get("enable"):
                continue
            if any(s["url"] == rule["source"]["url"] for s in sub.get("standbyRssList") or []):
                update("rules", key, {"detail": "备用源仍由 ANI-RSS 下载，已暂停轮询"})
                continue
            jobs = {jid: j for jid, j in doc["jobs"].items() if j["rule"] == key}
            if fetch:
                try:
                    for item in client.candidates(sub, rule):
                        episode = item["episode"]
                        info_hash = str(item.get("infoHash") or "").lower()
                        if episode < rule["start"] or episode in (sub.get("notDownload") or []):
                            continue
                        if not float(episode).is_integer() or not re.fullmatch(r"[a-f0-9]{40}", info_hash):
                            continue
                        url = item.get("torrent") or ""
                        if urlsplit(url).scheme not in ("http", "https", "magnet"):
                            continue
                        jid = hashlib.sha256((key + info_hash).encode()).hexdigest()[:24]
                        if jid not in jobs:
                            jobs[jid] = update("jobs", jid, {"id": jid, "rule": key, "hash": info_hash,
                                        "episode": int(episode), "url": url, "status": "queued", "detail": "等待提交"})
                    update("rules", key, {"detail": "RSS 已检查"})
                except (OSError, RuntimeError, ValueError, KeyError) as err:
                    update("rules", key, {"detail": str(err)})
                    logging.warning("RSS %s: %s", key, err)
            for jid, job in jobs.items():
                try:
                    advance(client, sub, rule, job)
                except ServiceUnavailable as err:
                    # Re-read the persisted stage. Extraction may have finished before the
                    # playlist request failed, so the original download may already be gone.
                    saved = state()["jobs"][jid]
                    count = saved.get("retryCount", 0) + 1
                    delay = min(300, 15 * 2 ** min(count - 1, 5))
                    detail = f"{err}，{delay} 秒后重试"
                    update("jobs", jid, {"retryCount": count, "retryAt": time.time() + delay, "detail": detail})
                    logging.warning("Job %s EP%s: %s", jid, saved["episode"], detail)
                except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as err:
                    update("jobs", jid, {"status": "error", "previous": job["status"], "detail": str(err)})
                    logging.warning("Job %s: %s", jid, err)
    finally:
        POLL_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        # Legacy 0.2.1 clients need this one final hop to adopt GitHub's update URL.
        if self.path == "/health":
            self.reply(200, {"pid": os.getpid()})
            return
        if urlsplit(self.path).path != "/" + SCRIPT_NAME:
            self.send_error(404)
            return
        template = PUBLIC_SCRIPT.read_text(encoding="utf-8")
        if template.count(PAIRING_MARKER) != 1:
            self.send_error(503)
            return
        data = template.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def reply(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        token = (DATA / "token").read_text().strip()
        if not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
            self.reply(403, {"error": "未授权"})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16384:
                raise ValueError("请求长度无效")
            args = json.loads(self.rfile.read(size))
            sub = str(args.get("subscription", ""))
            if self.path == "/lookup":
                matches = [a for a in Clients.subscriptions() if a.get("url") == args["url"]
                           and a.get("title") == args["title"] and a.get("season") == args["season"]]
                if len(matches) != 1:
                    raise ValueError("请先保存订阅，再使用备用字幕")
                subscription = matches[0]
                self.reply(200, {"subscription": subscription["id"],
                    "sources": subscription.get("standbyRssList") or [],
                    "rules": public_rules(subscription["id"])})
                return
            if self.path == "/rules":
                result = public_rules(sub)
            elif self.path == "/convert":
                install_rule(sub, args["url"], args["start"], args["language"], version=args.get("version", ""))
                result = public_rules(sub)
            elif self.path == "/edit":
                edit_rule(sub, args)
                result = public_rules(sub)
            elif self.path == "/retry":
                with POLL_LOCK:
                    doc = state()
                    rule = doc["rules"].get(args["rule"])
                    if not rule or rule["subscription"] != sub:
                        raise ValueError("找不到字幕规则")
                    for jid, job in doc["jobs"].items():
                        if job["rule"] == rule["id"] and job["status"] == "error":
                            update("jobs", jid, {"status": "waiting" if job.get("tracks") or job.get("subtitle") else "queued",
                                                "retryAt": 0, "retryCount": 0, "detail": "等待重试"})
                result = public_rules(sub)
            elif self.path == "/toggle":
                with CONVERSION_LOCK:
                    rule = state()["rules"].get(args["rule"])
                    if not rule or rule["subscription"] != sub or rule["status"] == "converting":
                        raise ValueError("规则不可更新")
                    update("rules", rule["id"], {"status": "paused" if rule["status"] == "active" else "active"})
                result = public_rules(sub)
            else:
                self.reply(404, {"error": "接口不存在"})
                return
            self.reply(200, {"rules": result})
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as err:
            self.reply(400, {"error": str(err)})


def worker(stop):
    next_fetch = 0
    while not stop.is_set():
        fetch = time.monotonic() >= next_fetch
        if fetch:
            next_fetch = time.monotonic() + 300
        try:
            poll(fetch)
        except (OSError, RuntimeError, ValueError, KeyError):
            logging.exception("Background poll failed")
        stop.wait(12)


def prepare():
    DATA.mkdir(exist_ok=True)
    token = DATA / "token"
    if not token.exists():
        token.write_text(secrets.token_urlsafe(32))
    template = PUBLIC_SCRIPT.read_text(encoding="utf-8")
    if template.count(PAIRING_MARKER) != 1:
        raise ValueError("配对脚本模板有误")
    paired = "const initialPairing = " + json.dumps(token.read_text().strip()) + ";"
    installer = ROOT / SCRIPT_NAME
    pending = installer.with_suffix(".tmp")
    pending.write_text(template.replace(PAIRING_MARKER, paired), encoding="utf-8")
    pending.replace(installer)


def serve(managed):
    stop = threading.Event()
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        # Drain active requests and the current poll before allowing Git to update files.
        server.daemon_threads = False
        thread = threading.Thread(target=worker, args=(stop,))
        thread.start()
        if managed:
            def on_parent_exit():
                sys.stdin.buffer.read(1)
                stop.set()
                server.shutdown()
            threading.Thread(target=on_parent_exit, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stop.set()
            thread.join()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "serve", "poll", "status"))
    parser.add_argument("--managed-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(filename=DATA / "worker.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "prepare":
        prepare()
    elif args.command == "poll":
        poll()
    elif args.command == "status":
        for rule in state()["rules"].values():
            print(rule["source"]["label"], rule["language"], rule["status"], rule.get("detail", ""))
    elif not args.managed_worker and (DATA / "auto-update").is_file():
        from auto_update import supervise
        supervise()
    else:
        serve(args.managed_worker)


if __name__ == "__main__":
    main()
