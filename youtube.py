"""Owner-authorized YouTube Data API access. No upload, edit or delete requests."""
import base64
import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from subtitles import read_json, write_json, digest, ID

API = "https://youtube.googleapis.com/youtube/v3/"
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
COSTS = {"channels": 1, "playlistItems": 1, "captions": 50, "download": 200}
UTC = timezone.utc


class Stop(Exception):
    """Stop the current batch with a message, preserving the queue."""


class Quota(Stop):
    pass


class ItemError(Exception):
    """An error specific to one video or track."""


def pacific_day(when=None, fallback=False):
    """Return quota date and next midnight as a UTC epoch, including US DST."""
    now = (when or datetime.now(UTC)).astimezone(UTC)
    if not fallback:
        try:
            local = now.astimezone(ZoneInfo("America/Los_Angeles"))
            reset = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            return local.date().isoformat(), int(reset.timestamp())
        except ZoneInfoNotFoundError:
            pass
    # Windows often has no IANA time zone database. US rules since 2007.
    def first_sunday(month, hour):
        d = datetime(now.year, month, 1, hour, tzinfo=UTC)
        return d + timedelta(days=(6 - d.weekday()) % 7)
    begin = first_sunday(3, 10) + timedelta(days=7)
    end = first_sunday(11, 9)
    day = (now - timedelta(hours=7 if begin <= now < end else 8)).date()
    tomorrow = day + timedelta(days=1)
    reset_h = 7 if begin.date() < tomorrow <= end.date() else 8
    return day.isoformat(), int(datetime(tomorrow.year, tomorrow.month, tomorrow.day, reset_h, tzinfo=UTC).timestamp())


class Budget:
    def __init__(self, root, project, limit=10000):
        self.file = root / ("usage-" + digest(project) + ".json")
        self.limit = limit
        self.used = 0
        self.day = ""
        self.check()

    def check(self):
        day, self.reset = pacific_day()
        if self.day != day:
            data = read_json(self.file, {})
            self.used = data.get("used", 0) if data.get("day") == day else 0
            self.day = day

    def spend(self, cost):
        self.check()
        if self.used + cost > self.limit:
            raise Quota("The next request would exceed your daily budget.")
        self.used += cost
        write_json(self.file, {"day": self.day, "used": self.used})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def exchange(req, maximum=32*1024*1024):
    try:
        with build_opener(NoRedirect()).open(req, timeout=45) as response:
            data = response.read(maximum + 1)
            if len(data) > maximum:
                raise ItemError("Response exceeded the local size limit.")
            return data
    except HTTPError as e:
        with e:
            try:
                info = json.loads(e.read(50000)).get("error", {})
                reason = info if isinstance(info, str) else info["errors"][0]["reason"]
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", reason):
                    reason = "API error"
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                reason = "API error"
        if reason in ("quotaExceeded", "dailyLimitExceeded", "dailyLimitExceededUnreg"):
            raise Quota("YouTube reported that the project quota is exhausted.") from None
        if e.code == 429 or reason in ("rateLimitExceeded", "userRateLimitExceeded"):
            raise Stop("Google asked the app to slow down. Wait a few minutes, then resume.") from None
        if e.code == 401 or reason in ("invalid_grant", "invalid_client", "unauthorized_client"):
            raise Stop("Authorization expired or was rejected. Disconnect and sign in again with your Desktop client.") from None
        if reason in ("accessNotConfigured", "serviceDisabled"):
            raise Stop("Enable YouTube Data API v3 in this Google Cloud project, then retry.") from None
        if e.code >= 500:
            raise Stop("Google's service is unavailable. Try resuming later.") from None
        if e.code == 403 and reason in ("forbidden", "insufficientPermissions"):
            raise ItemError("Permission denied. Check channel ownership and caption access.") from None
        raise ItemError(f"Google returned HTTP {e.code} ({reason}).") from None
    except (OSError, URLError, HTTPException):
        raise Stop("Could not reach Google. Check your network and resume.") from None


