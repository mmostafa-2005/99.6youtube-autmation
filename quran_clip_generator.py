#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Quran short-video generator (v2.2: ظهور كلمة بكلمة + شكل مشغّل صوت)

المتطلبات على GitHub Actions:
    sudo apt-get install -y ffmpeg fonts-hosny-amiri libraqm0 libfribidi0 libharfbuzz0b
    pip install requests pillow

متغيرات بيئة اختيارية:
    RECITER         مفتاح القارئ من القاموس RECITERS (الافتراضي: minshawi)
    SURAH           رقم سورة ثابت (لو مش محدد بيكمل تلقائياً من آخر مقطع ويتنقل للسورة التالية)
    START_SURAH     أول سورة تبدأ بها لو قاعدة البيانات فاضية (الافتراضي: 2)
    FONT_PATH       مسار خط بديل
    PROGRESS_MODE   shared (الافتراضي) | per_reciter
    CHECK_RECITERS  لو = 1: يفحص كل القراء المعرّفين ويطبع النتيجة فقط
    BG_MODE         black (الافتراضي: شاشة سوداء) | video (فيديو طبيعة من Pixabay)
    LINES_PER_CARD  سطر واحد فقط في كل كارت؛ عند امتلائه يختفي ويظهر السطر التالي
    HIGHLIGHT       لو = 1: الكلمة اللي بتتقال دلوقتي تظهر بلون ذهبي (الافتراضي 0)
    YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN   (Secrets) للنشر على يوتيوب
    YT_PRIVACY      public (الافتراضي) | unlisted | private
    TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID   (Secrets) لإرسال الفيديو على تليجرام
    SYNC_LEAD_MS    معايرة التزامن بالـ ms (الافتراضي 0 = الكلمة تظهر عند توقيت الـ API بالظبط). موجب = أبكر، سالب = أتأخر
    STRICT_SYNC     1 (الافتراضي) = لو توقيت الكلمات مش جاي من الـ API يوقف المقطع بدل ما ينشر مقطع غير مضبوط | 0 = يسمح بتوقيت تقديري
    MAX_ESTIMATED_WORDS  أقصى عدد كلمات في الآية الواحدة مسموح استنتاج توقيتها لما الـ API يغلط في ترقيم segments (الافتراضي 6، و0 = بدون سماح)
    FONT_STYLE      kfgqpc (الافتراضي: KFGQPC Uthmanic HAFS) | scheherazade | amiri. أو FONT_PATH لمسار خط تاني
    SHOW_RECITER    1 = يظهر اسم القارئ أعلى الشاشة (الافتراضي 0 = مخفي)
    FADE_FRAMES     مدة fade-in لكل كلمة بالفريمات (الافتراضي 4 ≈ 0.13 ثانية fade-in لكل كلمة، 1 = من غير fade)
