"""Offline tests, using small synthetic YouTube responses. No credentials needed."""
import csv
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request, urlopen

import archive
import cuebook
import subtitles as sub
import youtube as yt

VID = "AB_cD-12345"
SRT = "\ufeff1\r\n00:00:01,250 --> 00:00:04,100\r\nFirst line\r\nnext line.\r\n\r\n2\r\n01:01:01,008 --> 01:01:12,031\r\nCafé &amp; piñata.\r\n"
SBV = "0:00:00.067,0:00:01.700\nA new day.\n\n0:00:02.000,0:00:06.050\nGreen water."
VTT = "WEBVTT\nKind: captions\nLanguage: en\n\nNOTE test\nignored\n\ncue-1\n00:02.800 --> 00:03.980 align:start position:0%\n<v Alex><c.green>Hi</c> <00:03.500>again &amp; again.</v>"
CLIENT = {"installed":{"client_id":"demo.apps.googleusercontent.com","client_secret":"fake-secret","project_id":"unit-test"}}


class TextTests(unittest.TestCase):
    def test_millis_markdown_srt(self):
        cues = sub.cues(SRT.encode())
        self.assertEqual(cues, [(1250,4100,"First line\nnext line."),(3661008,3672031,"Café & piñata.")])
        md, srt = sub.render(cues, "Test #1", VID)
        self.assertIn("2. **[01:01:01.008]", md)
        self.assertIn(VID + "&t=3661s) – 01:01:12.031", md)
        self.assertEqual(sub.cues(srt), cues)

    def test_sbv_vtt(self):
        self.assertEqual(sub.cues(SBV)[1], (2000,6050,"Green water."))
        self.assertEqual(sub.cues(VTT), [(2800,3980,"Hi again & again.")])

    def test_no_unsafe_link(self):
        self.assertEqual(sub.video_id("https://youtu.be/"+VID+"?t=5", ""), VID)
        self.assertEqual(sub.video_id("https://studio.youtube.com/video/"+VID+"/edit",""), VID)
        self.assertEqual(sub.video_id("",f"walk [{VID}].en"), VID)
        self.assertRaises(ValueError,sub.video_id,"https://example.com/watch?v="+VID,"")
        md,_ = sub.render([(1,2,"[x](file:test) <img>")], "Title", "")
        self.assertIn(r"\[x\]", md)
        self.assertNotIn("<img>", md)
        self.assertNotIn("youtube.com", md)

    def test_invalid(self):
        for bad in ("no timing","00:00:03,000 --> 00:00:01,000\nBad", "00:61:01.000 --> 01:12:12.234\nBad", "WEBVTT\n\n"):
            with self.assertRaises(ValueError):
                sub.cues(bad)

    def test_dst(self):
        for ds in ["2026-03-08T08:00","2026-03-08T11:26","2026-11-01T07:01",
                   "2026-11-01T09:10","2026-12-31T23:00","2026-07-04T19:00"]:
            d=datetime.fromisoformat(ds).replace(tzinfo=timezone.utc)
            self.assertEqual(yt.pacific_day(d,True),yt.pacific_day(d))
        d=datetime(2026,11,1,7,tzinfo=timezone.utc)
        self.assertEqual(yt.pacific_day(d,True)[1]-d.timestamp(),25*3600)

    def test_scope_and_errors(self):
        auth=yt.OAuth(CLIENT,"http://127.0.0.1:8088/oauth")
        params=parse_qs(urlsplit(auth.url()).query)
        self.assertEqual(params["scope"],[yt.SCOPE])
        self.assertNotIn("fake-secret",auth.url())
        self.assertEqual(params["code_challenge_method"],["S256"])
        self.assertRaises(ValueError,yt.OAuth,{"web":CLIENT["installed"]},"")
        for status, reason, expect in [(403,"quotaExceeded",yt.Quota),(429,"userRateLimitExceeded",yt.Stop),(403,"forbidden",yt.ItemError),(401,"authError",yt.Stop)]:
            body=json.dumps({"error":{"errors":[{"reason":reason}]}}).encode()
            err=HTTPError("https://example.com/",status,"",{},BytesIO(body))
            with patch("youtube.build_opener") as opener:
                opener.return_value.open.side_effect=err
                self.assertRaises(expect,yt.exchange,Request("https://example.com/"))


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_csv_safety_and_duplicates(self):
        local=archive.Local(self.root)
        f=local.add("=bad ["+VID+"].srt","",SRT)
        self.assertEqual(f["count"],2)
        local.add("=bad ["+VID+"].srt","",SRT)
        local.add("=bad ["+VID+"].srt","",VTT)
        self.assertEqual(len(local.data),2)
        self.assertEqual(len(list(local.path.glob("local-*.md"))),2)
        with (local.path/"links.csv").open(encoding="utf-8-sig") as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(rows[0]["YouTube URL"],sub.watch(VID))
        self.assertTrue(rows[0]["Title"].startswith("'="))

    def test_budget(self):
        b=yt.Budget(self.root,"demo",250)
        b.spend(50)
        b=yt.Budget(self.root,"demo",250)
        self.assertEqual(b.used,50)
        b.spend(200)
        self.assertRaises(yt.Quota,b.spend,1)
        with patch("youtube.pacific_day",return_value=("next-day",123)):
            b.spend(1)
            self.assertEqual(b.used,1)

    def test_local_server(self):
        with cuebook.server(self.root) as httpd:
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            try:
                app=httpd.app
                origin=app.origin
                def post(payload,key=app.key,site=origin):
                    req=Request(origin+"/api",data=json.dumps(payload).encode(),headers={
                        "Origin":site,"X-Cuebook":key,"Content-Type":"application/json"})
                    with urlopen(req,timeout=4) as resp:
                        return json.load(resp)
                with urlopen(origin,timeout=4) as resp:
                    page=resp.read()
                    self.assertIn(b"Export your captions",page)
                    self.assertNotIn(app.key.encode(),page)
                for params in [{"key":"wrong"},{"site":"https://example.com"}]:
                    with self.assertRaises(HTTPError) as cm:
                        post({"action":"state"},**params)
                    self.assertEqual(cm.exception.code,403)
                self.assertFalse(post({"action":"state"})["connected"])
                output=post({"action":"local","name":"demo.srt","text":SRT,"url":sub.watch(VID)})
                doc=app.local.path/(output["files"][0]["stem"]+".md")
                self.assertIn("&t=3661s",doc.read_text(encoding="utf-8"))
                sign=post({"action":"connect","config":CLIENT})
                self.assertTrue(sign["url"].startswith("https://accounts.google.com/"))
                self.assertFalse(app.callback({"state":["invalid"],"code":["bad"]}))
                self.assertTrue(app.callback({"state":[app.pending[0].state],"error":["denied"]}))
                self.assertFalse(app.callback({}))
            finally:
                httpd.shutdown()

    def test_resume_after_quota_mid_video(self):
        api=Mock()
        api.uploads.return_value={VID:dict(id=VID,title="Walk",privacy="private",date="2025-10-15")}
        api.tracks.return_value=[dict(id=i,name="",lang="en",kind=k,updated="2025") for i,k in
                                 [("tr1","ASR"),("tr2","standard")]]
        api.download.side_effect=[SBV,yt.Quota("Budget"),SRT]
        a=archive.Archive(self.root,"ch","Walks")
        a.scan(api,"playlist")
        self.assertTrue((a.path/"links.csv").is_file())
        self.assertRaises(yt.Quota,a.export,api,Mock(),Mock())
        self.assertEqual(a.rows()[0]["status"],"Partial")
        a=archive.Archive(self.root,"ch","Walks")
        a.scan(api,"playlist")
        a.export(api,Mock(),Mock())
        a.export(api,Mock(),Mock())
        self.assertEqual(api.tracks.call_count,1)
        self.assertEqual(api.download.call_count,3)
        self.assertEqual(a.rows()[0]["count"],4)
        self.assertEqual(a.rows()[0]["status"],"Saved")
        a.export(api,Mock(),Mock(),retry="all")
        self.assertEqual(api.download.call_count,3)

    def test_automatic_resume(self):
        app=cuebook.App(self.root)
        app.api=Mock()
        app.api.budget.reset=9990
        job=Mock(side_effect=[yt.Quota("spent"),"success"])
        with patch("cuebook.time.time",side_effect=[9999,9999,10002]),patch.object(app.cancel,"wait",return_value=False) as wait:
            self.assertEqual(app.waiting(job),"success")
            wait.assert_called_once_with(1)
        app.cancel.set()
        self.assertRaises(yt.Stop,app.waiting,job)

    def test_paged_export_and_auth(self):
        calls=[]
        def fake(req,*args):
            p=urlsplit(req.full_url)
            q={k:v[0] for k,v in parse_qs(p.query).items()}
            if p.hostname=="oauth2.googleapis.com":
                self.assertEqual(req.get_method(),"POST")
                self.assertIn(b"code_verifier=",req.data)
                return b'{"access_token":"no-real-token", "refresh_token":"no-real-refresh","expires_in":3600}'
            self.assertEqual(req.get_method(),"GET")
            self.assertEqual(req.headers["Authorization"],"Bearer no-real-token")
            self.assertEqual(p.hostname,"youtube.googleapis.com")
            path=p.path.split("/v3/")[-1]
            calls.append(path)
            if path=="channels":
                self.assertEqual(q["mine"],"true")
                payload={"items":[{"id":"CHANNEL","snippet":{"title":"Demo channel"},"contentDetails":{"relatedPlaylists":{"uploads":"UU00000"}}}]}
            elif path=="playlistItems":
                start=int(q.get("pageToken","0"))
                self.assertEqual(q["maxResults"],"50")
                payload={"items":[{"snippet":{"title":f"Video {i}"},"contentDetails":{"videoId":f"v{i:010d}"},
                    "status":{"privacyStatus":["public","private","unlisted"][i%3]}} for i in range(start,min(start+50,103))]}
                if start+50<103:
                    payload["nextPageToken"]=str(start+50)
            elif path=="captions":
                n=int(q["videoId"][1:])
                def t(key,**kwargs):
                    return dict(id=key,snippet={"language":"en","trackKind":"standard","status":"serving",**kwargs})
                payload={"items":{0:[t("draft",isDraft=True)],1:[t("active",trackKind="ASR"),t("standard")],
                       2:[t("pending",status="syncing")],3:[t("denied")]}.get(n,[t("track"+str(n))])}
            elif path=="captions/active":
                self.assertEqual(q["tfmt"],"sbv")
                return SBV.encode()
            elif path=="captions/denied":
                raise yt.ItemError("Permission denied")
            else:
                self.assertTrue(path.startswith("captions/"))
                self.assertEqual(q["tfmt"],"srt")
                return SRT.encode()
            return json.dumps(payload).encode()
        app=cuebook.App(self.root)
        app.origin="http://127.0.0.1:45678"
        def done():
            deadline=time.monotonic()+15
            while app.snapshot()["busy"] and time.monotonic()<deadline:
                time.sleep(.01)
            s=app.snapshot()
            self.assertFalse(s["busy"])
            self.assertNotEqual(s["phase"],"error",s["message"])
            return s
        with patch("youtube.exchange",side_effect=fake):
            app.command(dict(action="connect",config=CLIENT,limit=50000))
            self.assertTrue(app.callback({"state":[app.pending[0].state],"code":["sample"]}))
            scan=done()
            self.assertEqual(len(scan["rows"]),103)
            self.assertEqual(scan["used"],4)
            app.command(dict(action="export"))
            s=done()
            self.assertEqual(s["phase"],"done")
            self.assertEqual(calls.count("playlistItems"),3)
            self.assertEqual(calls.count("captions"),103)
            self.assertEqual(s["used"],4+103*50+102*200)
            self.assertEqual(s["rows"][0]["status"],"No captions")
            self.assertEqual(len(s["rows"][1]["files"]),2)
            self.assertEqual(s["rows"][2]["status"],"No captions")
            self.assertEqual(s["rows"][3]["status"],"Needs review")
            self.assertEqual(s["rows"][-1]["status"],"Saved")
            self.assertEqual(len(list(app.archive.path.glob("*.srt"))),101)
            n=len(calls)
            app.command(dict(action="export"))
            done()
            self.assertEqual(n,len(calls))
            for path in (self.root/".cuebook").glob("*"):
                for value in ("no-real-token","no-real-refresh","fake-secret"):
                    self.assertNotIn(value,path.read_text(encoding="utf8"))
            app.command(dict(action="disconnect"))
            self.assertFalse(app.snapshot()["connected"])

    def test_track_selection(self):
        tracks=[dict(kind="ASR",lang="es"),dict(kind="standard",lang="en-US"),dict(kind="forced",lang="es")]
        self.assertEqual(archive.choose(tracks,"one","es"),tracks[:1])
        self.assertEqual(archive.choose(tracks,"one","en"),tracks[1:2])
        self.assertEqual(archive.choose(tracks,"all",""),tracks)

    def test_skip_private_videos(self):
        api=Mock()
        pub="Pub12345678"
        unl="Unl12345678"
        prv="Prv12345678"
        api.uploads.return_value={
            pub:dict(id=pub,title="Public Video",privacy="public",date="2026-01-01"),
            unl:dict(id=unl,title="Unlisted Video",privacy="unlisted",date="2026-01-02"),
            prv:dict(id=prv,title="Private Video",privacy="private",date="2026-01-03"),
        }
        api.tracks.side_effect=lambda vid:[dict(id="tr-"+vid,name="",lang="en",kind="standard",updated="2026")]
        api.download.return_value=SRT.encode()
        a=archive.Archive(self.root,"ch","Mix",skip_private=True)
        a.scan(api,"playlist")
        rows=a.rows()
        self.assertEqual([r["status"] for r in rows],["Queued","Queued","Skipped (private)"])
        a.export(api,Mock(),Mock())
        a.export(api,Mock(),Mock(),retry="all")
        called_vids=[call.args[0] for call in api.tracks.call_args_list]
        self.assertEqual(called_vids,[pub,unl,pub,unl])
        self.assertNotIn(prv,called_vids)
        self.assertEqual(api.download.call_count,2)
        self.assertEqual([r["status"] for r in a.rows()],["Saved","Saved","Skipped (private)"])
        self.assertEqual(list(a.path.glob(f"*{prv}*")),[])
        with (a.path/"links.csv").open(encoding="utf-8-sig") as f:
            csv_rows={r["Video ID"]:r for r in csv.DictReader(f)}
        self.assertEqual(len(csv_rows),3)
        self.assertEqual(csv_rows[prv]["Status"],"Skipped (private)")

        app=cuebook.App(self.root)
        app.api=api
        app.archive=archive.Archive(self.root,"ch2","Mix2",skip_private=False)
        app.playlist="playlist"
        app.report(connected=True,skip_private=False)
        app.archive.scan(api,"playlist")
        app.command(dict(action="options",skip_private=True))
        self.assertTrue(app.archive.skip_private)
        self.assertEqual(app.snapshot()["rows"][2]["status"],"Skipped (private)")
        app.command(dict(action="export",mode="all",skip_private=True))
        deadline=time.monotonic()+10
        while app.snapshot()["busy"] and time.monotonic()<deadline:
            time.sleep(.01)
        s=app.snapshot()
        self.assertEqual(s["phase"],"done")
        self.assertIn("1 private skipped",s["message"])
        self.assertEqual([r["status"] for r in s["rows"]],["Saved","Saved","Skipped (private)"])

    def test_title_filenames(self):
        api=Mock()
        v1="VidA1234567"
        v2="VidB1234567"
        v3="VidC1234567"
        api.uploads.return_value={
            v1:dict(id=v1,title="Local RAG: Demo | Part 1",privacy="unlisted",date="2026-01-01"),
            v2:dict(id=v2,title="Local RAG: Demo | Part 1",privacy="unlisted",date="2026-01-02"),
            v3:dict(id=v3,title="???",privacy="public",date="2026-01-03"),
        }
        api.tracks.side_effect=lambda vid:[dict(id="tr-"+vid,name="",lang="en",kind="asr",updated="2026")]
        api.download.return_value=SBV.encode()
        a=archive.Archive(self.root,"ch_titles","Title Test")
        a.scan(api,"playlist")
        a.export(api,Mock(),Mock())
        rows=a.rows()
        stems=[r["files"][0]["stem"] for r in rows]
        self.assertTrue(stems[0].startswith(f"Local RAG - Demo - Part 1 [{v1}].en."))
        self.assertTrue(stems[1].startswith(f"Local RAG - Demo - Part 1 [{v2}].en."))
        self.assertNotEqual(stems[0],stems[1])
        self.assertTrue(stems[2].startswith(f"{v3}.en."))
        for stem in stems:
            self.assertTrue((a.path/(stem+".md")).is_file())
            self.assertTrue((a.path/(stem+".srt")).is_file())
        index_md=(a.path/"Index.md").read_text(encoding="utf-8")
        self.assertIn("Local%20RAG%20-%20Demo%20-%20Part%201%20%5B"+v1+"%5D.en.",index_md)
        a2=archive.Archive(self.root,"ch_titles","Title Test")
        self.assertEqual([r["status"] for r in a2.rows()],["Saved","Saved","Saved"])
        a2.export(api,Mock(),Mock())
        self.assertEqual(api.download.call_count,3)

if __name__=="__main__":
    unittest.main(verbosity=2)