class OAuth:
    def __init__(self, config, callback):
        app = config.get("installed", {}) if isinstance(config, dict) else {}
        if not isinstance(app, dict) or not str(app.get("client_id", "")).endswith(".apps.googleusercontent.com"):
            raise ValueError("Choose the JSON for a Google OAuth Desktop app client.")
        self.client = app["client_id"]
        self.secret = app.get("client_secret", "")
        self.project = app.get("project_id") or self.client.split("-")[0]
        self.callback = callback
        self.state = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(56)
        self.created = time.monotonic()
        self.token = self.refresh = ""
        self.expires = 0

    def url(self):
        hash_bytes = hashlib.sha256(self.verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(hash_bytes).decode().rstrip("=")
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": self.client, "redirect_uri": self.callback, "scope": SCOPE,
            "response_type": "code", "access_type": "offline", "state": self.state,
            "code_challenge_method": "S256", "code_challenge": challenge,
            "prompt": "select_account consent"})

    def authorize(self, code=None):
        if code:
            form = {"code": code, "code_verifier": self.verifier, "redirect_uri": self.callback,
                    "grant_type": "authorization_code"}
        elif self.refresh:
            form = {"refresh_token": self.refresh, "grant_type": "refresh_token"}
        else:
            raise Stop("Sign in again to refresh your Google authorization.")
        form["client_id"] = self.client
        if self.secret:
            form["client_secret"] = self.secret
        req = Request("https://oauth2.googleapis.com/token", data=urlencode(form).encode())
        info = json.loads(exchange(req, 1024*1024))
        if "scope" in info and SCOPE not in info["scope"].split():
            raise Stop("Google did not grant the permission required for caption downloads.")
        self.token = info["access_token"]
        self.refresh = info.get("refresh_token", self.refresh)
        self.expires = time.monotonic() + int(info.get("expires_in", 3600)) - 75
        self.verifier = self.state = ""

    def bearer(self):
        if time.monotonic() >= self.expires:
            self.authorize()
        return self.token


class YouTube:
    def __init__(self, auth, budget, before, report):
        self.auth, self.budget = auth, budget
        self.before, self.report = before, report

    def get(self, method, **params):
        path = method
        if method == "download":
            path = "captions/" + quote(params.pop("track"), safe="")
        self.before()
        token = self.auth.bearer()
        req = Request(API + path + "?" + urlencode(params), headers={"Authorization": "Bearer " + token})
        self.budget.spend(COSTS[method])
        self.report(used=self.budget.used, reset=self.budget.reset)
        data = exchange(req)
        return data if method == "download" else json.loads(data)

    def channel(self):
        resp = self.get("channels", mine="true", part="id,snippet,contentDetails", maxResults=50,
                        fields="items(id,snippet/title,contentDetails/relatedPlaylists/uploads)")
        items = resp.get("items", [])
        if len(items) != 1:
            raise Stop("Select a single YouTube channel when signing in with Google.")
        c = items[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", c["id"]):
            raise Stop("Invalid channel ID returned by YouTube.")
        return c["id"], c["snippet"]["title"], c["contentDetails"]["relatedPlaylists"]["uploads"]

    def uploads(self, playlist):
        token = ""
        seen_pages = set()
        videos = {}
        while token not in seen_pages:
            seen_pages.add(token)
            args = {"pageToken": token} if token else {}
            page = self.get("playlistItems", playlistId=playlist, maxResults=50,
                            part="snippet,contentDetails,status",
                            fields="nextPageToken,items(snippet(title,publishedAt),contentDetails(videoId,videoPublishedAt),status/privacyStatus)",
                            **args)
            for item in page.get("items", []):
                content = item.get("contentDetails", {})
                vid = content.get("videoId", "")
                if not ID.fullmatch(vid):
                    raise Stop("An upload had no usable video ID. Scan again to refresh the list.")
                s = item.get("snippet", {})
                videos[vid] = {"id": vid, "title": s.get("title") or vid,
                    "date": (content.get("videoPublishedAt") or s.get("publishedAt") or "")[:10],
                    "privacy": item.get("status", {}).get("privacyStatus", "unknown")}
            self.report(message=f"Found {len(videos):,} uploads. Reading the channel…")
            token = page.get("nextPageToken")
            if not token:
                return videos
        raise Stop("YouTube repeated a page. Rescan to retrieve a complete list.")

    def tracks(self, vid):
        data = self.get("captions", part="id,snippet", videoId=vid,
                        fields="items(id,snippet(language,name,trackKind,status,isDraft,lastUpdated))")
        tracks = []
        for item in data.get("items", []):
            s = item["snippet"]
            if s.get("isDraft") or s.get("status", "serving") != "serving":
                continue
            tracks.append({"id": item["id"], "lang": s.get("language") or "und",
                "name": s.get("name",""), "kind": s.get("trackKind","standard"),
                "updated": s.get("lastUpdated","")})
        return tracks

    def download(self, track):
        # Google serves its automatic (ASR) captions natively as SBV.
        fmt = "sbv" if track["kind"].upper() == "ASR" else "srt"
        return self.get("download", track=track["id"], tfmt=fmt, alt="media")
