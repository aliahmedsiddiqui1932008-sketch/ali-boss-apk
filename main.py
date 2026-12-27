import json
import os
import random
import threading
from pathlib import Path

import yt_dlp
from android.runnable import run_on_ui_thread
from jnius import PythonJavaClass, autoclass, java_method
from kivy.app import App
from kivy.clock import Clock
from kivy.uix.widget import Widget

APP_NAME = "Ali Boss"

FEED_POOLS = {
    "For You": [
        "self improvement discipline #shorts",
        "andrew tate mindset motivation #shorts",
        "looksmaxxing skincare jawline #shorts",
        "k shami looksmaxxing #shorts",
        "gym discipline hard work #shorts",
        "looksmaxxing glow up #shorts",
        "masculine mindset focus #shorts",
        "dopamine detox habits #shorts",
        "high value man habits #shorts",
        "mens grooming glow up #shorts",
        "confidence body language tips #shorts",
        "mental toughness discipline #shorts",
        "gaming highlights clutch #shorts",
    ],
    "Mindset": [
        "andrew tate discipline motivation #shorts",
        "self improvement habits focus #shorts",
        "stoic mindset hard work #shorts",
        "david goggins mindset #shorts",
        "success discipline rules #shorts",
        "dopamine detox productivity #shorts",
        "mental toughness focus #shorts",
        "wealth mindset hustle #shorts",
        "morning routine discipline #shorts",
        "overcoming laziness motivation #shorts",
        "unbreakable mindset discipline #shorts",
        "self mastery focus #shorts",
    ],
    "Looksmax": [
        "looksmaxxing guide skincare hair #shorts",
        "k shami looksmaxxing tips #shorts",
        "mens grooming jawline posture #shorts",
        "glow up transformation men #shorts",
        "mewing jawline exercises #shorts",
        "mens skincare routine clear skin #shorts",
        "hairstyle tips face shape men #shorts",
        "debloat face jawline tips #shorts",
        "style fashion tips men #shorts",
        "posture neck training men #shorts",
        "facial aesthetics grooming #shorts",
        "mens glow up guide #shorts",
    ],
    "Gaming": [
        "insane gaming clips highlights #shorts",
        "pro gamer clutch moments #shorts",
        "best fps plays montage #shorts",
        "unreal gaming reflexes #shorts",
        "funny pro gamer moments #shorts",
        "epic gaming comeback #shorts",
        "esports pro highlights #shorts",
    ],
}

FRESH_MODIFIERS = [
    "", "2026", "2025", "viral", "edit", "tips", "daily", "best",
    "mindset", "new", "motivation", "guide", "secrets", "rules", "pro",
]

BLOCKED_WORDS = [
    "prank", "drama", "gossip", "mukbang", "asmr", "unboxing",
    "full episode", "podcast", "reaction", "cringe",
]

SEEN_IDS = set()
SAVED_REELS = []
DATA_DIR = Path(".")
WEBVIEW_REF = None
CALLBACK_REF = None
ACTIVE_JOB_ID = 0
JOB_RUNNING = False

def init_storage(user_dir):
    global DATA_DIR, SEEN_IDS, SAVED_REELS
    DATA_DIR = Path(user_dir)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    seen_file = DATA_DIR / "seen_history.json"
    if seen_file.exists():
        try:
            SEEN_IDS = set(json.loads(seen_file.read_text(encoding="utf-8")))
        except Exception:
            SEEN_IDS = set()

    saved_file = DATA_DIR / "saved_reels.json"
    if saved_file.exists():
        try:
            SAVED_REELS = json.loads(saved_file.read_text(encoding="utf-8"))
        except Exception:
            SAVED_REELS = []

def persist_seen():
    try:
        trimmed = list(SEEN_IDS)[-1500:]
        (DATA_DIR / "seen_history.json").write_text(json.dumps(trimmed), encoding="utf-8")
    except Exception:
        pass

