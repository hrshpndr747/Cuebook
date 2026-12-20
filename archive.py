"""A checkpoint per successful request. No account tokens or client details on disk."""
import re
from pathlib import Path
from subtitles import (cues, digest, indexes, read_json, save_pair, video_id, write_json)
from youtube import ItemError, Stop


def choose(tracks, mode, language):
    if mode == "all" or not tracks:
        return tracks
    def rank(t):
        lang = t["lang"].lower()
        preferred = 0 if not language or lang == language else (1 if lang.split("-")[0] == language.split("-")[0] else 2)
        return (t["kind"].lower() == "forced", preferred, t["kind"].lower() == "asr")
    return [min(tracks, key=rank)]


def safe_title(title):
    """Sanitize a video title into a cross-platform filename prefix."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', " - ", str(title))
    cleaned = re.sub(r"(?:\s*-\s*){2,}", " - ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-")
    if len(cleaned) > 95:
        cleaned = cleaned[:95].rstrip(" .-")
    return cleaned


def track_stem(v, t):
    lang = re.sub(r"[^A-Za-z0-9_-]", "", t["lang"])[:25] or "und"
    title = safe_title(v.get("title", ""))
    prefix = f"{title} [{v['id']}]" if title else v["id"]
    return f"{prefix}.{lang}.{digest(t['id'])}"


def label(t):
    kind = {"asr": "Automatic", "standard": "Standard", "forced": "Forced"}.get(t["kind"].lower(), t["kind"])
    return " · ".join(part for part in (t["lang"], kind, t["name"]) if part)


class Archive:
    def __init__(self, root, cid, name, mode="all", language="", skip_private=False):
        self.root = root
        self.cid = cid
        self.name = name
        self.mode = mode
        self.language = language
        self.skip_private = bool(skip_private)
        self.path = root / "Exports" / ("Channel-" + cid)
        self.state = root / ".cuebook" / ("channel-" + cid + ".json")
        self.videos = read_json(self.state, {})
        for v in self.videos.values():
            for t in v.get("tracks") or []:
                if t.get("count"):
                    base = t.get("stem") or track_stem(v, t)
                    if not all((self.path / (base + ext)).is_file() for ext in (".md", ".srt")):
                        t.pop("count", None)
                        t.pop("stem", None)

    def scan(self, api, playlist):
        fresh = api.uploads(playlist)
        for vid, v in fresh.items():
            prev = self.videos.get(vid, {})
            v["tracks"] = prev.get("tracks")
            v["error"] = prev.get("error", "")
            if prev.get("refresh"):
                v["refresh"] = True
        self.videos = fresh
        self.save()
        self.index()

    def save(self):
        write_json(self.state, self.videos)

    def targets(self, v):
        return choose(v.get("tracks") or [], self.mode, self.language)

    def row(self, v):
        tracks = v.get("tracks")
        targets = self.targets(v)
        files = [{"stem": t.get("stem") or track_stem(v, t), "label": label(t), "count": t["count"]}
                 for t in (tracks or []) if t.get("count")]
        if self.skip_private and v.get("privacy") == "private":
            return {**{k: v[k] for k in ("id","title","date","privacy")}, "status": "Skipped (private)",
                    "files": files, "count": sum(f["count"] for f in files), "detail": ""}
        errors = [e for e in [v.get("error")] + [t.get("error") for t in targets] if e]
        if v.get("refresh"):
            status = "Queued"
        elif errors:
            status = "Needs review"
        elif tracks is None:
            status = "Queued"
        elif not tracks:
            status = "No captions"
        elif all(t.get("count") for t in targets):
            status = "Saved"
        elif files:
            status = "Partial"
        else:
            status = "Queued"
        return {**{k: v[k] for k in ("id","title","date","privacy")}, "status": status,
                "files": files, "count": sum(f["count"] for f in files),
                "detail": " ".join(dict.fromkeys(errors))}

    def rows(self):
        return [self.row(v) for v in self.videos.values()]

    def index(self):
        rows = self.rows()
        indexes(self.path, rows, self.name)
        return rows

    def recheck(self, kind):
        # Retain the last good file list even if a refresh is interrupted.
        for v in self.videos.values():
            if self.skip_private and v.get("privacy") == "private":
                continue
            if kind == "all" or self.row(v)["status"] in ("Needs review", "No captions"):
                v["refresh"] = True
        self.save()

    def fetch(self, api, v):
        if self.skip_private and v.get("privacy") == "private":
            return
        if v.get("tracks") is None or v.get("refresh"):
            tracks = api.tracks(v["id"])
            v.pop("refresh", None)
            old = {(t["id"], t["updated"]): t for t in (v.get("tracks") or []) if t.get("count")}
            for t in tracks:
                prev = old.get((t["id"], t["updated"]))
                if prev:
                    t["count"] = prev["count"]
                    if prev.get("stem"):
                        t["stem"] = prev["stem"]
            v["tracks"] = tracks
            v["error"] = ""
            self.save()
        for t in self.targets(v):
            if t.get("count") or t.get("error"):
                continue
            try:
                raw = api.download(t)
                items = cues(raw)
                stem = track_stem(v, t)
                t["count"] = save_pair(self.path, stem, items, v["title"], v["id"], label(t))
                t["stem"] = stem
            except (ValueError, ItemError) as err:
                t["error"] = str(err)
            self.save()

    def export(self, api, report, check, retry="none"):
        if retry != "none":
            self.recheck(retry)
        failures = 0
        rows = self.rows()
        report(rows=rows, folder=str(self.path))
        try:
            for i, v in enumerate(self.videos.values()):
                if rows[i]["status"] not in ("Queued", "Partial"):
                    continue
                check()
                report(message=f"Video {i+1} of {len(rows)} · {v['title']}", current=v["id"])
                try:
                    self.fetch(api, v)
                except ItemError as e:
                    v.pop("refresh", None)
                    v["error"] = str(e)
                    self.save()
                rows[i] = self.row(v)
                report(rows=list(rows))
                failures = failures + 1 if rows[i]["status"] == "Needs review" else 0
                if failures >= 3:
                    raise Stop("Three videos in a row failed. Check access and use Retry missing to try them again.")
                if (i + 1) % 20 == 0:
                    self.index()
        finally:
            report(rows=self.index(), current="")


class Local:
    def __init__(self, root):
        self.path = root / "Exports" / "Local"
        self.state = root / ".cuebook" / "local.json"
        self.data = read_json(self.state, {})

    def add(self, filename, link, raw):
        if Path(filename).suffix.lower() not in (".srt", ".vtt", ".sbv"):
            raise ValueError("Select SRT, VTT or SBV subtitle files.")
        title = Path(filename.replace("\\", "/")).stem[:200]
        vid = video_id(link, title)
        items = cues(raw)
        tag = digest(title + "\0" + vid + "\0" + digest(raw))
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", title).strip("-")[:45]
        stem = "local-" + (slug or vid or "subtitle") + "-" + tag
        count = save_pair(self.path, stem, items, title, vid, "Imported subtitles")
        self.data[tag] = {"id": vid, "title": title, "status": "Saved", "count": count,
            "files": [{"stem": stem, "label": "Local", "count": count}], "detail": ""}
        write_json(self.state, self.data)
        indexes(self.path, list(self.data.values()), "Local subtitles")
        return self.data[tag]