"""
import glob
import json
import math
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ----------------------------------------------------------------------------
# الإعدادات
# ----------------------------------------------------------------------------
_ABDULBASIT = ("abdulbaset", "abdulbasit", "abdulbasid", "abdulsamad")
RECITERS = {
    "minshawi": {"ids": [9], "name": "محمد صديق المنشاوي",
                 "expect": [("minshawi", "menshawi", "minshawy"), ("murattal",)]},
    "dussary": {"ids": [97], "name": "ياسر الدوسري",
                "expect": [("dussary", "dosari", "dosary", "dossari")]},
    "abdulbasit": {"ids": list(range(1, 25)), "name": "عبد الباسط عبد الصمد",
                   "expect": [_ABDULBASIT, ("murattal",)]},
    "abdulbasit_mujawwad": {"ids": list(range(1, 25)), "name": "عبد الباسط عبد الصمد (مجوّد)",
                            "expect": [_ABDULBASIT, ("mujawwad", "mujawad")]},
    "alafasy": {"ids": list(range(1, 25)), "name": "مشاري راشد العفاسي",
                "expect": [("afasy", "alafasy", "afassy")]},
    "sudais": {"ids": list(range(1, 25)), "name": "عبد الرحمن السديس",
               "expect": [("sudais", "sudays", "sodais")]},
    "husary": {"ids": list(range(1, 25)), "name": "محمود خليل الحصري",
               "expect": [("husary", "husari", "hussary")],
               "reject": ("muallim", "mujawwad")},
    "shatri": {"ids": list(range(1, 25)), "name": "أبو بكر الشاطري",
               "expect": [("shatri", "shaatree", "shatree")]},
    "rifai": {"ids": list(range(1, 25)), "name": "هاني الرفاعي",
              "expect": [("rifai", "rifaai", "refai")]},
    "shuraym": {"ids": list(range(1, 25)), "name": "سعود الشريم",
                "expect": [("shuraym", "shuraim", "shuraym")]},
}
_RESOLVED = {}   # reciter_key -> id اللي اتأكدنا منه

OUT_DIR = "generated_videos"
TEMP_DIR = "temp_assets"
DB_PATH = "quran_clips.db"
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)

QCOM = "https://api.quran.com/api/v4"
HEADERS = {"User-Agent": "quran-video-generator/2.2"}
ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

W, H = 1080, 1920
FPS = 30
MIN_CLIP_SEC, MAX_CLIP_SEC = 25.0, 65.0
MAX_WORDS_PER_LINE = 4

PROGRESS_MODE = os.environ.get("PROGRESS_MODE", "shared").strip().lower()
BG_MODE = os.environ.get("BG_MODE", "black").strip().lower()
LINES_PER_CARD = 1  # سطر واحد فقط؛ لا تسمح بإظهار سطرين معًا
HIGHLIGHT = os.environ.get("HIGHLIGHT", "0").strip() == "1"
SHOW_RECITER = os.environ.get("SHOW_RECITER", "0").strip() == "1"
FONT_STYLE = os.environ.get("FONT_STYLE", "kfgqpc").strip().lower()   # kfgqpc | scheherazade | amiri
SYNC_LEAD = float(os.environ.get("SYNC_LEAD_MS", "0") or 0) / 1000.0   # موجب = الكلمة تظهر بدري شوية، سالب = متأخر (الافتراضي 0 = بالظبط على توقيت الـ API)
STRICT_SYNC = os.environ.get("STRICT_SYNC", "1").strip() != "0"           # 1 = ارفض أي مقطع توقيت كلماته تقديري
MAX_ESTIMATED_WORDS = max(0, int(os.environ.get("MAX_ESTIMATED_WORDS", "6") or 6))  # أقصى عدد كلمات تُستنتج بين كلمات مؤكدة وتُعتبر مقبولة
FADE_FRAMES = max(1, int(os.environ.get("FADE_FRAMES", "6") or 6))   # مدة الـ fade-in بالفريمات (6 ≈ 0.2 ث) مع حركة طلوع خفيفة
TOP_TAGS = os.environ.get("TOP_TAGS", "").strip()   # هاشتاجات تتكتب جوه الفيديو (الافتراضي فاضي: الهاشتاجات في العنوان بس)
GLOW = os.environ.get("GLOW", "1").strip() != "0"                          # توهج ناعم ورا الكلمات
PUBLISH_YOUTUBE = os.environ.get("PUBLISH_YOUTUBE", "0").strip() == "1"    # الافتراضي: تليجرام فقط

MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024
TELEGRAM_LIMIT_BYTES = 48 * 1024 * 1024

YT_CLIENT_ID = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
YT_CLIENT_SECRET = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
YT_REFRESH_TOKEN = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
YT_PRIVACY = os.environ.get("YT_PRIVACY", "public").strip().lower()      # public | unlisted | private
YT_ENABLED = PUBLISH_YOUTUBE and bool(YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

STOP_MARKS = "\u06d6\u06d7\u06d8\u06d9\u06da\u06db\u06dc"
STANDALONE_MARKS = set(STOP_MARKS)
PHRASE_BREAK_MARKS = set("\u06d7\u06d8\u06da\u06db")

# ألوان واجهة المشغّل
WHITE = (252, 248, 238, 255)   # أبيض دافي (عاجي) أريح للعين على الأسود
GOLD = (255, 215, 90, 255)
GREY = (150, 150, 150, 255)
RING = (85, 85, 85, 255)
BTN_FILL = (22, 22, 22, 255)
BTN_LINE = (55, 55, 55, 255)
BAR_TRACK = (38, 38, 38, 255)
BAR_FILL = (232, 228, 218, 255)


def make_session():
    s = requests.Session()
    retry = Retry(total=5, backoff_factor=1.5,
                  status_forcelist=[429, 500, 502, 503, 504], allowed_methods=["GET"])
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers.update(HEADERS)
    return s


HTTP = make_session()


# ----------------------------------------------------------------------------
# أدوات مساعدة
# ----------------------------------------------------------------------------
_FONT_CACHE = {}


def _find_files(names):
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [os.path.expanduser("~/.local/share/fonts"), "/usr/share/fonts", "/usr/local/share/fonts", os.path.join(here, "fonts"), "fonts"]
    for n in names:
        for root in roots:
            hits = sorted(glob.glob(os.path.join(root, "**", n), recursive=True))
            if hits:
                return hits[0]
    return None


def find_font():
    """خط الآيات: FONT_PATH ثم الخط المختار في FONT_STYLE، وبعدين Amiri كبديل مضمون."""
    if "f" in _FONT_CACHE:
        return _FONT_CACHE["f"]
    env = os.environ.get("FONT_PATH")
    path = env if env and os.path.exists(env) else None
    if not path and FONT_STYLE in ("kfgqpc", "uthmanic"):
        path = _find_files(["KFGQPC-Uthmanic-HAFS.ttf", "*Uthmanic*HAFS*.ttf"])
        if not path:
            print("[!] خط KFGQPC غير موجود؛ تجربة Scheherazade ثم Amiri كبديل.")
    if not path and FONT_STYLE in ("kfgqpc", "uthmanic", "scheherazade"):
        path = _find_files(["ScheherazadeNew-Bold.ttf", "ScheherazadeNew-SemiBold.ttf",
                            "ScheherazadeNew-Medium.ttf", "ScheherazadeNew-Regular.ttf",
                            "Scheherazade*Bold*.ttf", "Scheherazade*.ttf"])
    if not path:
        path = _find_files(["AmiriQuran*.ttf", "Amiri-Regular.ttf", "Amiri*.ttf"])
    if not path:
        raise RuntimeError("لم يتم العثور على خط عربي. ثبّت: sudo apt-get install -y fonts-hosny-amiri fonts-sil-scheherazade")
    print(f"[*] الخط المستخدم: {path}")
    _FONT_CACHE["f"] = path
    return path


def find_ui_font():
    """خط اسم القارئ = نفس خط الآيات."""
    return find_font()


def check_environment():
    problems = []
    if not features.check("raqm"):
        problems.append("Pillow بدون دعم RAQM (الحروف العربية هتطلع مقطّعة). "
                        "ثبّت: sudo apt-get install -y libraqm0 libfribidi0 libharfbuzz0b")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            problems.append(f"{tool} غير مثبت")
    if problems:
        raise RuntimeError("مشاكل في بيئة التشغيل:\n- " + "\n- ".join(problems))


def run(cmd, what):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"فشل {what}:\n{p.stderr[-3000:]}")
    return p


def probe_duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path], "ffprobe").stdout.strip()
    return float(out)


def has_video_stream(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return p.returncode == 0 and "video" in p.stdout


# ----------------------------------------------------------------------------
# 1. قاعدة البيانات (بدون أي تغيير في المنطق)
# ----------------------------------------------------------------------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute('''CREATE TABLE IF NOT EXISTS completed_clips (
                        surah INTEGER, start_ayah INTEGER, end_ayah INTEGER,
                        reciter TEXT, duration REAL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(surah, start_ayah, end_ayah, reciter))''')
    conn.commit()
    return conn


def mark_clip_done(conn, surah, start_ayah, end_ayah, reciter, duration):
    conn.execute("INSERT OR IGNORE INTO completed_clips (surah, start_ayah, end_ayah, reciter, duration) "
                 "VALUES (?, ?, ?, ?, ?)", (surah, start_ayah, end_ayah, reciter, duration))
    conn.commit()


def resume_surah(conn, reciter_key, default):
    """السورة اللي وقفنا عندها: آخر مقطع اتسجل (أي قارئ لو shared، أو القارئ ده لو per_reciter)."""
    if PROGRESS_MODE == "per_reciter":
        row = conn.execute("SELECT surah FROM completed_clips WHERE reciter=? ORDER BY rowid DESC LIMIT 1",
                           (reciter_key,)).fetchone()
    else:
        row = conn.execute("SELECT surah FROM completed_clips ORDER BY rowid DESC LIMIT 1").fetchone()
    return row[0] if row else default


# ----------------------------------------------------------------------------
# 2. جلب النصوص والتوقيتات (بدون تغيير)
# ----------------------------------------------------------------------------
def _norm(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


def url_matches(url, cfg):
    u = _norm(url)
    if any(_norm(x) in u for x in cfg.get("reject", ())):
        return False
    return all(any(_norm(alt) in u for alt in group) for group in cfg["expect"])


def resolve_chapter_audio(reciter_key, surah_num):
    cfg = RECITERS[reciter_key]
    candidates = [_RESOLVED[reciter_key]] if reciter_key in _RESOLVED else cfg["ids"]
    seen = []
    for rid in candidates:
        r = HTTP.get(f"{QCOM}/chapter_recitations/{rid}/{surah_num}",
                     params={"segments": "true"}, timeout=60)
        if r.status_code in (400, 404, 422):
            continue
        r.raise_for_status()
        data = r.json()["audio_file"]
        url = data.get("audio_url", "")
        if url_matches(url, cfg):
            _RESOLVED[reciter_key] = rid
            print(f"[*] {reciter_key}: id={rid} | {url}")
            return rid, data
        seen.append(f"id={rid}: {url}")
    raise RuntimeError(
        f"مفيش ID يطابق القارئ '{reciter_key}' ({cfg['name']}). "
        f"الروابط اللي اتفحصت:\n  " + "\n  ".join(seen[:30]) +
        "\nعدّل expect/ids في RECITERS حسب الاسم الصح في الرابط.")


def parse_timestamps(data):
    timestamps = {}
    for item in data.get("timestamps", []) or []:
        ayah = int(item["verse_key"].split(":")[1])
        timestamps[ayah] = {
            "from": item["timestamp_from"] / 1000.0,
            "to": item["timestamp_to"] / 1000.0,
            "segments": item.get("segments"),
        }
    return timestamps


def _ts_context(timestamps, ayah, span=2):
    rows = []
    for a in range(max(1, ayah - span), ayah + span + 1):
        if a in timestamps:
            t = timestamps[a]
            rows.append(f"آية {a}: من {t['from']:.2f} إلى {t['to']:.2f}")
    return " | ".join(rows)


def validate_timestamps(timestamps, tolerance=0.3):
    prev_end = 0.0
    for ayah in sorted(timestamps):
        t = timestamps[ayah]
        if t["to"] <= t["from"]:
            raise RuntimeError(f"توقيت غير منطقي للآية {ayah}. حواليها: {_ts_context(timestamps, ayah)}")
        if t["from"] < prev_end - tolerance:
            raise RuntimeError(f"توقيت الآية {ayah} بيتداخل مع الآية اللي قبلها "
                               f"(بداية {t['from']:.2f} ث قبل نهاية السابقة {prev_end:.2f} ث). "
                               f"حواليها: {_ts_context(timestamps, ayah)}")
        prev_end = t["to"]


def fetch_surah_data(surah_num, reciter_key):
    r = HTTP.get(f"{QCOM}/chapters/{surah_num}", timeout=60)
    r.raise_for_status()
    surah_name_ar = r.json()["chapter"]["name_arabic"]

    r = HTTP.get(f"{QCOM}/quran/verses/uthmani", params={"chapter_number": surah_num}, timeout=60)
    r.raise_for_status()
    verses_text = {int(v["verse_key"].split(":")[1]): v["text_uthmani"] for v in r.json()["verses"]}

    rid, data = resolve_chapter_audio(reciter_key, surah_num)
    timestamps = parse_timestamps(data)

    missing = [a for a in verses_text if a not in timestamps]
    if not timestamps or missing:
        raise RuntimeError(f"توقيتات الآيات ناقصة لهذا القارئ/السورة (ناقص: {missing[:5]}...)")

    return surah_name_ar, verses_text, timestamps, data["audio_url"], rid


def check_reciters():
    surah_num = int(os.environ.get("CHECK_SURAH", "2") or 2)
    ayah_num = int(os.environ.get("CHECK_AYAH", "256") or 256)
    print(f"[*] فحص توقيت الكلمات للآية {surah_num}:{ayah_num} لكل القراء...")
    r = HTTP.get(f"{QCOM}/quran/verses/uthmani",
                 params={"chapter_number": surah_num}, timeout=60)
    r.raise_for_status()
    verse_text = {
        int(v["verse_key"].split(":")[1]): v["text_uthmani"]
        for v in r.json()["verses"]
    }
    if ayah_num not in verse_text:
        raise RuntimeError(f"الآية {surah_num}:{ayah_num} غير موجودة")

    words = split_words(verse_text[ayah_num])
    print(f"[*] عدد كلمات النص: {len(words)}")
    print("[*] فحص فقط: لا يتم إنشاء فيديو أو نشره أو تعديل قاعدة البيانات.")

    passed = []
    for key, cfg in RECITERS.items():
        try:
            rid, data = resolve_chapter_audio(key, surah_num)
            ts = parse_timestamps(data)
            ayah_ts = ts.get(ayah_num)
            if not ayah_ts:
                raise RuntimeError("توقيت الآية غير موجود")
            starts, exact, note = word_start_times(ayah_ts, words)
            if exact:
                print(f"[PASS] {key} ({cfg['name']}) | id={rid} | "
                      f"كل الكلمات ({len(words)}) لها توقيت API متسلسل")
                passed.append(key)
            else:
                print(f"[FAIL] {key} ({cfg['name']}) | id={rid} | {note}")
        except Exception as e:
            print(f"[FAIL] {key} ({cfg['name']}): {e}")

    if passed:
        print("[✓] القراء الذين اجتازوا الفحص: " + ", ".join(passed))
    else:
        print("[!] لا يوجد قارئ اجتاز فحص التوقيت لهذه الآية.")
        print("[!] لا تغيّر STRICT_SYNC ولا تستخدم توقيتات تقديرية.")
    return 0


# ----------------------------------------------------------------------------
# 3. اختيار المقطع التالي (بدون تغيير)
# ----------------------------------------------------------------------------
def find_next_clip(conn, surah_num, timestamps, reciter_key):
    total = len(timestamps)
    if PROGRESS_MODE == "per_reciter":
        row = conn.execute("SELECT MAX(end_ayah) FROM completed_clips WHERE surah=? AND reciter=?",
                           (surah_num, reciter_key)).fetchone()
    else:
        row = conn.execute("SELECT MAX(end_ayah) FROM completed_clips WHERE surah=?",
                           (surah_num,)).fetchone()
    last_ended = row[0] if row and row[0] is not None else 0
    if last_ended >= total:
        return None

    start = last_ended + 1
    end = start
    while end <= total:
        dur = timestamps[end]["to"] - timestamps[start]["from"]
        if MIN_CLIP_SEC <= dur <= MAX_CLIP_SEC:
            return start, end, dur
        if dur > MAX_CLIP_SEC:
            if start == end:
                return start, end, dur
            return start, end - 1, timestamps[end - 1]["to"] - timestamps[start]["from"]
        end += 1

    return start, total, timestamps[total]["to"] - timestamps[start]["from"]


# ----------------------------------------------------------------------------
# 4. فيديو الخلفية (بيشتغل بس لو BG_MODE=video)
# ----------------------------------------------------------------------------
BAD_TAGS = {"person", "people", "woman", "women", "man", "men", "girl", "boy", "face",
            "child", "children", "couple", "portrait", "model", "family"}

CATEGORIES = [
    ["sunset ocean", "golden hour landscape", "sunrise horizon clouds"],
    ["milky way night sky", "aurora borealis", "river stream nature"],
    ["autumn forest aerial", "clouds blue sky timelapse", "tropical sea aerial"],
    ["green mountains valley", "waterfall nature", "starry night"],
]


def pick_variant(videos):
    options = [v for v in videos.values() if isinstance(v, dict) and v.get("url")]
    if not options:
        return None
    ok = [v for v in options if v.get("size", 0) <= 150 * 1024 * 1024]
    pool = ok or options
    return max(pool, key=lambda v: (v.get("height", 0), -v.get("size", 0)))


def get_pixabay_video():
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        print("[!] PIXABAY_API_KEY غير موجود، سيتم استخدام خلفية بسيطة.")
        return None

    bg_path = os.path.join(TEMP_DIR, "pixabay_bg.mp4")
    tmp_path = bg_path + ".part"
    dl_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}

    queries = random.sample(random.choice(CATEGORIES), 3)
    for query in queries:
        try:
            r = HTTP.get("https://pixabay.com/api/videos/",
                         params={"key": key, "q": query, "per_page": 50, "safesearch": "true",
                                 "min_width": 1920}, timeout=30)
            r.raise_for_status()
            hits = r.json().get("hits", [])
            hits = [h for h in hits
                    if h.get("duration", 0) >= 8
                    and not (set(t.strip() for t in h.get("tags", "").lower().replace(" ", ",").split(","))
                             & BAD_TAGS)]
            if not hits:
                continue
            long_hits = [h for h in hits if h.get("duration", 0) >= 15] or hits
            random.shuffle(long_hits)

            for chosen in long_hits[:3]:
                variant = pick_variant(chosen.get("videos", {}))
                if not variant:
                    continue
                print(f"[*] تحميل خلفية ({query}) بدقة {variant.get('width')}x{variant.get('height')} ...")
                with HTTP.get(variant["url"], headers=dl_headers, stream=True, timeout=120) as s:
                    s.raise_for_status()
                    with open(tmp_path, "wb") as f:
                        for chunk in s.iter_content(chunk_size=1024 * 512):
                            f.write(chunk)
                if os.path.getsize(tmp_path) > 100_000 and has_video_stream(tmp_path):
                    os.replace(tmp_path, bg_path)
                    print(f"[✓] تم تحميل الخلفية ({os.path.getsize(bg_path) / 1024 / 1024:.1f} MB)")
                    return bg_path
        except Exception as e:
            print(f"[!] خطأ أثناء جلب الخلفية ({query}): {e}")
            continue

    print("[!] تعذر جلب خلفية من Pixabay، سيتم استخدام خلفية بسيطة.")
    return None


# ----------------------------------------------------------------------------
# 5. تقسيم النص وتوقيت الكلمات
# ----------------------------------------------------------------------------
_CMAP_CACHE = {}
# تنوين "مفتوح" (Uthmani) بيتحوّل لتنوين عادي، والخطوط اللي مالهاش glyph ليه كانت بترسم دايرة منقّطة
_OPEN_TANWEEN = {"\u08f0": "\u064b", "\u08f1": "\u064c", "\u08f2": "\u064d"}
# علامات الألف/الواو الساكنة (دايرة/مستطيل صغير) - بنشيلها عشان متظهرش كدايرة
_DROP_MARKS = {"\u06df", "\u06e0"}
_KEEP_ANY = set(" \t\n\u200c\u200d\u200e\u200f\u00a0\ufeff")


def _font_cmap():
    if "c" not in _CMAP_CACHE:
        cmap = None
        try:
            from fontTools.ttLib import TTFont
            cmap = set(TTFont(find_font(), lazy=True).getBestCmap().keys())
            if len(cmap) < 100:
                cmap = None
        except Exception as e:
            print(f"[!] تعذر قراءة جدول حروف الخط ({e}); هيتم الاكتفاء بحذف علامات الدوائر المعروفة.")
        _CMAP_CACHE["c"] = cmap
    return _CMAP_CACHE["c"]


def clean_text(text):
    """يشيل أي علامة بيرسمها الخط كدايرة منقّطة (لأنه مالوش glyph ليها) من غير ما يغيّر عدد الكلمات."""
    cmap = _font_cmap()
    out, dropped = [], set()
    for ch in str(text):
        ch = _OPEN_TANWEEN.get(ch, ch)
        if ch in _DROP_MARKS:
            continue
        if cmap is not None and ch not in _KEEP_ANY and ord(ch) not in cmap:
            dropped.add(ch)
            continue
        out.append(ch)
    if dropped and not _CMAP_CACHE.get("logged"):
        _CMAP_CACHE["logged"] = True
        print("[i] علامات الخط مالوش glyph ليها واتشالت: " + " ".join(f"U+{ord(c):04X}" for c in sorted(dropped)))
    return "".join(out)


def split_words(text):
    """يقسم الآية لكلمات، مع حذف العلامات الزخرفية الدائرية فقط."""
    # ۞ (U+06DE) علامة ربع الحزب، و۩ (U+06E9) علامة السجدة؛ لا نعرضهما داخل السطر.
    # التشكيل وعلامات الوقف القرآنية الأخرى تظل كما هي.
    text = clean_text(str(text).replace("\u06de", "").replace("\u06e9", ""))
    words = []
    for tok in text.split():
        if words and all(ch in STANDALONE_MARKS for ch in tok):
            words[-1] = f"{words[-1]} {tok}"
        else:
            words.append(tok)
    return words


def plan_chunks(words, max_w=MAX_WORDS_PER_LINE):
    """يرجع قائمة (بداية, نهاية) لكل سطر: يقطع عند علامات الوقف ثم يوزع الكلمات بالتساوي (≤4)."""
    n = len(words)
    if n == 0:
        return []
    phrases, s = [], 0
    for i, w in enumerate(words):
        if w and w[-1] in PHRASE_BREAK_MARKS and i < n - 1:
            phrases.append([s, i + 1])
            s = i + 1
    phrases.append([s, n])

    merged = []
    for p in phrases:
        if merged and (p[1] - p[0] < 2 or merged[-1][1] - merged[-1][0] < 2):
            merged[-1][1] = p[1]
        else:
            merged.append(p)

    out = []
    for a, b in merged:
        length = b - a
        k = math.ceil(length / max_w)
        base, extra = divmod(length, k)
        pos = a
        for j in range(k):
            size = base + (1 if j < extra else 0)
            out.append((pos, pos + size))
            pos += size
    return out


def _longest_increasing_segments(playback):
    """أطول تسلسل من (word_pos, start) بحيث word_pos يزيد والزمن ما يرجعش لورا.
    بيتجاهل الـ segments الشاذة (زي segment واخد رقم كلمة غلط) ويرجّع {word_pos: start}."""
    m = len(playback)
    if m == 0:
        return {}
    best = [1] * m
    prev = [-1] * m
    for i in range(m):
        for j in range(i):
            if (playback[j][0] < playback[i][0] and playback[j][1] <= playback[i][1]
                    and best[j] + 1 > best[i]):
                best[i], prev[i] = best[j] + 1, j
    i = max(range(m), key=lambda k: best[k])
    chain = []
    while i != -1:
        chain.append(playback[i])
        i = prev[i]
    return {pos: start for pos, start in reversed(chain)}


def _segment_starts(ayah_ts, n):
    """يبني توقيتًا حقيقيًا لكل كلمة مع احترام ترتيب تشغيل الصوت.
    Quran.com يرسل segments بترتيب الصوت؛ عند تكرار القارئ لعبارة قد يتكرر
    word_index أو يرجع للخلف. لذلك نبحث عن تسلسل كامل 1..n داخل القائمة
    بدل ترتيب الفهارس أو أخذ أول ظهور لكل كلمة.
    """
    raw = ayah_ts.get("segments")
    if not raw:
        return None, "الـ API ما رجّعش segments للآية دي"

    a_from, a_to = ayah_ts["from"], ayah_ts["to"]
    candidates = {k: [] for k in range(1, n + 1)}
    playback = []

    try:
        for sg in raw:
            if len(sg) >= 4:
                pos, start_ms, end_ms = int(sg[1]), float(sg[2]), float(sg[3])
            elif len(sg) == 3:
                pos, start_ms, end_ms = int(sg[0]), float(sg[1]), float(sg[2])
            else:
                continue

            # موضع n+1 قد يكون علامة نهاية الآية وليس كلمة منطوقة.
            if not (1 <= pos <= n):
                continue

            start_sec = start_ms / 1000.0
            end_sec = end_ms / 1000.0
            if end_sec <= start_sec:
                continue
            if not (a_from - 0.6 <= start_sec <= a_to + 0.6):
                continue

            playback.append((pos, start_sec))
            candidates[pos].append(start_sec)
    except (ValueError, TypeError, IndexError):
        return None, "شكل segments غير متوقع"

    if not playback:
        return None, "segments فاضية أو خارج مدى الآية"

    # التوقيتات يجب أن تتبع ترتيب التشغيل، لكن word_index نفسه قد يرجع للخلف
    # بسبب تكرار القارئ لعبارة؛ ده سلوك موثق في Quran.com.
    if any(playback[i][1] < playback[i - 1][1] - 0.03
           for i in range(1, len(playback))):
        return None, "ترتيب أزمنة segments نفسها غير متسلسل"

    vals = {}
    cursor = 0
    previous_time = a_from - 0.03
    for word_pos in range(1, n + 1):
        found = None
        while cursor < len(playback):
            pos, start_sec = playback[cursor]
            cursor += 1
            if pos == word_pos and start_sec >= previous_time - 0.03:
                found = start_sec
                break
        if found is None:
            # الـ API أحياناً يغلط في ترقيم segment (مثلاً آية 256 من البقرة: أول segment
            # واخد رقم 9 بدل ما يغطي الكلمات 1-4). بدل ما نفشل، ناخد أطول تسلسل
            # متزايد من الـ segments السليمة، والكلمات الناقصة بس تتوزع بينهم.
            partial = _longest_increasing_segments(playback)
            if len(partial) >= max(2, n // 2):
                return partial, ""
            missing = [str(k) for k in range(word_pos, n + 1)
                       if not any(t >= previous_time - 0.03 for t in candidates[k])]
            detail = ", ".join(missing[:10]) if missing else str(word_pos)
            return None, f"تسلسل الكلمات غير مكتمل؛ أول موضع لم يُعثر عليه: {word_pos} (المفقود: {detail})"
        vals[word_pos] = found
        previous_time = found

    return vals, ""


def word_start_times(ayah_ts, words):
    """يرجّع (توقيت بداية كل كلمة، هل مبني على توقيت حقيقي من الـ API؟، ملاحظة).
    أي كلمة ناقص لها segment تُعلّم كتوقيت تقديري؛ STRICT_SYNC يمنع نشر المقطع."""
    n = len(words)
    a_from, a_to = ayah_ts["from"], ayah_ts["to"]
    vals, reason = _segment_starts(ayah_ts, n)
    if vals is not None:
        starts = [None] * n
        for k, v in vals.items():
            starts[k - 1] = v
        run_max = a_from
        for i in range(n):                            # لا رجوع للخلف
            if starts[i] is not None:
                starts[i] = run_max = max(run_max, starts[i])
        missing = [i + 1 for i in range(n) if starts[i] is None]
        i = 0
        while i < n:
            if starts[i] is None:
                j = i
                while j < n and starts[j] is None:
                    j += 1
                first = i - 1 if i > 0 else 0              # الكلمة اللي بدايتها t0
                t0 = starts[i - 1] if i > 0 else a_from
                t1 = starts[j] if j < n else a_to
                w = [max(1, len(words[x])) for x in range(first, j)]
                tot = float(sum(w))
                for x in range(i, j):
                    starts[x] = t0 + (t1 - t0) * sum(w[:x - first]) / tot
                i = j
            else:
                i += 1
        note = f"{len(missing)} كلمة بتوقيت تقديري بين كلمات مؤكدة: {missing}" if missing else ""
        tolerated = (len(missing) <= MAX_ESTIMATED_WORDS and len(missing) <= 0.4 * n)
        return starts, (len(missing) == 0 or tolerated), note
    weights = [max(1, len(w)) for w in words]
    total, acc, out = sum(weights), 0, []
    for wt in weights:
        out.append(a_from + (a_to - a_from) * acc / total)
        acc += wt
    return out, False, reason


def fetch_api_words(surah, ayah):
    """كلمات الآية بنفس ترقيم Quran.com (نفس ترقيم segments) كبديل لو عدد الكلمات اتلخبط."""
    try:
        r = HTTP.get(f"{QCOM}/verses/by_key/{surah}:{ayah}", timeout=60,
                     params={"words": "true", "word_fields": "text_uthmani"})
        r.raise_for_status()
        ws = [w for w in r.json()["verse"]["words"] if w.get("char_type_name", "word") == "word"]
        ws.sort(key=lambda w: w["position"])
        if [w["position"] for w in ws] != list(range(1, len(ws) + 1)):
            return None
        return [clean_text(w["text_uthmani"]) for w in ws]
    except Exception as e:
        print(f"[!] تعذر جلب كلمات الـ API للآية {surah}:{ayah}: {e}")
        return None


# ----------------------------------------------------------------------------
# 6. واجهة المشغّل (شكل الصورة) + رسم الكلمات كلمة بكلمة
# ----------------------------------------------------------------------------
def load_font(path, size):
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)


def ar_len(font, text):
    return font.getlength(text, direction="rtl", language="ar")


def fit_font_size(font_path, texts, start=96, minimum=44, max_width=W - 230):
    """حجم خط واحد ثابت لكل الفيديو (يمنع تغير الحجم بين الأسطر)."""
    size = start
    while size > minimum:
        font = load_font(font_path, size)
        if all(ar_len(font, t) <= max_width for t in texts):
            break
        size -= 4
    return size


def fit_ui(path, text, size, max_w, minimum=30):
    while size > minimum:
        f = load_font(path, size)
        if ar_len(f, text) <= max_w:
            return f
        size -= 2
    return load_font(path, minimum)


def fmt_time(sec):
    sec = int(max(0, sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def ar_text(d, xy, text, font, fill, anchor="rm", stroke=3):
    d.text(xy, text, font=font, fill=fill, anchor=anchor, direction="rtl", language="ar",
           stroke_width=stroke, stroke_fill=(0, 0, 0, 210))


def find_tag_font():
    """خط الهاشتاجات: لازم يكون فيه # و _ وحروف عربية؛ وإلا نرجع لخط الآيات."""
    if "t" in _FONT_CACHE:
        return _FONT_CACHE["t"]
    chosen = None
    try:
        from fontTools.ttLib import TTFont
        for pat in (["Amiri-Regular.ttf", "Amiri*.ttf"], ["NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic*.ttf"],
                    ["DejaVuSans.ttf"]):
            path = _find_files(pat)
            if not path:
                continue
            cm = TTFont(path, lazy=True).getBestCmap()
            if all(ord(c) in cm for c in "#_ق"):
                chosen = path
                break
    except Exception:
        chosen = None
    _FONT_CACHE["t"] = chosen or find_font()
    return _FONT_CACHE["t"]