def persist_saved():
    try:
        (DATA_DIR / "saved_reels.json").write_text(json.dumps(SAVED_REELS, indent=2), encoding="utf-8")
    except Exception:
        pass
class SilentLogger:
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass

def make_watch_url(vid_id):
    return "".join(["https://", "youtube.com", "/watch?v=", str(vid_id)])

def make_shorts_url(vid_id):
    return "".join(["https://", "youtube.com", "/shorts/", str(vid_id)])

def make_ydl(flat=False):
    opts = {
        "logger": SilentLogger(),
        "no_warnings": True,
        "ignoreerrors": True,
        "noprogress": True,
        "socket_timeout": 10,
    }
    if flat:
        opts["extract_flat"] = "in_playlist"
    return yt_dlp.YoutubeDL(opts)

def extract_h264_av_urls(info):
    formats = info.get("formats") or []

    for f in reversed(formats):
        u = f.get("url")
        if (
            u
            and u.startswith("https://")
            and f.get("ext") == "mp4"
            and "avc1" in (f.get("vcodec") or "")
            and (f.get("acodec") or "") not in ("", "none")
            and (f.get("height") or 0) <= 720
        ):
            return u, ""

    vid_url, aud_url = None, None
    for f in reversed(formats):
        u = f.get("url")
        vc = f.get("vcodec") or ""
        ac = f.get("acodec") or ""
        if (
            not vid_url
            and u
            and u.startswith("https://")
            and f.get("ext") == "mp4"
            and "avc1" in vc
            and ac in ("", "none")
            and (f.get("height") or 0) <= 720
        ):
            vid_url = u
        if (
            not aud_url
            and u
            and u.startswith("https://")
            and vc in ("", "none")
            and ac not in ("", "none")
            and f.get("ext") in {"m4a", "mp4"}
        ):
            aud_url = u
        if vid_url and aud_url:
            break

    return vid_url, (aud_url or "")

@run_on_ui_thread
def push_single_video_to_js(video_obj):
    if WEBVIEW_REF is None:
        return
    payload = json.dumps(video_obj)
    WEBVIEW_REF.evaluateJavascript(f"window.appendOneShort({payload});", None)

@run_on_ui_thread
def notify_batch_done(found_count):
    if WEBVIEW_REF is None:
        return
    WEBVIEW_REF.evaluateJavascript(f"window.onBatchFinished({found_count});", None)

def close_app_cleanly():
    try:
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        PythonActivity.mActivity.finish()
    except Exception:
        pass
    app = App.get_running_app()
    if app:
        app.stop()

def start_fetch_job(category="For You", count=5, force=False):
    global ACTIVE_JOB_ID, JOB_RUNNING
    if category == "Saved":
        threading.Thread(target=load_saved_tab_streams, daemon=True).start()
        return

    if JOB_RUNNING and not force:
        return
    ACTIVE_JOB_ID += 1
    job_id = ACTIVE_JOB_ID
    threading.Thread(
        target=stream_shorts_progressively,
        args=(category, count, job_id),
        daemon=True,
    ).start()

def load_saved_tab_streams():
    global JOB_RUNNING
    JOB_RUNNING = True
    found = 0
    try:
        with make_ydl(flat=False) as ydl:
            for item in reversed(SAVED_REELS):
                vid_id = item.get("id")
                if not vid_id:
                    continue
                info = ydl.extract_info(make_watch_url(vid_id), download=False)
                if not info:
                    continue
                vid_url, aud_url = extract_h264_av_urls(info)
                if not vid_url:
                    continue
                push_single_video_to_js({
                    "id": vid_id,
                    "video_url": vid_url,
                    "audio_url": aud_url,
                    "title": item.get("title") or info.get("title") or "Saved Short",
                    "creator": item.get("creator") or info.get("uploader") or "Creator",
                    "tag": item.get("tag") or "Saved",
                    "original_url": make_shorts_url(vid_id),
                    "is_saved": True,
                })
                found += 1
    except Exception:
        pass
    finally:
        JOB_RUNNING = False
        notify_batch_done(found)

