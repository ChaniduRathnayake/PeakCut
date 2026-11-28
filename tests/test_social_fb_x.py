"""Facebook Page 3-step Reels publishing and X (Twitter) OAuth 2.0 PKCE + 5 MB chunked video upload & posting."""
import base64
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-fbx-")
os.environ.update(
    DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="https://clips.example.com",
    PEAKCUT_FB_APP_ID="", PEAKCUT_FB_APP_SECRET="", PEAKCUT_X_CLIENT_ID="", PEAKCUT_X_CLIENT_SECRET="",
)
sys.path.insert(0, ".")
from fastapi.testclient import TestClient  # noqa: E402
from studio import accounts, auth, config, ctx, db, jobs, posting, server  # noqa: E402

db.init()
fails = []
BASE = "https://clips.example.com"
H = {"Origin": BASE}
cl = TestClient(server.app, base_url=BASE, follow_redirects=False)


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    ok or fails.append(name)


# ---- Save Facebook & X app credentials
for pf, cid in (("facebook", "fb_app_111"), ("x", "x_client_222")):
    r = cl.put("/api/apps", json={"platform": pf, "client_id": cid, "client_secret": f"{pf}_sec_999"}, headers=H)
    check(f"{pf} app setup saved", (r.status_code, r.json()[pf]["ready"]), (200, True))


class R:
    def __init__(self, code, data=None, text=None):
        self.status_code, self._d = code, data
        self.text = text if text is not None else json.dumps(data or {})

    def json(self):
        return self._d


calls, chunks = [], []
fb_state = {"polls": 0, "has_pages": True}
x_state = {"polls": 0, "verifier": ""}


def fake_get(url, params=None, headers=None, timeout=None, **_k):
    calls.append(("GET", url, params, headers or {}))
    if url == "https://graph.facebook.com/v21.0/oauth/access_token":
        if (params or {}).get("grant_type") == "fb_exchange_token":
            return R(200, {"access_token": "fb_user_long"})
        return R(200, {"access_token": "fb_user_short"})
    if url == "https://graph.facebook.com/v21.0/me":
        return R(200, {"id": "fbu_77"})
    if url == "https://graph.facebook.com/v21.0/me/accounts":
        if not fb_state["has_pages"]:
            return R(200, {"data": []})
        return R(200, {"data": [
            {"id": "pg_10", "name": "Daily Clips Page", "access_token": "page_tok_10", "category": "Media"},
            {"id": "pg_20", "name": "Gaming Highlights", "access_token": "page_tok_20", "category": "Gaming Video Creator"},
        ]})
    if url == "https://graph.facebook.com/v21.0/reel_vid_1":
        fb_state["polls"] += 1
        st = "processing" if fb_state["polls"] < 2 else "ready"
        return R(200, {"status": {"video_status": st, "publishing_phase": {"status": "complete" if st == "ready" else "in_progress"}},
                       "permalink_url": "/reel/reel_vid_1/"})
    if url.endswith("/video_insights"):
        return R(200, {"data": [{"values": [{"value": 4250}]}]})
    if url == "https://api.x.com/2/users/me":
        return R(200, {"data": {"id": "xu_55", "username": "peakclipper", "name": "Peak Clipper"}})
    if url == "https://api.x.com/2/media/upload":
        x_state["polls"] += 1
        st = "in_progress" if x_state["polls"] < 2 else "succeeded"
        return R(200, {"data": {"id": "x_media_99", "processing_info": {"state": st, "check_after_secs": 1}}})
    return R(404, {})


def fake_post(url, data=None, json=None, headers=None, files=None, content=None, timeout=None, **_k):
    calls.append(("POST", url, data or json, headers or {}))
    if url.endswith("/pg_10/video_reels"):
        if (data or {}).get("upload_phase") == "start":
            return R(200, {"video_id": "reel_vid_1", "upload_url": "https://rupload.facebook.com/video-upload/v21.0/reel_vid_1"})
        if (data or {}).get("upload_phase") == "finish":
            return R(200, {"success": True})
    if url == "https://rupload.facebook.com/video-upload/v21.0/reel_vid_1":
        chunks.append(("fb_bin", len(content or b""), headers))
        return R(200, {"success": True})
    if url == "https://api.x.com/2/oauth2/token":
        if (data or {}).get("grant_type") == "refresh_token":
            return R(200, {"access_token": "x_acc_2", "refresh_token": "x_ref_2", "expires_in": 7200, "scope": accounts.X_SCOPES})
        x_state["verifier"] = (data or {}).get("code_verifier", "")
        return R(200, {"access_token": "x_acc_1", "refresh_token": "x_ref_1", "expires_in": 7200, "scope": accounts.X_SCOPES})
    if url == "https://api.x.com/2/media/upload/initialize":
        return R(200, {"data": {"id": "x_media_99"}})
    if url.endswith("/x_media_99/append"):
        chunks.append(("x_seg", int(data["segment_index"]), len(files["media"][1])))
        return R(204, {})
    if url.endswith("/x_media_99/finalize"):
        return R(200, {"data": {"id": "x_media_99", "processing_info": {"state": "pending", "check_after_secs": 1}}})
    if url == "https://api.x.com/2/tweets":
        return R(201, {"data": {"id": "tw_888999"}})
    return R(404, {})


