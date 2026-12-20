"""UTF-8 SRT, WebVTT and SubViewer to numbered Markdown, SRT and a CSV index."""
import csv
import hashlib
import html
import io
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
STAMP = r"(?:\d+:)?\d\d:\d\d[.,]\d{1,3}"
TIMING = re.compile(rf"^({STAMP})\s*(?:-->|,)\s*({STAMP})(?:\s+.*)?$")
TAG = re.compile(r"</?(?:b|i|u|font|ruby|rt|lang|v|c)(?:\.[^ >]*)?(?:\s+[^>]*)?>|<"+STAMP+r">", re.I)
ESCAPE = re.compile(r"([\\*_~\[\]|\x60])")


def atomic(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with f:
            f.write(content.encode("utf-8") if isinstance(content, str) else content)
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def write_json(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def read_json(path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def watch(vid):
    return "https://www.youtube.com/watch?v=" + vid if vid and ID.fullmatch(vid) else ""


def video_id(link, name):
    link = link.strip()
    if link:
        if ID.fullmatch(link):
            return link
        p = urlparse(link if "://" in link else "https://" + link)
        parts = p.path.strip("/").split("/")
        v = ""
        if p.hostname == "youtu.be":
            v = parts[0]
        elif p.hostname in {"www.youtube.com", "youtube.com", "studio.youtube.com", "m.youtube.com"}:
            if parts[0] == "watch":
                v = parse_qs(p.query).get("v", [""])[0]
            elif parts[0] in {"shorts", "live", "embed", "video"} and len(parts) >= 2:
                v = parts[1]
        if not ID.fullmatch(v):
            raise ValueError("Enter a YouTube video URL or its 11-character ID.")
        return v
    match = re.search(r"\[([A-Za-z0-9_-]{11})\]", name)
    if match:
        return match[1]
    head = name.split(".")[0]
    return head if ID.fullmatch(head) else ""


def millis(stamp):
    h, m, s = (["0"] + stamp.replace(",", ".").split(":"))[-3:]
    whole, frac = s.split(".")
    if int(m) > 59 or int(whole) > 59:
        raise ValueError("Invalid minutes or seconds in a timestamp.")
    return (int(h) * 3600 + int(m) * 60 + int(whole)) * 1000 + int(frac.ljust(3, "0"))


def clock(value, sep="."):
    sec, ms = divmod(value, 1000)
    mins, sec = divmod(sec, 60)
    h, mins = divmod(mins, 60)
    return f"{h:02d}:{mins:02d}:{sec:02d}{sep}{ms:03d}"


def cues(raw):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig")
    raw = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    is_vtt = raw.startswith("WEBVTT")
    result = []
    # Preserve cue boundaries, even for overlapping or repeated speech.
    for block in re.split(r"\n[ \t]*\n+", raw):
        lines = block.strip().split("\n")
        if is_vtt and re.match(r"^(NOTE|STYLE|REGION)(\s|$)", lines[0]):
            continue
        marks = [(i, m) for i, line in enumerate(lines) if (m := TIMING.fullmatch(line.strip()))]
        if not marks:
            if is_vtt and lines[0].startswith("WEBVTT") and "-->" not in block:
                continue
            if block.strip():
                raise ValueError("Unrecognized cue. Use a timed UTF-8 SRT, VTT or SBV file.")
            continue
        for pos, (i, m) in enumerate(marks):
            a, b = map(millis, m.groups())
            if b < a:
                raise ValueError("A caption ends before it begins.")
            end = marks[pos + 1][0] if pos + 1 < len(marks) else len(lines)
            if end < len(lines) and end > i + 2 and lines[end-1].strip().isdigit() and "-->" in lines[end]:
                end -= 1
            text = "\n".join(lines[i+1:end]).strip()
            if re.search(r"(?m)^\s*\d[\d:., ]*-->", text):
                raise ValueError("Malformed caption timing.")
            text = html.unescape(TAG.sub("", text)).strip()
            if text:
                result.append((a, b, text))
    if not result:
        raise ValueError("No timed text found. Use a UTF-8 SRT, VTT or SBV file.")
    return result


def md(text):
    flat = " ".join(str(text).split())
    return ESCAPE.sub(r"\\\1", html.escape(flat, quote=False))


def render(items, title, vid="", label=""):
    url = watch(vid)
    lines = ["# " + md(title), ""]
    if url:
        lines.extend([f"[Watch on YouTube]({url})", ""])
    if label:
        lines.extend([md(label), ""])
    lines.extend([f"## Transcript ({len(items):,} cues)", ""])
    srt = []
    for n, (a, b, text) in enumerate(items, 1):
        stamp = clock(a)
        if url:
            stamp = f"[{stamp}]({url}&t={a//1000}s)"
        lines.extend([f"{n}. **{stamp} – {clock(b)}**  ", "   " + md(text), ""])
        srt.extend([str(n), f"{clock(a, ',')} --> {clock(b, ',')}", text, ""])
    return "\n".join(lines) + "\n", "\n".join(srt) + "\n"


def save_pair(folder, stem, items, title, vid, label):
    doc, srt = render(items, title, vid, label)
    atomic(folder / (stem + ".srt"), srt)
    atomic(folder / (stem + ".md"), doc)
    return len(items)


def safe_cell(v):
    value = str(v)
    if value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def indexes(folder, rows, title):
    buf = io.StringIO(newline="")
    out = csv.writer(buf)
    out.writerow(["Number", "Title", "YouTube URL", "Video ID", "Published", "Visibility",
                  "Status", "Saved tracks", "Cues", "Markdown files", "SRT files", "Details"])
    lines = ["# " + md(title), "", "Open a transcript or follow its video link.", ""]
    for n, row in enumerate(rows, 1):
        files = row["files"]
        link = watch(row["id"])
        out.writerow([safe_cell(v) for v in [n, row["title"], link, row["id"], row.get("date",""),
            row.get("privacy",""), row["status"], len(files), row["count"],
            " | ".join(x["stem"] + ".md" for x in files),
            " | ".join(x["stem"] + ".srt" for x in files), row.get("detail","")]])
        name = md(row["title"])
        heading = f"[{name}]({link})" if link else name
        lines.extend([f"## {n}. {heading}", "", md(row["status"]) + " · " + str(row["count"]) + " cues", ""])
        for f in files:
            stem = f["stem"]
            md_href = quote(stem + ".md", safe="/._-~")
            srt_href = quote(stem + ".srt", safe="/._-~")
            lines.append(f"- {md(f['label'])} · [Markdown]({md_href}) · [SRT]({srt_href})")
        if row.get("detail"):
            lines.extend(["", md(row["detail"])])
        lines.append("")
    atomic(folder / "links.csv", "\ufeff" + buf.getvalue())
    atomic(folder / "Index.md", "\n".join(lines))