def stream_shorts_progressively(category="For You", count=5, job_id=0):
    global JOB_RUNNING
    JOB_RUNNING = True
    found = 0

    try:
        queries = FEED_POOLS.get(category, FEED_POOLS["For You"])
        for _attempt in range(3):
            if job_id != ACTIVE_JOB_ID or found >= count:
                break

            base_q = random.choice(queries)
            full_q = f"{base_q} {random.choice(FRESH_MODIFIERS)}".strip()
            tag_label = base_q.replace("#shorts", "").strip().title()

            with make_ydl(flat=True) as ydl:
                res = ydl.extract_info(f"ytsearch20:{full_q}", download=False)
                entries = res.get("entries", []) if res else []
                random.shuffle(entries)

            saved_ids = {s.get("id") for s in SAVED_REELS}

            with make_ydl(flat=False) as ydl:
                for entry in entries:
                    if job_id != ACTIVE_JOB_ID:
                        return
                    if not entry:
                        continue

                    vid_id = entry.get("id")
                    title = entry.get("title") or "Untitled Short"
                    flat_dur = entry.get("duration")

                    if flat_dur and flat_dur > 60:
                        continue
                    if not vid_id or len(str(vid_id)) != 11 or vid_id in SEEN_IDS:
                        continue
                    if any(b in title.lower() for b in BLOCKED_WORDS):
                        continue

                    info = ydl.extract_info(make_watch_url(vid_id), download=False)
                    if not info:
                        continue

                    duration = info.get("duration") or 0
                    if duration > 60:
                        SEEN_IDS.add(vid_id)
                        continue

                    vid_url, aud_url = extract_h264_av_urls(info)
                    if not vid_url:
                        continue

                    SEEN_IDS.add(vid_id)
                    persist_seen()

                    push_single_video_to_js({
                        "id": vid_id,
                        "video_url": vid_url,
                        "audio_url": aud_url,
                        "title": title,
                        "creator": info.get("uploader") or info.get("channel") or "Creator",
                        "tag": tag_label,
                        "original_url": make_shorts_url(vid_id),
                        "is_saved": vid_id in saved_ids,
                    })
                    found += 1

                    if found >= count:
                        break
    except Exception:
        pass
    finally:
        if job_id == ACTIVE_JOB_ID:
            JOB_RUNNING = False
            notify_batch_done(found)

class JsPollCallback(PythonJavaClass):
    __javainterfaces__ = ["android/webkit/ValueCallback"]
    __javacontext__ = "app"

    @java_method("(Ljava/lang/Object;)V")
    def onReceiveValue(self, value):
        if not value:
            return
        try:
            cmd = json.loads(str(value))
        except Exception:
            return
        if not cmd:
            return

        if cmd == "EXIT_APP":
            Clock.schedule_once(lambda dt: close_app_cleanly(), 0.2)
        elif cmd.startswith("RESET:"):
            cat = cmd.split(":", 1)[1]
            start_fetch_job(cat, 5, force=True)
        elif cmd.startswith("MORE:"):
            cat = cmd.split(":", 1)[1]
            start_fetch_job(cat, 5, force=False)
        elif cmd.startswith("SAVE:"):
            try:
                item = json.loads(cmd.split(":", 1)[1])
                vid_id = item.get("id")
                existing = [s for s in SAVED_REELS if s.get("id") == vid_id]
                if existing:
                    SAVED_REELS[:] = [s for s in SAVED_REELS if s.get("id") != vid_id]
                else:
                    SAVED_REELS.append({
                        "id": vid_id,
                        "title": item.get("title"),
                        "creator": item.get("creator"),
                        "tag": item.get("tag"),
                    })
                persist_saved()
            except Exception:
                pass