accounts.httpx.get, accounts.httpx.post = fake_get, fake_post
accounts.time.sleep = lambda _s: None

# ---- 1. Facebook Page OAuth & 3-step Reels upload
fb_state["has_pages"] = False
r = cl.get("/oauth/facebook/start")
st = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
back = cl.get("/oauth/facebook/callback", params={"code": "fb_code", "state": st})
check("Facebook without a Page explains that only Pages can be posted to",
      "Page" in back.headers["location"] and "connect_error" in back.headers["location"])

fb_state["has_pages"] = True
r = cl.get("/oauth/facebook/start")
loc = urlparse(r.headers["location"])
q = parse_qs(loc.query)
check("Facebook OAuth asks for pages_manage_posts on facebook.com",
      (loc.netloc, "pages_manage_posts" in q["scope"][0]), ("www.facebook.com", True))
back = cl.get("/oauth/facebook/callback", params={"code": "fb_code", "state": q["state"][0]})
check("Facebook Pages connect cleanly", "connected=facebook" in back.headers["location"])
listed = cl.get("/api/accounts").json()
check("both shared Facebook Pages are connected with their names",
      [a["name"] for a in listed if a["platform"] == "facebook"], ["Daily Clips Page", "Gaming Highlights"])
check("Page tokens never reach the browser", "page_tok_10" in json.dumps(listed), False)

# ---- 2. X OAuth 2.0 PKCE & chunked video upload
r = cl.get("/oauth/x/start")
loc = urlparse(r.headers["location"])
q = parse_qs(loc.query)
challenge = q["code_challenge"][0]
check("X OAuth uses x.com with S256 PKCE challenge and media.write scope",
      (loc.netloc, q["code_challenge_method"][0], "media.write" in q["scope"][0]), ("x.com", "S256", True))
back = cl.get("/oauth/x/callback", params={"code": "x_code", "state": q["state"][0]})
check("X account connects and verifies the exact PKCE code_verifier",
      ("connected=x" in back.headers["location"],
       base64.urlsafe_b64encode(hashlib.sha256(x_state["verifier"].encode()).digest()).decode().rstrip("=") == challenge),
      (True, True))

# ---- 3. Upload & posting queue integration for both Facebook and X
uid = auth.local_user().id
with ctx.as_user(uid):
    job = jobs.create({"type": "file", "path": "", "name": "v.mp4"}, {}, enqueue=False)
    cdir = Path(job["dir"]) / "clips"
    cdir.mkdir(parents=True, exist_ok=True)
    # 6.2 MB fake MP4 so X splits it across 2 chunks (5 MB + 1.2 MB)
    mp4 = cdir / "clip01.mp4"
    mp4.write_bytes(b"\x00" * 6_200_000)
    clip = {"id": "clip01", "status": "done", "file": "clip01.mp4", "title": "Insane Clutch Moment",
            "description": "Watch until the very end " + "x" * 300, "hashtags": ["gaming", "clips"], "score": 90}
    job["clips"].append(clip)
    jobs.save(job)

    fb_acc = accounts.get("fb_pg_10")
    rid_fb, url_fb = accounts.facebook_upload(fb_acc, mp4, "Insane Clutch #gaming")
    check("Facebook 3-step Reels upload sends binary file and finishes with permalink",
          (rid_fb, url_fb, chunks[0][0], chunks[0][1]), ("reel_vid_1", "https://www.facebook.com/reel/reel_vid_1/", "fb_bin", 6_200_000))
    check("Facebook Reel views are read from Graph video_insights", accounts.facebook_views(fb_acc, "reel_vid_1"), 4250)

    chunks.clear()
    x_acc = accounts.get("x_xu_55")
    rid_x, url_x = accounts.x_upload(x_acc, mp4, clip["title"] + "\n\n" + clip["description"])
    check("X splits 6.2 MB video into two 5 MB + 1.2 MB append segments, polls processing, and posts tweet",
          (rid_x, url_x, chunks), ("tw_888999", "https://x.com/peakclipper/status/tw_888999",
                                   [("x_seg", 0, 5_000_000), ("x_seg", 1, 1_200_000)]))
    tweet_call = [c for c in calls if c[1] == "https://api.x.com/2/tweets"][-1]
    check("X post text is safely capped at 280 characters", len(tweet_call[2]["text"]) <= 280)

    # Token refresh on X
    x_acc["expires"] = 0
    accounts._put(x_acc)
    check("expired X token refreshes and keeps the rotated refresh token",
          (accounts._x_token(accounts.get("x_xu_55")), accounts.get("x_xu_55")["refresh_token"]), ("x_acc_2", "x_ref_2"))

    # Queue -> posting._post end-to-end for Facebook & X
    fb_state["polls"] = 1
    x_state["polls"] = 1
    queued = posting.enqueue(job, clip, ["fb_pg_20", "x_xu_55"], now=True)
    for p in queued:
        posting._post(p)
    check("posting._post publishes queued posts to both Facebook Pages and X",
          [p["status"] for p in queued], ["posted", "posted"])

db.engine.dispose()
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