def draw_word(img, u, x, y, w, font, size, color, alpha=1.0):
    """يرسم كلمة بحد أسود خفيف وشفافية alpha (للـ fade). الطبقة بحجم الكلمة الفعلي عشان التشكيل ما يتقطعش."""
    sw = 0 if BG_MODE == "black" else 3
    l, t, r, b = font.getbbox(u, anchor="rs", direction="rtl", language="ar", stroke_width=sw)
    pad = 40 if GLOW else 12
    x0, y0 = max(0, int(x + l - pad)), max(0, int(y + t - pad))
    x1, y1 = min(W, int(x + r + pad)), min(H, int(y + b + pad))
    if GLOW and alpha > 0:
        glow = Image.new("RGBA", (x1 - x0, y1 - y0), (255, 215, 130, 0))
        ImageDraw.Draw(glow).text((x - x0, y - y0), u, font=font, fill=(255, 215, 130, int(120 * alpha)),
                                  anchor="rs", direction="rtl", language="ar")
        img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(9)), (x0, y0))
    layer = Image.new("RGBA", (x1 - x0, y1 - y0), color[:3] + (0,))
    ImageDraw.Draw(layer).text((x - x0, y - y0), u, font=font, fill=color[:3] + (int(255 * alpha),),
                               anchor="rs", direction="rtl", language="ar",
                               stroke_width=sw, stroke_fill=(0, 0, 0, int(200 * alpha)))
    img.alpha_composite(layer, (x0, y0))