APP_SHELL = """<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<style>
  * {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    user-select: none;
    -webkit-tap-highlight-color: transparent;
  }
  html, body {
    height: 100%;
    background: #000;
    color: #fff;
    font-family: system-ui, -apple-system, sans-serif;
    overflow: hidden;
  }
  #goal-screen {
    position: fixed;
    inset: 0;
    z-index: 50;
    background: radial-gradient(circle at top, #14281d, #050507 70%);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 28px;
    text-align: center;
  }
  .brand-badge {
    background: rgba(29, 185, 84, 0.15);
    color: #1db954;
    border: 1px solid rgba(29, 185, 84, 0.4);
    padding: 6px 14px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 1.2px;
    text-transform: uppercase;
    margin-bottom: 14px;
  }
  .goal-title {
    font-size: 30px;
    font-weight: 900;
    letter-spacing: -0.5px;
    margin-bottom: 8px;
  }
  .goal-sub {
    font-size: 14px;
    color: #a0a0ab;
    max-width: 290px;
    line-height: 1.4;
    margin-bottom: 24px;
  }
  .goal-input {
    width: 150px;
    height: 64px;
    background: #121216;
    border: 2px solid #2c2c34;
    border-radius: 16px;
    color: #fff;
    font-size: 28px;
    font-weight: 800;
    text-align: center;
    outline: none;
    margin-bottom: 14px;
  }
  .goal-input:focus {
    border-color: #1db954;
  }
  .presets {
    display: flex;
    gap: 8px;
    margin-bottom: 22px;
  }
  .preset-btn {
    background: #18181f;
    color: #ccc;
    border: 1px solid #2c2c35;
    padding: 7px 14px;
    border-radius: 12px;
    font-size: 13px;
    font-weight: 700;
  }
  .start-btn {
    width: 100%;
    max-width: 260px;
    height: 50px;
    background: #1db954;
    color: #000;
    border: none;
    border-radius: 25px;
    font-size: 16px;
    font-weight: 900;
    letter-spacing: 0.3px;
  }
  #goal-err {
    color: #ff5252;
    font-size: 12px;
    margin-top: 10px;
    height: 16px;
    font-weight: 600;
  }
  .top-header {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    z-index: 20;
    background: linear-gradient(to bottom, rgba(0, 0, 0, 0.85), rgba(0, 0, 0, 0));
    padding: 12px 10px 18px;
  }
  .tabs {
    display: flex;
    justify-content: center;
    gap: 5px;
    flex-wrap: nowrap;
    overflow-x: auto;
  }
  .tab {
    background: rgba(25, 25, 30, 0.82);
    color: #ccc;
    border: 1px solid rgba(255, 255, 255, 0.18);
    padding: 6px 12px;
    border-radius: 18px;
    font-size: 12px;
    font-weight: 700;
    white-space: nowrap;
  }
  .tab.active {
    background: #fff;
    color: #000;
    border-color: #fff;
  }
  .hud-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 6px 0;
  }
  #counter-pill {
    background: rgba(0, 0, 0, 0.65);
    color: #ddd;
    border: 1px solid rgba(255, 255, 255, 0.15);
    padding: 4px 10px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 700;
  }
  #sound-pill {
    background: rgba(0, 0, 0, 0.75);
    border: 1px solid rgba(255, 255, 255, 0.28);
    color: #fff;
    padding: 5px 11px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 700;
  }
  .feed {
    height: 100vh;
    width: 100vw;
    overflow-y: scroll;
    scroll-snap-type: y mandatory;
    -webkit-overflow-scrolling: touch;
    overflow-anchor: none;
  }
  .slide {
    position: relative;
    height: 100vh;
    width: 100vw;
    scroll-snap-align: start;
    scroll-snap-stop: always;
    background: #000;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow-anchor: none;
  }
  video {
    width: 100%;
    height: 100%;
    object-fit: contain;
    background: #000;
    z-index: 5;
  }
  .spinner {
    position: absolute;
    font-size: 13px;
    color: #666;
    pointer-events: none;
    z-index: 1;
  }
  .heart-burst {
    position: absolute;
    z-index: 25;
    font-size: 74px;
    color: #ff2d55;
    pointer-events: none;
    opacity: 0;
    transform: scale(0.4);
    transition: all 0.35s cubic-bezier(0.17, 0.89, 0.32, 1.49);
  }
  .heart-burst.show {
    opacity: 0.95;
    transform: scale(1.15);
  }
  .action-rail {
    position: absolute;
    right: 12px;
    bottom: 110px;
    z-index: 18;
    display: flex;
    flex-direction: column;
    gap: 16px;
    align-items: center;
  }
  .rail-btn {
    width: 46px;
    height: 46px;
    border-radius: 23px;
    background: rgba(20, 20, 25, 0.72);
    border: 1px solid rgba(255, 255, 255, 0.18);
    color: #fff;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 18px;
    backdrop-filter: blur(4px);
  }
  .rail-btn.liked {
    color: #ff2d55;
    border-color: rgba(255, 45, 85, 0.5);
  }
  .rail-btn.saved {
    color: #ffd60a;
    border-color: rgba(255, 214, 10, 0.5);
  }
  .rail-lbl {
    font-size: 10px;
    color: #ddd;
    font-weight: 700;
    margin-top: 3px;
    text-shadow: 0 1px 3px #000;
  }
  .credit-card {
    position: absolute;
    bottom: 18px;
    left: 14px;
    right: 72px;
    z-index: 15;
    background: linear-gradient(to top, rgba(0, 0, 0, 0.88), rgba(0, 0, 0, 0.25));
    padding: 10px 12px;
    border-radius: 12px;
    pointer-events: none;
  }
  .tag {
    display: inline-block;
    background: rgba(29, 185, 84, 0.2);
    color: #3be374;
    padding: 2px 7px;
    border-radius: 6px;
    font-size: 10px;
    font-weight: 800;
    text-transform: uppercase;
    margin-bottom: 5px;
  }
  .creator {
    font-size: 15px;
    font-weight: 800;
    margin-bottom: 4px;
    text-shadow: 0 1px 3px #000;
  }
  .title {
    font-size: 12.5px;
    color: #e5e5ea;
    line-height: 1.35;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .progress-track {
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    height: 3px;
    background: rgba(255, 255, 255, 0.2);
    z-index: 22;
  }
  .progress-fill {
    height: 100%;
    width: 0%;
    background: #1db954;
  }
  #sentinel {
    height: 160px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    align-items: center;
    justify-content: center;
    color: #999;
    font-size: 13px;
    scroll-snap-align: start;
    overflow-anchor: none;
  }
  .retry-btn {
    background: #1db954;
    color: #000;
    border: none;
    padding: 8px 18px;
    border-radius: 18px;
    font-weight: 800;
    font-size: 13px;
  }
  #loader, #done-screen {
    position: fixed;
    inset: 0;
    display: none;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    background: #000;
    z-index: 40;
    text-align: center;
    padding: 24px;
  }
</style>
</head>
<body>

  <div id="goal-screen">
    <div class="brand-badge">Ali Boss</div>
    <div class="goal-title">Set Your Limit</div>
    <div class="goal-sub">How many productive reels do you want to watch this session? (Max 99)</div>
    <input id="goal-input" class="goal-input" type="number" min="1" max="99" value="10" inputmode="numeric">
    <div class="presets">
      <button class="preset-btn" onclick="setPreset(5)">5</button>
      <button class="preset-btn" onclick="setPreset(15)">15</button>
      <button class="preset-btn" onclick="setPreset(30)">30</button>
      <button class="preset-btn" onclick="setPreset(50)">50</button>
    </div>
    <button class="start-btn" onclick="startSession()">Enter Ali Boss</button>
    <div id="goal-err"></div>
  </div>

  <div id="done-screen">
    <div class="brand-badge">Session Complete</div>
    <div class="goal-title">Discipline Locked In</div>
    <div class="goal-sub" id="done-msg">You reached your target. Closing Ali Boss now...</div>
  </div>

  <div class="top-header">
    <div class="tabs">
      <button class="tab active" onclick="switchCat('For You', this)">For You</button>
      <button class="tab" onclick="switchCat('Mindset', this)">Mindset</button>
      <button class="tab" onclick="switchCat('Looksmax', this)">Looksmax</button>
      <button class="tab" onclick="switchCat('Gaming', this)">Gaming</button>
      <button class="tab" onclick="switchCat('Saved', this)">Saved</button>
    </div>
    <div class="hud-row">
      <div id="counter-pill">Ali Boss • 0 / 10</div>
      <div id="sound-pill" onclick="enableSound()">Tap for Sound</div>
    </div>
  </div>

  <div id="loader">Loading Ali Boss Feed...</div>
  <div class="feed" id="feed">
    <div id="sentinel">
      <span id="sentinel-msg">Loading Shorts...</span>
      <button class="retry-btn" onclick="forceLoadMore()">Load More</button>
    </div>
  </div>
<script>
  const BLANK = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  let currentCat = 'For You';
  let requesting = false;
  let pendingCommand = '';
  let requestTimer = null;
  let soundEnabled = false;
  let activeVideo = null;
  let activeAudio = null;
  let maxGoal = 10;
  let watchedIds = new Set();
  let sessionClosed = false;

  const feed = document.getElementById('feed');
  const sentinel = document.getElementById('sentinel');
  const sentinelMsg = document.getElementById('sentinel-msg');
  const loader = document.getElementById('loader');
  const soundPill = document.getElementById('sound-pill');
  const counterPill = document.getElementById('counter-pill');

  function setPreset(n) {
    document.getElementById('goal-input').value = n;
  }

  function startSession() {
    const val = parseInt(document.getElementById('goal-input').value, 10);
    const err = document.getElementById('goal-err');
    if (isNaN(val) || val < 1 || val > 99) {
      err.textContent = 'Enter a number between 1 and 99';
      return;
    }
    maxGoal = val;
    document.getElementById('goal-screen').style.display = 'none';
    counterPill.textContent = `Ali Boss • 0 / ${maxGoal}`;
    requestMore(true);
  }

  window.popPendingCommand = () => {
    const c = pendingCommand;
    pendingCommand = '';
    return c;
  };

  function triggerGoalExit() {
    if (sessionClosed) return;
    sessionClosed = true;
    if (activeVideo) activeVideo.pause();
    if (activeAudio) activeAudio.pause();
    document.getElementById('done-msg').textContent = `You watched ${maxGoal} reels. Stay focused, Ali Boss! Closing...`;
    document.getElementById('done-screen').style.display = 'flex';
    setTimeout(() => {
      pendingCommand = 'EXIT_APP';
    }, 1600);
  }

  function recordWatch(vidId) {
    if (sessionClosed || !vidId) return;
    watchedIds.add(vidId);
    counterPill.textContent = `Ali Boss • ${watchedIds.size} / ${maxGoal}`;
    if (watchedIds.size > maxGoal) {
      triggerGoalExit();
    }
  }

  function enableSound() {
    soundEnabled = true;
    soundPill.textContent = 'Sound ON';
    soundPill.style.borderColor = '#1db954';
    if (activeVideo) {
      activeVideo.muted = false;
      activeVideo.volume = 1.0;
    }
    if (activeAudio && activeAudio.dataset.src) {
      if (!activeAudio.src) activeAudio.src = activeAudio.dataset.src;
      activeAudio.muted = false;
      activeAudio.volume = 1.0;
      if (activeVideo && !activeVideo.paused) {
        activeAudio.currentTime = activeVideo.currentTime;
        activeAudio.play().catch(() => {});
      }
    }
  }

  function startMedia(vid, aud) {
    activeVideo = vid;
    activeAudio = aud;
    if (!vid.src) vid.src = vid.dataset.src;
    if (aud && aud.dataset.src && !aud.src) aud.src = aud.dataset.src;
    vid.muted = !soundEnabled;
    vid.volume = 1.0;
    if (aud) {
      aud.muted = !soundEnabled;
      aud.volume = 1.0;
    }
    vid.play().then(() => {
      if (aud && aud.dataset.src && soundEnabled) {
        aud.currentTime = vid.currentTime;
        aud.play().catch(() => {});
      }
    }).catch(() => {});
  }

  function stopMedia(vid, aud) {
    vid.pause();
    vid.removeAttribute('src');
    vid.load();
    if (aud) {
      aud.pause();
      aud.removeAttribute('src');
      aud.load();
    }
  }

  function updateCounterAndFetch() {
    const all = Array.from(document.querySelectorAll('.slide'));
    if (!all.length) return;
    const idx = Math.round(feed.scrollTop / window.innerHeight);
    if (currentCat !== 'Saved' && all.length - (idx + 1) <= 3 && !requesting) {
      requestMore(false);
    }
  }

  const obs = new IntersectionObserver(es => {
    es.forEach(e => {
      const v = e.target.querySelector('video');
      const a = e.target.querySelector('audio');
      if (!v) return;
      if (e.isIntersecting) {
        recordWatch(e.target.dataset.vid);
        startMedia(v, a);
        updateCounterAndFetch();
      } else {
        stopMedia(v, a);
      }
    });
  }, { root: feed, threshold: 0.6 });

  feed.addEventListener('scroll', updateCounterAndFetch, { passive: true });

  function forceLoadMore() {
    requesting = false;
    requestMore(false);
  }

  function requestMore(reset) {
    if (requesting && !reset) return;
    requesting = true;
    clearTimeout(requestTimer);
    requestTimer = setTimeout(() => {
      requesting = false;
    }, 10000);
    if (reset) {
      document.querySelectorAll('.slide').forEach(el => el.remove());
      loader.style.display = 'flex';
    }
    sentinelMsg.textContent = currentCat === 'Saved' ? 'Loading Saved Shorts...' : 'Queueing 5 more Shorts...';
    pendingCommand = (reset ? 'RESET:' : 'MORE:') + currentCat;
  }

  window.appendOneShort = function(v) {
    loader.style.display = 'none';
    const before = document.querySelectorAll('.slide').length;
    const saved = feed.scrollTop;
    const s = document.createElement('div');
    s.className = 'slide';
    s.dataset.vid = v.id;
    s.innerHTML = `
      <div class="spinner">Buffering stream...</div>
      <div class="heart-burst">&#10084;</div>
      <video poster="${BLANK}" data-src="${v.video_url}" loop playsinline webkit-playsinline></video>
      <audio data-src="${v.audio_url}" loop preload="auto"></audio>

      <div class="action-rail">
        <div style="text-align:center">
          <button class="rail-btn like-btn">&#9829;</button>
          <div class="rail-lbl">Like</div>
        </div>
        <div style="text-align:center">
          <button class="rail-btn save-btn ${v.is_saved ? 'saved' : ''}">&#9733;</button>
          <div class="rail-lbl">Save</div>
        </div>
        <div style="text-align:center">
          <a class="rail-btn" href="${v.original_url}" style="text-decoration:none">&#8599;</a>
          <div class="rail-lbl">Credit</div>
        </div>
      </div>

      <div class="credit-card">
        <div class="tag">${v.tag}</div>
        <div class="creator">@${v.creator}</div>
        <div class="title">${v.title}</div>
      </div>

      <div class="progress-track"><div class="progress-fill"></div></div>
    `;

    const vid = s.querySelector('video');
    const aud = s.querySelector('audio');
    const fill = s.querySelector('.progress-fill');
    const likeBtn = s.querySelector('.like-btn');
    const saveBtn = s.querySelector('.save-btn');
    const burst = s.querySelector('.heart-burst');

    vid.addEventListener('timeupdate', () => {
      if (vid.duration) fill.style.width = ((vid.currentTime / vid.duration) * 100) + '%';
    });
    vid.addEventListener('error', () => {
      s.remove();
      updateCounterAndFetch();
    });
    vid.addEventListener('pause', () => {
      if (aud) aud.pause();
    });
    vid.addEventListener('playing', () => {
      if (aud && aud.dataset.src && soundEnabled) {
        if (!aud.src) aud.src = aud.dataset.src;
        if (Math.abs(aud.currentTime - vid.currentTime) > 0.35) aud.currentTime = vid.currentTime;
        aud.play().catch(() => {});
      }
    });
    vid.addEventListener('waiting', () => {
      if (aud) aud.pause();
    });

    let lastTap = 0;
    vid.addEventListener('click', () => {
      const now = Date.now();
      if (now - lastTap < 280) {
        likeBtn.classList.add('liked');
        burst.classList.add('show');
        setTimeout(() => burst.classList.remove('show'), 550);
      } else {
        if (!soundEnabled) {
          enableSound();
          return;
        }
        if (vid.paused) vid.play();
        else vid.pause();
      }
      lastTap = now;
    });

    likeBtn.addEventListener('click', () => likeBtn.classList.toggle('liked'));
    saveBtn.addEventListener('click', () => {
      saveBtn.classList.toggle('saved');
      pendingCommand = 'SAVE:' + JSON.stringify({
        id: v.id,
        title: v.title,
        creator: v.creator,
        tag: v.tag
      });
    });

    feed.insertBefore(s, sentinel);
    if (before > 0) feed.scrollTop = saved;
    obs.observe(s);
    updateCounterAndFetch();
  };

  window.onBatchFinished = function(n) {
    loader.style.display = 'none';
    requesting = false;
    clearTimeout(requestTimer);
    const t = document.querySelectorAll('.slide').length;
    if (currentCat === 'Saved') {
      sentinelMsg.textContent = t === 0 ? 'No saved reels yet — tap Star on any reel' : `${t} Saved reels`;
      return;
    }
    sentinelMsg.textContent = t === 0 ? 'Tap Load More to retry' : `${t} Shorts ready • Swipe down for more`;
    if (t > 0 && t < 8 && n > 0) {
      setTimeout(() => requestMore(false), 300);
    }
  };

  function switchCat(cat, btn) {
    currentCat = cat;
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    requestMore(true);
  }
</script>
</body>
</html>"""


