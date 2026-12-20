"""Cuebook runs on loopback only. Start with python3 cuebook.py."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from archive import Archive, Local
from youtube import Budget, OAuth, YouTube, ItemError, Quota, Stop

HERE = Path(__file__).resolve().parent
MAX_UPLOAD = 32 * 1024 * 1024


def open_folder(folder):
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(folder))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def readable(error):
    if isinstance(error, (Stop, ItemError)):
        return str(error)
    if isinstance(error, PermissionError):
        return "Close any open CSV files and check the folder's write permissions, then retry."
    if isinstance(error, OSError):
        return "Could not write or open a local file. Check free space and folder permissions."
    if isinstance(error, (KeyError, TypeError, json.JSONDecodeError)):
        return "Unexpected data from Google or the local cache. Check the account and scan again."
    if isinstance(error, ValueError):
        return str(error)[:300]
    return "Unable to complete the operation (" + type(error).__name__ + "). Progress is saved."


class App:
    def __init__(self, root=HERE):
        self.root = root
        self.key = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.pending = self.api = self.archive = self.playlist = None
        self.local = Local(root)
        self.status = {}
        self.reset()

    def reset(self):
        self.pending = self.api = self.archive = self.playlist = None
        self.status = dict(connected=False, busy=False, phase="idle", channel="", cid="", message="",
            rows=[], used=0, limit=10000, reset=0, current="", folder=str(self.root / "Exports"),
            mode="all", language="", skip_private=False, localFolder=str(self.local.path))

    def report(self, **changes):
        with self.lock:
            self.status.update(changes)

    def snapshot(self):
        with self.lock:
            if self.api and not self.status["busy"]:
                self.api.budget.check()
                self.report(used=self.api.budget.used, reset=self.api.budget.reset)
            return dict(self.status)

    def check(self):
        if self.cancel.is_set():
            raise Stop("Paused. Your progress is saved. Select Resume export to continue.")

    def launch(self, job, *args):
        self.cancel.clear()
        self.report(busy=True, phase="running", message="Starting…", current="")
        threading.Thread(target=self.worker, args=(job, args), daemon=True).start()

    def worker(self, job, args):
        try:
            job(*args)
        except Exception as e:
            self.report(phase="paused" if self.cancel.is_set() else "error",
                        message=readable(e), current="")
        finally:
            self.report(busy=False, current="")

    def waiting(self, job):
        while True:
            self.check()
            try:
                return job()
            except Quota as e:
                self.api.budget.check()
                reset = self.api.budget.reset
                self.report(phase="waiting", reset=reset, message=str(e) + " Auto-resume is on.")
                while time.time() < reset + 10:
                    if self.cancel.wait(min(30, max(0, reset + 10 - time.time()))):
                        self.check()
                self.report(phase="running", message="Resuming after the daily reset…")

    def login(self, auth, code, limit, skip_private=False):
        self.report(message="Connecting to Google…")
        auth.authorize(code)
        budget = Budget(self.root / ".cuebook", auth.project, limit)
        self.api = YouTube(auth, budget, self.check, self.report)
        self.report(connected=True, used=budget.used, limit=limit, reset=budget.reset, skip_private=bool(skip_private))
        self.scan()

    def scan(self):
        self.report(message="Reading your uploads playlist…")
        if self.archive is None:
            cid, name, self.playlist = self.waiting(self.api.channel)
            self.archive = Archive(self.root, cid, name, skip_private=self.status.get("skip_private", False))
            self.report(channel=name, cid=cid, folder=str(self.archive.path), rows=self.archive.rows())
        self.waiting(lambda: self.archive.scan(self.api, self.playlist))
        rows = self.archive.rows()
        self.report(rows=rows, phase="ready", message=(
            "Links saved. Choose which caption tracks to export." if rows else
            "This channel returned no uploads. Check which channel you selected."))

    def export(self, mode, language, retry, skip_private=None):
        if skip_private is not None:
            self.archive.skip_private = bool(skip_private)
        self.archive.mode, self.archive.language = mode, language
        self.report(mode=mode, language=language, skip_private=self.archive.skip_private)
        # Mark retries once. A daily quota reset must not invalidate completed work.
        if retry != "none":
            self.archive.recheck(retry)
        self.waiting(lambda: self.archive.export(self.api, self.report, self.check))
        rows = self.archive.rows()
        review = sum(r["status"] == "Needs review" for r in rows)
        missing = sum(r["status"] == "No captions" for r in rows)
        skipped = sum(r["status"] == "Skipped (private)" for r in rows)
        result = "Export finished. " + str(sum(len(r["files"]) for r in rows)) + " tracks saved."
        details = []
        if missing:
            details.append(f"{missing} videos without published captions")
        if review:
            details.append(f"{review} needing review")
        if skipped:
            details.append(f"{skipped} private skipped")
        if details:
            result += " " + ", ".join(details) + "."
        self.report(phase="done", message=result)

    def callback(self, params):
        with self.lock:
            if not self.pending:
                return False
            auth, limit, skip_private = self.pending
            state = params.get("state", [""])[0]
            if not secrets.compare_digest(state.encode(), auth.state.encode()):
                return False
            self.pending = None
            if time.monotonic() - auth.created > 900 or not params.get("code"):
                self.report(phase="error", message="Sign-in expired or was cancelled. Connect again to continue.")
            else:
                self.launch(self.login, auth, params["code"][0], limit, skip_private)
            return True

    def command(self, body):
        with self.lock:
            action = body.get("action")
            if action == "state":
                return self.snapshot()
            if action == "open":
                folder = self.local.path if body.get("local") else (self.archive.path if self.archive else self.root / "Exports")
                open_folder(folder)
                return {}
            if action == "pause":
                self.cancel.set()
                return {}
            if action == "local":
                return self.local.add(body["name"], body.get("url", ""), body["text"])
            if self.status["busy"]:
                raise ValueError("Pause the current task first.")
            if action == "disconnect":
                self.reset()
            elif action == "connect":
                if self.api:
                    raise ValueError("Disconnect before connecting another account.")
                limit = int(body.get("limit", 10000))
                if not 250 <= limit <= 100000000:
                    raise ValueError("Set a daily budget of at least 250 units.")
                skip_private = bool(body.get("skip_private", False))
                auth = OAuth(body["config"], self.origin + "/oauth")
                self.pending = auth, limit, skip_private
                self.report(skip_private=skip_private)
                return {"url": auth.url()}
            elif action == "scan" and self.api:
                if self.archive and "skip_private" in body:
                    self.archive.skip_private = bool(body["skip_private"])
                    self.report(skip_private=self.archive.skip_private)
                self.launch(self.scan)
            elif action == "options" and self.api and self.archive:
                if "skip_private" in body:
                    self.archive.skip_private = bool(body["skip_private"])
                    self.report(skip_private=self.archive.skip_private, rows=self.archive.index())
            elif action == "export" and self.api and self.archive:
                mode = body.get("mode", "all")
                lang = body.get("language", "").strip().lower()
                retry = body.get("retry", "none")
                skip_private = bool(body["skip_private"]) if "skip_private" in body else None
                if mode not in ("all", "one") or retry not in ("none", "missing", "all"):
                    raise ValueError("Unknown export option.")
                if lang and not re.fullmatch(r"[a-z]{2,8}(-[a-z0-9]{1,8})*", lang):
                    raise ValueError("Use a language code such as en, es or en-US.")
                self.launch(self.export, mode, lang, retry, skip_private)
            else:
                raise ValueError("Connect and scan your channel first.")
            return self.snapshot()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log authorization parameters.

    def reply(self, data, code=200, mime="application/json", headers=None):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; img-src data:")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def valid_host(self):
        return "http://" + self.headers.get("Host", "") == self.server.app.origin

    def do_GET(self):
        if not self.valid_host():
            return self.reply({}, 403)
        u = urlsplit(self.path)
        app = self.server.app
        if u.path == "/":
            return self.reply((HERE / "dashboard.html").read_bytes(), mime="text/html; charset=utf-8")
        if u.path == "/oauth":
            if app.callback(parse_qs(u.query)):
                return self.reply({}, 303, headers={"Location": app.origin + "/#" + app.key})
            return self.reply(b"Sign-in could not be verified. Return to Cuebook and connect again.", 400, "text/plain")
        self.reply({}, 404)

    def do_POST(self):
        app = self.server.app
        if (not self.valid_host() or self.path != "/api" or self.headers.get("Origin") != app.origin
                or self.headers.get_content_type() != "application/json"
                or not secrets.compare_digest(self.headers.get("X-Cuebook", "").encode(), app.key.encode())):
            return self.reply({"error": "Reopen the address printed in the Cuebook window."}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_UPLOAD:
                raise ValueError("The input must fit within 32 MB per request.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Invalid request.")
            if body.get("action") == "quit":
                if app.status["busy"]:
                    raise ValueError("Pause the current task first.")
                self.reply({})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            result = app.command(body)
        except Exception as e:
            return self.reply({"error": readable(e)}, 400)
        self.reply(result)


def server(root=HERE):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.app = App(root)
    httpd.app.origin = f"http://127.0.0.1:{httpd.server_port}"
    return httpd


def main():
    if sys.version_info < (3, 10):
        sys.exit("Please install Python 3.10 or newer.")
    parser = argparse.ArgumentParser(description="Launch the local Cuebook dashboard.")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with server() as httpd:
        url = httpd.app.origin + "/#" + httpd.app.key
        print("\nCuebook is running. Open this private address on this computer:\n\n" +
              url + "\n\nKeep this window open. Use Quit in the app or press Ctrl+C to exit.\n", flush=True)
        if not args.no_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            httpd.app.cancel.set()


if __name__ == "__main__":
    main()