def make_renderer(font_path, ui_path, size, pages, header_text, reciter_name, full_dur, t_start):
    """يبني الطبقة الثابتة مرة واحدة ويرجّع دالة render(state, sec) -> bytes (RGBA خام)."""
    qfont = load_font(font_path, size)
    line_h = int(size * 1.55)

    base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)

    # الهاشتاجات فوق (قرآن كريم / شاشة سوداء) + خط ذهبي رفيع تحتها
    if TOP_TAGS:
        tag_path = find_tag_font()
        ar_text(d, (W // 2, 250), TOP_TAGS, fit_ui(tag_path, TOP_TAGS, 64, W - 200), (214, 200, 160, 255),
                anchor="mm", stroke=0)
        d.line([(W // 2 - 90, 318), (W // 2 + 90, 318)], fill=(214, 175, 90, 200), width=3)
    if SHOW_RECITER:
        ar_text(d, (W // 2, 390), reciter_name, fit_ui(ui_path, reciter_name, 60, W - 160), (225, 225, 225, 255),
                anchor="mm", stroke=0)

    flats = [[u for line in pg["lines"] for u in line] for pg in pages]

    # التوسيط الرأسي الحقيقي: بنقيس أعلى/أسفل الحروف والتشكيل فعلياً ونوسّط الكتلة على نص الشاشة بالظبط
    top_min, bot_max = 0, 0
    for fl in flats:
        for u in fl:
            _, t, _, bb = qfont.getbbox(u, anchor="rs", direction="rtl", language="ar")
            top_min, bot_max = min(top_min, t), max(bot_max, bb)
    base_y = H / 2 - (top_min + bot_max) / 2

    # تخطيط كلمات كل صفحة (يمين → يسار، كل كلمة بمكان ثابت)
    sp = max(qfont.getlength(" ", direction="rtl", language="ar"), size * 0.25)
    layouts = []
    for pg in pages:
        n = len(pg["lines"])
        lay = []
        for li, line in enumerate(pg["lines"]):
            widths = [ar_len(qfont, u) for u in line]
            total = sum(widths) + sp * (len(widths) - 1)
            x = W / 2 + total / 2
            yb = base_y + (li - (n - 1) / 2) * line_h
            pos = []
            for w in widths:
                pos.append((x, yb, w))
                x -= w + sp
            lay.append(pos)
        layouts.append([xy for line in lay for xy in line])

    def render(state, sec):
        img = base.copy()
        pi, k, lvl = state
        for i, (u, (x, y, w)) in enumerate(list(zip(flats[pi], layouts[pi]))[:k]):
            color = GOLD if (HIGHLIGHT and i == k - 1) else WHITE
            a, dy = 1.0, 0.0
            if i == k - 1 and lvl < FADE_FRAMES:
                p = lvl / FADE_FRAMES
                a = 1 - (1 - p) ** 2                  # ease-out: يظهر بسرعة وبعدين يهدى
                dy = (1 - a) * 18                     # طلوع خفيف من تحت
            draw_word(img, u, x, y + dy, w, qfont, size, color, a)
        return img.tobytes()

    return render


def build_timeline(pages, duration, t_start):
    """يرجّع قائمة مقاطع (بداية, نهاية, (صفحة, عدد الكلمات الظاهرة), ثانية_المشغّل)."""
    events = []
    for pi, pg in enumerate(pages):
        flat = [t for line in pg["starts"] for t in line]
        for k, t in enumerate(flat, start=1):
            events.append((min(max(t, 0.0), duration), pi, k))
    events.sort(key=lambda e: e[0])
    states = [(0.0, (0, 0))] + [(t, (pi, k)) for t, pi, k in events]
    fade_pts = {t + i / FPS for t, _, _ in events for i in range(1, FADE_FRAMES)}

    ticks = []                                # مفيش عداد وقت، فمفيش تقطيع كل ثانية
    bounds = sorted({0.0, duration} | {t for t, _ in states} | {x for x in ticks if 0 < x < duration} | {x for x in fade_pts if 0 < x < duration})
    segs, j, cur, cur_t = [], 0, states[0][1], 0.0
    for a, b in zip(bounds, bounds[1:]):
        while j < len(states) and states[j][0] <= a + 1e-6:
            cur_t, cur = states[j]
            j += 1
        if b - a > 1e-6:
            lvl = FADE_FRAMES if cur[1] == 0 else min(FADE_FRAMES, int((a - cur_t) * FPS + 1e-6) + 1)
            segs.append((a, b, (cur[0], cur[1], lvl), int(t_start + a + 1e-6)))
    return segs


# ----------------------------------------------------------------------------
# 7. بناء الفيديو
# ----------------------------------------------------------------------------
def stream_encode(cmd, frames):
    """يبعت الفريمات الخام لـ ffmpeg عن طريق pipe."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for buf, n in frames:
            for _ in range(n):
                p.stdin.write(buf)
        p.stdin.close()
    except BrokenPipeError:
        pass
    err = p.stderr.read().decode(errors="replace")
    if p.wait() != 0:
        raise RuntimeError(f"فشل ffmpeg:\n{err[-3000:]}")


def encode(cmd_builder, frames_factory, out_file):
    """يجرب أكثر من CRF حتى يدخل الحجم تحت حد تليجرام."""
    for crf in (17, 21, 25):
        stream_encode(cmd_builder(crf), frames_factory())
        size = os.path.getsize(out_file)
        print(f"[*] CRF {crf} → {size / 1024 / 1024:.1f} MB")
        if size <= TELEGRAM_LIMIT_BYTES:
            break
    return os.path.getsize(out_file)


def measure_gain(path, target_lufs=-16.0, peak_db=-1.5):
    """قياس مرة واحدة ثم gain ثابت (بديل loudnorm اللي ممكن يأخر الصوت)."""
    try:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
                            "ebur128=framelog=quiet,volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True)
        loud = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", p.stderr)
        peak = re.findall(r"max_volume:\s+(-?\d+(?:\.\d+)?)\s+dB", p.stderr)
        gain = target_lufs - float(loud[-1])
        if peak:
            gain = min(gain, peak_db - float(peak[-1]))
        return max(-12.0, min(20.0, gain))
    except Exception as e:
        print(f"[!] تعذر قياس مستوى الصوت ({e})، هيتم تركه كما هو.")
        return 0.0


def build_video(surah_num, reciter_key, reciter_name, surah_name, verses_text, timestamps,
                audio_url, start_ayah, end_ayah, bg_video):
    font_path = find_font()
    ui_path = find_ui_font()

    # --- الصوت ---
    full_audio = os.path.join(TEMP_DIR, f"full_{surah_num}_{reciter_key}.mp3")
    if not os.path.exists(full_audio):
        tmp = full_audio + ".part"
        with HTTP.get(audio_url, stream=True, timeout=180) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 512):
                    f.write(chunk)
        os.replace(tmp, full_audio)

    t_start = timestamps[start_ayah]["from"]
    t_end = timestamps[end_ayah]["to"]

    full_dur = probe_duration(full_audio)
    if t_end > full_dur + 0.5:
        raise RuntimeError(f"التوقيت ({t_end:.1f}ث) أطول من ملف الصوت ({full_dur:.1f}ث): "
                           f"الملف مش مطابق لبيانات التوقيت، تم الإيقاف.")

    # قص بدقة إلى WAV (من غير ترميز MP3 اللي بيضيف تأخير)، وبعدين ضبط الصوت بـ volume ثابت من غير أي latency
    raw_audio = os.path.join(TEMP_DIR, "cut_raw.wav")
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", full_audio,
         "-ss", f"{t_start:.3f}", "-to", f"{t_end:.3f}", "-ac", "2", "-ar", "44100",
         "-c:a", "pcm_s16le", raw_audio], "قص الصوت")
    duration = probe_duration(raw_audio)
    gain = measure_gain(raw_audio)
    cut_audio = os.path.join(TEMP_DIR, "cut.wav")
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", raw_audio,
         "-af", f"volume={gain:.2f}dB,afade=t=in:st=0:d=0.15,"
                f"afade=t=out:st={max(0.0, duration - 0.5):.3f}:d=0.5",
         "-c:a", "pcm_s16le", cut_audio], "معالجة الصوت")

    # --- الصفحات: كل صفحة = سطر أو سطرين (≤4 كلمات للسطر) من نفس الآية ---
    pages = []
    estimated = []
    for ayah in range(start_ayah, end_ayah + 1):
        words = split_words(verses_text[ayah])
        if not words:
            continue
        starts, exact, note = word_start_times(timestamps[ayah], words)
        if not exact:
            print(f"[SYNC] آية {ayah}: {note} → جرّب ترقيم كلمات الـ API")
            alt = fetch_api_words(surah_num, ayah)
            if alt and len(alt) != len(words):
                starts2, exact2, note2 = word_start_times(timestamps[ayah], alt)
                if exact2:
                    words, starts, exact, note = alt, starts2, True, note2
                else:
                    note = note2
        if note and exact:
            print(f"[SYNC] آية {ayah}: {note}")
        if not exact:
            print(f"[SYNC] آية {ayah}: فشل ({note}). كلمات النص={len(words)} | "
                  f"segments={str(timestamps[ayah].get('segments'))[:300]}")
            estimated.append(ayah)
        plan = plan_chunks(words)
        num_ar = str(ayah).translate(ARABIC_DIGITS)
        units = list(words)
        if ayah == start_ayah:
            units[0] = f"{num_ar} {units[0]}"   # رقم أول آية في بداية المقطع (من غير دايرة)
        if ayah == end_ayah:
            units[-1] = f"{units[-1]} {num_ar}" # رقم آخر آية في نهاية المقطع (من غير دايرة)
        lines = [(units[a:b], [max(0.0, min(duration, s - t_start - SYNC_LEAD)) for s in starts[a:b]])
                 for a, b in plan]
        for i in range(0, len(lines), LINES_PER_CARD):
            grp = lines[i:i + LINES_PER_CARD]
            pages.append({"lines": [g[0] for g in grp], "starts": [g[1] for g in grp]})

    if not pages:
        raise RuntimeError("لا توجد صفحات لتصديرها")
    if estimated:
        msg = (f"توقيت الكلمات للآيات {estimated} مش جاي من الـ API (تقديري). "
               "القارئ ده غالباً مفيش له توقيت كلمات؛ شغّل CHECK_RECITERS=1 وجرّب قارئ تاني.")
        if STRICT_SYNC:
            raise RuntimeError(msg + " (STRICT_SYNC=1: تم إيقاف المقطع بدل نشره غير مضبوط)")
        print(f"[!] تحذير: {msg}")
    else:
        print(f"[✓] توقيت كل الكلمات حقيقي من الـ API | تقديم العرض بـ {SYNC_LEAD * 1000:.0f} ms")

    size = fit_font_size(font_path, [" ".join(l) for p in pages for l in p["lines"]],
                         start=120 if BG_MODE == "black" else 96, minimum=48, max_width=W - 150)
    n_words = sum(len(l) for p in pages for l in p["lines"])
    print(f"[*] الصفحات: {len(pages)} | الكلمات: {n_words} | حجم الخط: {size}")

    # --- معلومات الواجهة (بتتغير مع كل مقطع) ---
    num_txt = str(surah_num).zfill(2).translate(ARABIC_DIGITS)
    a1 = str(start_ayah).translate(ARABIC_DIGITS)
    a2 = str(end_ayah).translate(ARABIC_DIGITS)
    rng = a1 if start_ayah == end_ayah else f"{a1}-{a2}"
    header_text = f"{num_txt}-{surah_name} {rng}"

    render = make_renderer(font_path, ui_path, size, pages, header_text, reciter_name,
                           full_dur, t_start)
    segs = build_timeline(pages, duration, t_start)

    def frames_factory():
        for a, b, state, sec in segs:
            n = round(b * FPS) - round(a * FPS)
            if n > 0:
                yield render(state, sec), n

    # --- ffmpeg: [0] خلفية | [1] فريمات الواجهة (pipe) | [2] الصوت ---
    if BG_MODE == "video" and bg_video and os.path.exists(bg_video):
        bg_inputs = ["-stream_loop", "-1", "-i", bg_video]
        bg_filter = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,"
                     f"fps={FPS},eq=saturation=1.55:contrast=1.12:brightness=0.02,unsharp=5:5:0.8:5:5:0.0,"
                     "drawbox=x=0:y=0:w=iw:h=ih:t=fill:c=black@0.20,format=yuv420p[bg];")
    else:
        bg_inputs = ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={FPS}:d={duration + 1:.3f}"]
        bg_filter = "[0:v]format=yuv420p[bg];"

    filters = bg_filter + "[bg][1:v]overlay=0:0:eof_action=repeat:format=auto,format=yuv420p[v]"
    out_file = os.path.join(OUT_DIR, f"Surah_{surah_num}_{start_ayah}-{end_ayah}_{reciter_key}.mp4")

    def cmd_builder(crf):
        return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                *bg_inputs,
                "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-framerate", str(FPS), "-i", "-",
                "-i", cut_audio,
                "-filter_complex", filters,
                "-map", "[v]", "-map", "2:a",
                "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                "-maxrate", "9M", "-bufsize", "18M",
                "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(FPS),
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
                "-movflags", "+faststart",
                "-t", f"{duration:.3f}", out_file]

    print("[*] جاري تصدير الفيديو...")
    size_bytes = encode(cmd_builder, frames_factory, out_file)
    if size_bytes > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"حجم الفيديو تجاوز 100 ميجا: {size_bytes / 1024 / 1024:.1f} MB")

    return out_file, duration


def generate_video(conn, surah_num, reciter_key, bg_video=None):
    reciter = RECITERS[reciter_key]
    print(f"[*] جلب بيانات سورة {surah_num} للقارئ {reciter['name']}...")
    surah_name, verses, timestamps, audio_url, rid = fetch_surah_data(surah_num, reciter_key)
    print(f"[*] القارئ id={rid} | مصدر الصوت: {audio_url}")

    clip = find_next_clip(conn, surah_num, timestamps, reciter_key)
    if not clip:
        return None
    start_ayah, end_ayah, est = clip
    validate_timestamps({a: timestamps[a] for a in range(start_ayah, end_ayah + 1)})
    print(f"[+] سورة {surah_name}: الآيات {start_ayah}-{end_ayah} (≈{est:.1f} ث)")

    if BG_MODE == "video" and bg_video is None:
        bg_video = get_pixabay_video()

    out_file, duration = build_video(surah_num, reciter_key, reciter["name"], surah_name, verses,
                                     timestamps, audio_url, start_ayah, end_ayah, bg_video)
    base_title = f"سورة {surah_name} (الآيات {start_ayah}-{end_ayah}) | القارئ {reciter['name']}"
    if BG_MODE == "black":
        tags = ["#قرآن_كريم", "#شاشة_سوداء", "#قرآن", "#shorts", "#blackscreen", "#black_screen",
                "#القرآن_الكريم", "#تلاوة_خاشعة", "#قرآن_بدون_موسيقى"]
    else:
        tags = ["#قرآن_كريم", "#قرآن", "#shorts", "#القرآن_الكريم", "#تلاوة_خاشعة"]
    title = base_title
    for t in tags:                                   # العنوان ≤ 100 حرف
        if len(title) + 1 + len(t) <= 100:
            title += " " + t
    return {"path": out_file, "title": title, "base_title": base_title, "hashtags": " ".join(tags),
            "surah": surah_num, "start": start_ayah, "end": end_ayah, "duration": duration,
            "reciter": reciter["name"]}


# ----------------------------------------------------------------------------
# 8. التسليم: Telegram / GitHub / Make (بدون تغيير)
# ----------------------------------------------------------------------------
def telegram_copy(clip):
    """لو الفيديو أكبر من حد تليجرام بنعمل نسخة مضغوطة له (يوتيوب بياخد النسخة الأصلية)."""
    path = clip["path"]
    if os.path.getsize(path) <= TELEGRAM_LIMIT_BYTES:
        return path
    kbps = int(TELEGRAM_LIMIT_BYTES * 8 * 0.92 / max(1.0, clip["duration"]) / 1000) - 160
    out = path.replace(".mp4", "_tg.mp4")
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", path,
         "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k",
         "-bufsize", f"{2 * kbps}k", "-pix_fmt", "yuv420p", "-c:a", "copy",
         "-movflags", "+faststart", out], "ضغط نسخة تليجرام")
    print(f"[*] نسخة تليجرام: {os.path.getsize(out) / 1024 / 1024:.1f} MB")
    return out


def send_to_telegram(clip, extra=""):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[!] بيانات Telegram غير مكتملة، تم التخطي.")
        return False
    try:
        path = telegram_copy(clip)
        if os.path.getsize(path) > 50 * 1024 * 1024:
            print("[!] الفيديو أكبر من 50MB (حد تليجرام للبوتات)، تم التخطي.")
            return False
        caption = (clip["base_title"] + "\n" + clip["hashtags"] + (f"\n{extra}" if extra else ""))[:1024]
        with open(path, "rb") as f:
            res = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo",
                data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption,
                      "supports_streaming": "true", "width": W, "height": H,
                      "duration": int(clip["duration"])},
                files={"video": f}, timeout=600)
        if res.status_code == 200:
            print("[✓] تم الإرسال إلى تليجرام")
            return True
        print(f"[!] فشل تليجرام: {res.status_code} - {res.text[:300]}")
    except Exception as e:
        print(f"[!] خطأ تليجرام: {e}")
    return False


YT_HINTS = {
    "invalid_grant": "الـ REFRESH_TOKEN منتهي أو غلط. لو الـ OAuth consent screen على Testing الـ token بيموت بعد 7 أيام: خليه In production وهات token جديد.",
    "invalid_client": "YOUTUBE_CLIENT_ID أو YOUTUBE_CLIENT_SECRET غلط (أو مش من نفس المشروع اللي طلع منه الـ token).",
    "accessNotConfigured": "YouTube Data API v3 مش مفعّل في مشروع Google Cloud.",
    "quotaExceeded": "خلصت حصة اليوم (10,000 وحدة، والرفع = 1600). استنى لبكرة (منتصف الليل بتوقيت المحيط الهادي).",
    "uploadLimitExceeded": "القناة وصلت حد الرفع اليومي بتاع يوتيوب.",
    "insufficientPermissions": "الـ token اتاخد من غير scope الرفع. اطلب scope: https://www.googleapis.com/auth/youtube.upload",
    "forbidden": "الحساب/القناة مش مسموح له بالرفع بالـ token ده. اتأكد إنك اخترت القناة الصح وقت تسجيل الدخول.",
    "youtubeSignupRequired": "الحساب ملوش قناة يوتيوب. اعمل قناة الأول.",
    "unauthorized_client": "الـ client ده مش مسموح له بالـ scope أو نوعه غلط (استخدم Desktop app).",
}


def yt_hint(text):
    for k, v in YT_HINTS.items():
        if k in text:
            return f" ← {v}"
    return ""


def youtube_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", timeout=60, data={
        "client_id": YT_CLIENT_ID, "client_secret": YT_CLIENT_SECRET,
        "refresh_token": YT_REFRESH_TOKEN, "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise RuntimeError(f"فشل تسجيل الدخول ليوتيوب ({r.status_code}): {r.text[:400]}{yt_hint(r.text)}")
    return r.json()["access_token"]


def upload_to_youtube(clip, attempts=3):
    """ينشر الفيديو على يوتيوب (Shorts) ويرجّع الرابط."""
    path = clip["path"]
    size = os.path.getsize(path)
    meta = {
        "snippet": {
            "title": clip["title"][:100],
            "description": (clip["base_title"] + "\n\n" + clip["hashtags"])[:4900],
            "tags": ["قرآن", "القرآن الكريم", "تلاوة", "shorts", "شاشة سوداء", "black screen",
                     "blackscreen", "quran", clip.get("reciter", "")],
            "categoryId": "22",
            "defaultLanguage": "ar",
        },
        "status": {"privacyStatus": YT_PRIVACY, "selfDeclaredMadeForKids": False},
    }
    last_err = None
    for attempt in range(1, attempts + 1):
        try:
            token = youtube_access_token()
            init = requests.post(
                "https://www.googleapis.com/upload/youtube/v3/videos",
                params={"uploadType": "resumable", "part": "snippet,status"},
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json; charset=UTF-8",
                         "X-Upload-Content-Length": str(size),
                         "X-Upload-Content-Type": "video/mp4"},
                data=json.dumps(meta, ensure_ascii=False).encode("utf-8"), timeout=60)
            if init.status_code != 200:
                raise RuntimeError(f"بدء الرفع فشل ({init.status_code}): {init.text[:400]}{yt_hint(init.text)}")
            with open(path, "rb") as f:
                up = requests.put(init.headers["Location"], data=f, timeout=1800,
                                  headers={"Content-Type": "video/mp4", "Content-Length": str(size)})
            if up.status_code not in (200, 201):
                raise RuntimeError(f"الرفع فشل ({up.status_code}): {up.text[:400]}{yt_hint(up.text)}")
            res = up.json()
            vid = res["id"]
            url = f"https://youtube.com/shorts/{vid}"
            actual = (res.get("status") or {}).get("privacyStatus", YT_PRIVACY)
            print(f"[✓] تم رفع الفيديو على يوتيوب (الخصوصية الفعلية: {actual}): {url}")
            if actual != YT_PRIVACY:
                print(f"[!] تنبيه: طلبنا {YT_PRIVACY} بس يوتيوب خلّاه {actual}. ده بيحصل لمشاريع Google "
                      "اللي لسه ما عدّتش مراجعة YouTube API Audit، وبيتحل بالمراجعة مش بالكود.")
            return url
        except Exception as e:
            last_err = e
            print(f"[!] محاولة {attempt}/{attempts} فشلت: {e}")
            if any(k in str(e) for k in ("invalid_grant", "invalid_client", "accessNotConfigured",
                                         "quotaExceeded", "uploadLimitExceeded", "insufficientPermissions",
                                         "youtubeSignupRequired", "unauthorized_client")):
                break
            time.sleep(10 * attempt)
    raise RuntimeError(f"فشل النشر على يوتيوب: {last_err}")


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def main():
    if os.environ.get("CHECK_RECITERS") == "1":
        return check_reciters()

    check_environment()
    if PROGRESS_MODE not in ("shared", "per_reciter"):
        raise SystemExit(f"PROGRESS_MODE غير معروف: {PROGRESS_MODE} (المتاح: shared / per_reciter)")
    if BG_MODE not in ("black", "video"):
        raise SystemExit(f"BG_MODE غير معروف: {BG_MODE} (المتاح: black / video)")
    reciter_key = os.environ.get("RECITER", "minshawi")
    if reciter_key not in RECITERS:
        raise SystemExit(f"RECITER غير معروف: {reciter_key}. المتاح: {', '.join(RECITERS)}")

    conn = init_db()
    fixed = (os.environ.get("SURAH") or "").strip()
    if fixed:
        surahs = [int(fixed)]
        print(f"[i] سورة ثابتة: {fixed}")
    else:
        first = resume_surah(conn, reciter_key, int(os.environ.get("START_SURAH", "2")))
        surahs = list(range(first, 115))
        print(f"[i] وضع التقدم: {PROGRESS_MODE} | هنكمل من سورة {first}")

    clip = None
    for s in surahs:
        clip = generate_video(conn, s, reciter_key)
        if clip:
            break
        print(f"[i] سورة {s} خلصت لهذا القارئ، ننتقل للتالية...")
    if not clip:
        print("[!] لا توجد مقاطع جديدة.")
        return 0

    yt_url, yt_note = None, ""
    if YT_ENABLED:                       # بيشتغل بس لو PUBLISH_YOUTUBE=1
        try:
            yt_url = upload_to_youtube(clip)
        except Exception as e:
            print(f"[!] {e}")
            yt_note = ("⚠️ لم يتم النشر على يوتيوب: " + str(e).replace("فشل النشر على يوتيوب: ", ""))[:450]
    else:
        print("[i] النشر على يوتيوب متوقف (تليجرام فقط).")

    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[!] TELEGRAM_BOT_TOKEN أو TELEGRAM_CHAT_ID ناقص في الـ Secrets.")
    tg_ok = send_to_telegram(clip, extra=yt_url or yt_note)

    if yt_url or tg_ok:
        mark_clip_done(conn, clip["surah"], clip["start"], clip["end"], reciter_key, clip["duration"])
        print("[✓] تم تسجيل المقطع كمنتهٍ.")
        return 0
    print("[!] الإرسال فشل، لن يتم تسجيل المقطع (سيُعاد المحاولة في التشغيل القادم).")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