class AliBossApp(App):
    title = APP_NAME

    def build(self):
        init_storage(self.user_data_dir)
        Clock.schedule_once(self._init_ui, 0.2)
        Clock.schedule_interval(self._tick, 0.25)
        return Widget()

    def _init_ui(self, dt):
        self.attach_webview()

    def _tick(self, dt):
        self.poll_webview()

    @run_on_ui_thread
    def attach_webview(self):
        global WEBVIEW_REF, CALLBACK_REF
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        WebView = autoclass("android.webkit.WebView")
        WebViewClient = autoclass("android.webkit.WebViewClient")
        LayoutParams = autoclass("android.view.ViewGroup$LayoutParams")
        Color = autoclass("android.graphics.Color")

        try:
            WebView.setDataDirectorySuffix("aliboss_feed")
        except Exception:
            pass

        activity = PythonActivity.mActivity
        webview = WebView(activity)
        webview.setBackgroundColor(Color.parseColor("#000000"))
        s = webview.getSettings()
        s.setJavaScriptEnabled(True)
        s.setDomStorageEnabled(True)
        s.setAllowUniversalAccessFromFileURLs(True)
        s.setMediaPlaybackRequiresUserGesture(False)
        webview.setWebViewClient(WebViewClient())

        CALLBACK_REF = JsPollCallback()
        activity.addContentView(webview, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        webview.bringToFront()
        webview.requestFocus()
        WEBVIEW_REF = webview
        webview.loadDataWithBaseURL("file:///android_asset/", APP_SHELL, "text/html", "utf-8", None)

    @run_on_ui_thread
    def poll_webview(self):
        if WEBVIEW_REF is not None and CALLBACK_REF is not None:
            WEBVIEW_REF.evaluateJavascript("window.popPendingCommand()", CALLBACK_REF)


if __name__ == "__main__":
    AliBossApp().run()
