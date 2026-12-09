#!/usr/bin/env python3
"""실검순 순위 수집기.

GitHub Actions 가 15분마다 이 파일을 실행해요.
공식으로 공개된 데이터만 읽어서 docs/data/<탭>.json 으로 저장하고,
앱은 그 JSON 파일만 읽어 가요. (개인정보는 다루지 않아요)

필요한 비밀값(GitHub → Settings → Secrets and variables → Actions):
  YT_API_KEY  : 유튜브 Data API 키 (없으면 동영상·유튜브 뮤직 칸은 건너뜀)
  KOBIS_KEY   : 영화진흥위원회 오픈API 키 (없으면 영화 탭은 건너뜀)
  ALADIN_KEY  : 알라딘 TTB 키 (없으면 책 탭은 건너뜀)
  KOPIS_KEY   : 공연예술통합전산망(KOPIS) 서비스키 (없으면 공연 탭은 건너뜀)
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "data")
STATE_FILE = os.path.join(ROOT, "state", "state.json")
KST = dt.timezone(dt.timedelta(hours=9))
FIXTURES = os.environ.get("FIXTURE_DIR")           # 테스트할 때만 사용
NOW = dt.datetime.now(KST)
if os.environ.get("FAKE_NOW"):
    NOW = dt.datetime.fromisoformat(os.environ["FAKE_NOW"])
REPO = os.environ.get("GITHUB_REPOSITORY", "silgeomsun-data")
UA = "SilgeomsunCollector/1.0 (+https://github.com/%s)" % REPO
MAX = 50


def L(ko, en, zh, ja):
    return {"ko": ko, "en": en, "zh": zh, "ja": ja}


# ───────────────────────── 받기 ─────────────────────────
def fetch(url, name):
    """url 을 받아 문자열로 돌려줘요. 테스트 때는 FIXTURE_DIR/<name> 파일을 읽어요."""
    if FIXTURES:
        p = os.path.join(FIXTURES, name)
        if not os.path.exists(p):
            raise IOError("fixture missing: " + name)
        with open(p, encoding="utf-8") as f:
            return f.read()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # 잠깐 실패하면 다시 시도
            last = e
            time.sleep(2 + attempt * 3)
    raise last


def clean(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    s = s.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", s).strip()


def rfc822(s):
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).astimezone(KST).isoformat(timespec="minutes")
    except Exception:
        return None


def num(n):
    try:
        return "{:,}".format(int(n))
    except Exception:
        return str(n)


# ───────────────────────── 해석 ─────────────────────────
HT = "{https://trends.google.com/trending/rss}"


def parse_trends(xml_text):
    """구글 트렌드 '실시간 인기' RSS → 항목 목록"""
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter("item"):
        title = clean(it.findtext("title"))
        if not title:
            continue
        # 네임스페이스 주소가 바뀌어도 동작하도록 태그 끝 이름으로 찾아요
        def find(el, tag):
            for c in el:
                if c.tag.split("}")[-1] == tag:
                    return c
            return None
        traffic = find(it, "approx_traffic")
        pic = find(it, "picture")
        news = []
        for c in it:
            if c.tag.split("}")[-1] == "news_item":
                nt = find(c, "news_item_title")
                nu = find(c, "news_item_url")
                ns = find(c, "news_item_source")
                if nt is not None and nu is not None and (nu.text or "").startswith("http"):
                    news.append({"t": clean(nt.text), "u": nu.text.strip(), "s": clean(ns.text if ns is not None else "")})
        x = {"t": title, "q": title}
        if traffic is not None and traffic.text:
            x["s"] = "🔍 " + traffic.text.strip()
        if pic is not None and (pic.text or "").startswith("http"):
            x["img"] = pic.text.strip()
        if news:
            x["news"] = news[:3]
        at = rfc822(it.findtext("pubDate") or "")
        if at:
            x["at"] = at
        items.append(x)
    return items


def parse_gnews(xml_text):
    """구글 뉴스 RSS → 항목 목록 (제목 끝의 ' - 언론사' 는 따로 떼어요)"""
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter("item"):
        title = clean(it.findtext("title"))
        src = clean(it.findtext("source") or "")
        if src and title.endswith(" - " + src):
            title = title[: -len(" - " + src)].strip()
        link = (it.findtext("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        x = {"t": title, "u": link, "q": title}
        if src:
            x["s"] = src
        at = rfc822(it.findtext("pubDate") or "")
        if at:
            x["at"] = at
        items.append(x)
    return items


def parse_youtube(json_text):
    j = json.loads(json_text)
    items = []
    for v in j.get("items", []):
        sn = v.get("snippet", {})
        st = v.get("statistics", {})
        vid = v.get("id")
        if not vid or not sn.get("title"):
            continue
        th = sn.get("thumbnails", {})
        img = (th.get("medium") or th.get("high") or th.get("default") or {}).get("url")
        x = {"t": clean(sn["title"]), "u": "https://www.youtube.com/watch?v=" + vid, "q": clean(sn["title"])}
        sub = sn.get("channelTitle", "")
        if st.get("viewCount"):
            sub += " · ▶ " + num(st["viewCount"])
        x["s"] = sub.strip(" ·")
        if img:
            x["img"] = img
        if sn.get("publishedAt"):
            x["at"] = sn["publishedAt"]
        items.append(x)
    return items


def parse_youtube_search(json_text):
    """search.list 결과 (조회수 없음)"""
    j = json.loads(json_text)
    items = []
    for v in j.get("items", []):
        vid = (v.get("id") or {}).get("videoId")
        sn = v.get("snippet", {})
        if not vid or not sn.get("title"):
            continue
        th = sn.get("thumbnails", {})
        img = (th.get("medium") or th.get("high") or th.get("default") or {}).get("url")
        x = {"t": clean(sn["title"]), "u": "https://www.youtube.com/watch?v=" + vid, "q": clean(sn["title"]),
             "s": sn.get("channelTitle", "")}
        if img:
            x["img"] = img
        if sn.get("publishedAt"):
            x["at"] = sn["publishedAt"]
        items.append(x)
    return items


def parse_apple(json_text):
    j = json.loads(json_text)
    items = []
    for r in j.get("feed", {}).get("results", []):
        if not r.get("name"):
            continue
        x = {"t": r["name"], "s": r.get("artistName", ""), "q": (r.get("artistName", "") + " " + r["name"]).strip()}
        if r.get("url"):
            x["u"] = r["url"]
        if r.get("artworkUrl100"):
            x["img"] = r["artworkUrl100"]
        items.append(x)
    return items


def parse_kobis_daily(json_text):
    j = json.loads(json_text)
    items = []
    for m in j.get("boxOfficeResult", {}).get("dailyBoxOfficeList", []) + j.get("boxOfficeResult", {}).get("weeklyBoxOfficeList", []):
        x = {"t": m.get("movieNm", ""), "q": m.get("movieNm", "") + " 영화",
             "s": "🎟 " + num(m.get("audiCnt", 0)) + " · Σ " + num(m.get("audiAcc", 0))}
        # 영화진흥위원회가 직접 주는 순위 변동을 그대로 써요
        if m.get("rankOldAndNew") == "NEW":
            x["ch"] = "new"
        else:
            try:
                d = int(m.get("rankInten", "0"))
                x["ch"], x["d"] = ("up", d) if d > 0 else (("down", -d) if d < 0 else ("same", 0))
            except ValueError:
                pass
        if x["t"]:
            items.append(x)
    return items


SKIP_WIKI = re.compile(r"^(대문|특수:|위키백과:|파일:|분류:|틀:|포털:|도움말:|사용자:|-$|Main_Page)")


def parse_wiki(json_text):
    j = json.loads(json_text)
    arts = j.get("items", [{}])[0].get("articles", [])
    items = []
    for a in arts:
        name = a.get("article", "")
        if not name or SKIP_WIKI.match(name):
            continue
        title = name.replace("_", " ")
        items.append({"t": title, "q": title, "s": "👁 " + num(a.get("views", 0)),
                      "u": "https://ko.m.wikipedia.org/wiki/" + urllib.parse.quote(name)})
    return items


def parse_aladin(text):
    text = text.strip().rstrip(";")
    j = json.loads(text)
    if j.get("errorCode"):
        raise RuntimeError("aladin error %s" % j.get("errorMessage", j.get("errorCode")))
    items = []
    for b in j.get("item", []):
        if not b.get("title"):
            continue
        author = re.sub(r"\s*\([^)]*\)", "", b.get("author", "")).strip(" ,")
        if len(author) > 24:
            author = author[:22] + "…"
        x = {"t": clean(b["title"]), "q": clean(b["title"]).split(" - ")[0],
             "s": " · ".join([v for v in [author, b.get("publisher", "")] if v])}
        if b.get("link"):
            x["u"] = b["link"].replace("&amp;", "&").replace("http://", "https://")
        if b.get("cover"):
            x["img"] = b["cover"].replace("http://", "https://")
        items.append(x)
    return items


def parse_kopis(xml_text):
    root = ET.fromstring(xml_text)
    items = []
    for b in root.iter():
        if b.tag.split("}")[-1] != "boxof":
            continue
        f = {c.tag.split("}")[-1]: (c.text or "").strip() for c in b}
        name = clean(f.get("prfnm", ""))
        if not name:
            continue
        x = {"t": name, "q": name, "s": " · ".join([v for v in [f.get("prfplcnm", ""), f.get("prfpd", "")] if v])}
        if f.get("poster", "").startswith(("http", "/")):
            p = f["poster"]
            if p.startswith("/"):
                p = "https://www.kopis.or.kr" + p
            x["img"] = p.replace("http://", "https://")
        try:
            x["_r"] = int(f.get("rnum", "0"))
        except ValueError:
            x["_r"] = 999
        items.append(x)
    items.sort(key=lambda x: x.pop("_r"))
    return items


FOOD_WORDS = ["맛집", "레시피", "메뉴", "신메뉴", "음식", "요리", "먹방", "디저트", "케이크", "빵", "베이커리", "카페",
              "커피", "라면", "치킨", "피자", "버거", "햄버거", "떡볶이", "김밥", "초밥", "스시", "마라", "탕후루",
              "두쫀쿠", "쿠키", "아이스크림", "과자", "편의점", "도시락", "뷔페", "고기", "삼겹살", "국밥", "냉면",
              "짜장", "짬뽕", "만두", "와인", "맥주", "소주", "막걸리", "샌드위치", "도넛", "마카롱", "밀키트",
              "스타벅스", "맥도날드", "버거킹", "롯데리아", "BBQ", "bhc", "교촌", "배달", "오마카세", "흑백요리사", "셰프"]


def is_food(item):
    # 검색어 자체에 음식 낱말이 있을 때만 (관련 기사까지 보면 엉뚱한 검색어가 섞여요)
    text = item.get("t", "").lower()
    return any(w.lower() in text for w in FOOD_WORDS)


def traffic_num(item):
    """'🔍 20,000+' / '2만+' / '5K+' → 숫자"""
    s = (item.get("s") or "").replace(",", "")
    m = re.search(r"([\d.]+)\s*(만|천|K|k|M)?", s)
    if not m:
        return 0
    n = float(m.group(1))
    return int(n * {"만": 10000, "천": 1000, "K": 1000, "k": 1000, "M": 1000000}.get(m.group(2), 1))


# ───────────────────────── 순위 변동 ─────────────────────────
def key(x):
    return re.sub(r"\s+", "", (x.get("q") or x.get("t") or "").lower())[:80]


def apply_changes(tab, sec_id, items, prev_items, state):
    """직전 순위와 비교해 ▲▼ NEW 를 붙이고, 처음 들어온 시각(since)을 기록해요."""
    prev = {key(x): i for i, x in enumerate(prev_items or [])}
    seen = state.setdefault("since", {}).setdefault(tab + "/" + sec_id, {})
    now = NOW.isoformat(timespec="minutes")
    keep = {}
    for i, x in enumerate(items):
        k = key(x)
        if "ch" not in x:
            if not prev_items:
                x["ch"] = "same"
            elif k not in prev:
                x["ch"] = "new"
            else:
                d = prev[k] - i
                x["ch"], x["d"] = ("up", d) if d > 0 else (("down", -d) if d < 0 else ("same", 0))
            if x.get("d") == 0:
                x.pop("d", None)
        keep[k] = seen.get(k, now)
        x["since"] = keep[k]
    state["since"][tab + "/" + sec_id] = keep
    return items


# ───────────────────────── 탭 정의 ─────────────────────────
YT = "https://www.googleapis.com/youtube/v3/"


def yt_popular(cat=None):
    key_ = os.environ.get("YT_API_KEY")
    if not key_ and not FIXTURES:
        raise RuntimeError("no YT_API_KEY")
    q = {"part": "snippet,statistics", "chart": "mostPopular", "regionCode": "KR", "maxResults": "50", "hl": "ko", "key": key_ or "x"}
    if cat:
        q["videoCategoryId"] = cat
    return parse_youtube(fetch(YT + "videos?" + urllib.parse.urlencode(q), "yt_%s.json" % (cat or "all")))


def gnews(path, name):
    base = "https://news.google.com/rss" + path
    sep = "&" if "?" in base else "?"
    return parse_gnews(fetch(base + sep + "hl=ko&gl=KR&ceid=KR:ko", name))


def build_trend(ctx):
    return [
        lambda: {"id": "now", "name": L("지금", "Now", "现在", "今"), "items": trend_items(ctx)},
        # 구글 트렌드는 한 번에 10개 정도만 줘서, 최근 24시간에 떴던 검색어를 검색량 순으로 모아 보여 줘요
        lambda: {"id": "day", "name": L("오늘 24시간", "Last 24h", "近24小时", "24時間"), "items": trend_day(ctx), "nochange": True},
    ]


def trend_day(ctx):
    hist = ctx["state"].get("trend_hist", {})
    cutoff = (NOW - dt.timedelta(hours=24)).isoformat(timespec="minutes")
    rows = [h for h in hist.values() if h["last"] >= cutoff]
    rows.sort(key=lambda h: (traffic_num(h["item"]), h["last"]), reverse=True)
    out = []
    for h in rows[:MAX]:
        x = dict(h["item"])
        x.pop("ch", None); x.pop("d", None); x.pop("since", None)
        out.append(x)
    return out


def trend_items(ctx):
    items = parse_trends(fetch("https://trends.google.com/trending/rss?geo=KR", "trends.xml"))
    # 음식 탭에서 쓰려고 최근 48시간 검색어를 모아 둬요
    hist = ctx["state"].setdefault("trend_hist", {})
    now = NOW.isoformat(timespec="minutes")
    for x in items:
        k = key(x)
        h = hist.get(k, {"first": now})
        h.update({"item": x, "last": now})
        hist[k] = h
    cutoff = (NOW - dt.timedelta(hours=48)).isoformat(timespec="minutes")
    for k in list(hist):
        if hist[k]["last"] < cutoff:
            del hist[k]
    return items


NEWS_TOPICS = [
    ("top", "", L("주요", "Top", "要闻", "主要")),
    ("nation", "/headlines/section/topic/NATION", L("대한민국", "Korea", "韩国", "韓国")),
    ("world", "/headlines/section/topic/WORLD", L("세계", "World", "国际", "世界")),
    ("business", "/headlines/section/topic/BUSINESS", L("경제", "Business", "财经", "経済")),
    ("tech", "/headlines/section/topic/TECHNOLOGY", L("과학/기술", "Tech", "科技", "テック")),
    ("ent", "/headlines/section/topic/ENTERTAINMENT", L("연예", "Entertainment", "娱乐", "エンタメ")),
    ("sports", "/headlines/section/topic/SPORTS", L("스포츠", "Sports", "体育", "スポーツ")),
    ("health", "/headlines/section/topic/HEALTH", L("건강", "Health", "健康", "健康")),
]


def build_news(ctx):
    secs = []
    for sid, path, name in NEWS_TOPICS:
        secs.append(lambda sid=sid, path=path, name=name: {"id": sid, "name": name, "items": gnews(path, "news_%s.xml" % sid)})
    return secs


VIDEO_CATS = [
    ("all", None, L("전체", "All", "全部", "すべて")),
    ("ent", "24", L("엔터", "Entertainment", "娱乐", "エンタメ")),
    ("game", "20", L("게임", "Gaming", "游戏", "ゲーム")),
    ("sports", "17", L("스포츠", "Sports", "体育", "スポーツ")),
    ("comedy", "23", L("코미디", "Comedy", "喜剧", "お笑い")),
    ("news", "25", L("뉴스", "News", "新闻", "ニュース")),
]


def build_video(ctx):
    return [lambda sid=sid, cat=cat, name=name: {"id": sid, "name": name, "items": yt_popular(cat)} for sid, cat, name in VIDEO_CATS]


HANGUL = re.compile(r"[\uac00-\ud7a3]")


def build_shorts(ctx):
    def run():
        key_ = os.environ.get("YT_API_KEY")
        if not key_ and not FIXTURES:
            raise RuntimeError("no YT_API_KEY")
        after = (NOW - dt.timedelta(days=2)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = {"part": "snippet", "type": "video", "videoDuration": "short", "regionCode": "KR", "relevanceLanguage": "ko",
             "order": "viewCount", "publishedAfter": after, "maxResults": "50", "key": key_ or "x"}
        # 검색 두 번(최대 100개) → 제목에 한글이 있는 영상만 골라요 (외국 영상이 많이 섞여서)
        found, token = [], None
        for page in (1, 2):
            if token:
                q["pageToken"] = token
            try:
                text = fetch(YT + "search?" + urllib.parse.urlencode(q), "yt_shorts_search.json" if page == 1 else "yt_shorts_search2.json")
            except Exception:
                if page == 1:
                    raise
                break
            found += parse_youtube_search(text)
            token = json.loads(text).get("nextPageToken")
            if not token:
                break
        ko = [x for x in found if HANGUL.search(x["t"])]
        if len(ko) < 10:        # 한국어 영상이 너무 적으면 나머지도 뒤에 붙여요
            ko += [x for x in found if not HANGUL.search(x["t"])]
        ids = []
        for x in ko:
            vid = x["u"].split("v=")[-1]
            if vid not in ids:
                ids.append(vid)
        ids = ids[:100]
        if not ids:
            return []
        # 조회수를 붙이려고 한 번 더 물어봐요 (50개씩, 1단위)
        items = []
        for i in range(0, len(ids), 50):
            q2 = {"part": "snippet,statistics", "id": ",".join(ids[i:i + 50]), "maxResults": "50", "key": key_ or "x"}
            items += parse_youtube(fetch(YT + "videos?" + urllib.parse.urlencode(q2), "yt_shorts_videos.json" if i == 0 else "yt_shorts_videos2.json"))
        seen = set()
        uniq = []
        for x in items:
            if x["u"] in seen:
                continue
            seen.add(x["u"])
            x["u"] = x["u"].replace("watch?v=", "shorts/")
            uniq.append(x)

        def views(x):
            m = re.search(r"▶ ([\d,]+)", x.get("s", ""))
            return int(m.group(1).replace(",", "")) if m else 0
        uniq.sort(key=lambda x: (1 if HANGUL.search(x["t"]) else 0, views(x)), reverse=True)
        return uniq[:MAX]
    return [lambda: {"id": "now", "name": L("최근 2일 짧은 영상", "Short videos, last 2 days", "近2天短视频", "直近2日のショート動画"),
                     "source": L("YouTube Data API (한국어 제목, 4분 이하 영상, 조회수 순)", "YouTube Data API (Korean titles, under 4 min, by views)", "YouTube Data API（韩语标题，4分钟以下，按播放量）", "YouTube Data API（韓国語タイトル・4分以下・再生回数順）"),
                     "items": run(), "every_h": 2}]


def aladin(qtype):
    key_ = os.environ.get("ALADIN_KEY")
    if not key_ and not FIXTURES:
        raise RuntimeError("no ALADIN_KEY")
    q = {"ttbkey": key_ or "x", "QueryType": qtype, "MaxResults": "50", "start": "1", "SearchTarget": "Book",
         "output": "js", "Version": "20131101", "Cover": "Mid"}
    return parse_aladin(fetch("https://www.aladin.co.kr/ttb/api/ItemList.aspx?" + urllib.parse.urlencode(q), "aladin_%s.json" % qtype))


def build_book(ctx):
    return [
        lambda: {"id": "best", "name": L("베스트셀러", "Bestsellers", "畅销书", "ベストセラー"), "items": aladin("Bestseller")},
        lambda: {"id": "new", "name": L("주목할 신간", "Notable new", "新书推荐", "注目の新刊"), "items": aladin("ItemNewSpecial")},
    ]


SHOW_CATS = [
    ("all", "", L("전체", "All", "全部", "すべて")),
    ("musical", "GGGA", L("뮤지컬", "Musicals", "音乐剧", "ミュージカル")),
    ("play", "AAAA", L("연극", "Plays", "话剧", "演劇")),
    ("concert", "CCCD", L("콘서트", "Concerts", "演唱会", "コンサート")),
    ("classic", "CCCA", L("클래식", "Classical", "古典音乐", "クラシック")),
]


def kopis(cat):
    key_ = os.environ.get("KOPIS_KEY")
    if not key_ and not FIXTURES:
        raise RuntimeError("no KOPIS_KEY")
    end = NOW - dt.timedelta(days=1)
    start = end - dt.timedelta(days=6)
    # 안내서 버전에 따라 이름이 달라서 두 방식을 함께 보내요 (모르는 값은 무시돼요)
    q = {"service": key_ or "x", "stdate": start.strftime("%Y%m%d"), "eddate": end.strftime("%Y%m%d"),
         "ststype": "week", "date": end.strftime("%Y%m%d")}
    if cat:
        q["catecode"] = cat
    items = parse_kopis(fetch("https://www.kopis.or.kr/openApi/restful/boxoffice?" + urllib.parse.urlencode(q), "kopis_%s.xml" % (cat or "all")))
    if not items:
        raise RuntimeError("kopis empty")
    return items


def build_show(ctx):
    return [lambda sid=sid, cat=cat, name=name: {"id": sid, "name": name, "items": kopis(cat)} for sid, cat, name in SHOW_CATS]


def build_music(ctx):
    return [
        lambda: {"id": "apple", "name": L("애플 뮤직", "Apple Music", "Apple Music", "Apple Music"),
                 "source": L("Apple Music 한국 많이 재생된 곡", "Apple Music Korea most played", "Apple Music 韩国最多播放", "Apple Music 韓国 再生回数"),
                 "sourceUrl": "https://music.apple.com/kr/browse",
                 "items": parse_apple(fetch("https://rss.marketingtools.apple.com/api/v2/kr/music/most-played/50/songs.json", "apple.json"))},
        lambda: {"id": "ytmv", "name": L("유튜브 뮤직비디오", "YouTube MVs", "YouTube MV", "YouTube MV"),
                 "source": L("YouTube 한국 인기 동영상(음악)", "YouTube Korea popular (music)", "YouTube 韩国热门（音乐）", "YouTube 韓国 人気（音楽）"),
                 "sourceUrl": "https://charts.youtube.com/",
                 "items": yt_popular("10")},
    ]


def kobis(kind):
    key_ = os.environ.get("KOBIS_KEY")
    if not key_ and not FIXTURES:
        raise RuntimeError("no KOBIS_KEY")
    base = "https://www.kobis.or.kr/kobisopenapi/webservice/rest/boxoffice/"
    if kind == "daily":
        d = (NOW - dt.timedelta(days=1)).strftime("%Y%m%d")
        url = base + "searchDailyBoxOfficeList.json?" + urllib.parse.urlencode({"key": key_ or "x", "targetDt": d})
    else:
        d = (NOW - dt.timedelta(days=7)).strftime("%Y%m%d")
        url = base + "searchWeeklyBoxOfficeList.json?" + urllib.parse.urlencode({"key": key_ or "x", "targetDt": d, "weekGb": "0"})
    items = parse_kobis_daily(fetch(url, "kobis_%s.json" % kind))
    if not items:
        raise RuntimeError("kobis empty")
    return items


def build_movie(ctx):
    return [
        lambda: {"id": "daily", "name": L("어제", "Yesterday", "昨日", "昨日"), "items": kobis("daily"), "fixed": True},
        lambda: {"id": "weekly", "name": L("지난주", "Last week", "上周", "先週"), "items": kobis("weekly"), "fixed": True},
    ]


def build_wiki(ctx):
    def run():
        last = None
        for back in (1, 2, 3):       # 어제 자료가 아직 없으면 그 전날
            d = (dt.datetime.now(dt.timezone.utc) if not FIXTURES else NOW) - dt.timedelta(days=back)
            url = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/ko.wikipedia.org/all-access/%s" % d.strftime("%Y/%m/%d")
            try:
                items = parse_wiki(fetch(url, "wiki.json"))
                if items:
                    return items
            except Exception as e:
                last = e
        raise last or RuntimeError("wiki empty")
    return [lambda: {"id": "yesterday", "name": L("어제 많이 본 문서", "Most read yesterday", "昨日最多阅读", "昨日よく読まれた記事"), "items": run()}]


def build_food(ctx):
    def from_trends():
        hist = ctx["state"].get("trend_hist", {})
        rows = [h for h in hist.values() if is_food(h["item"])]
        rows.sort(key=lambda h: h["last"], reverse=True)   # 가장 최근에 뜬 것부터
        return [dict(h["item"]) for h in rows]

    def yt_mukbang():
        key_ = os.environ.get("YT_API_KEY")
        if not key_ and not FIXTURES:
            raise RuntimeError("no YT_API_KEY")
        after = (NOW - dt.timedelta(days=2)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = {"part": "snippet", "type": "video", "q": "먹방|맛집|레시피", "regionCode": "KR", "relevanceLanguage": "ko",
             "order": "viewCount", "publishedAfter": after, "maxResults": "50", "key": key_ or "x"}
        return parse_youtube_search(fetch(YT + "search?" + urllib.parse.urlencode(q), "yt_food.json"))

    return [
        lambda: {"id": "search", "name": L("음식 검색어", "Food searches", "美食热搜", "グルメ検索"), "items": from_trends(), "allow_empty": True,
                 "source": L("Google 트렌드 (최근 48시간 중 음식 관련)", "Google Trends (food-related, last 48h)", "Google 趋势（近48小时美食相关）", "Google トレンド（直近48時間のグルメ関連）")},
        lambda: {"id": "news", "name": L("음식 뉴스", "Food news", "美食新闻", "グルメニュース"),
                 "source": L("Google 뉴스", "Google News", "Google 新闻", "Google ニュース"),
                 "items": gnews("/search?q=" + urllib.parse.quote("맛집 OR 신메뉴 OR 레시피 OR 디저트 when:1d"), "news_food.xml")},
        # 유튜브 검색은 하루 사용량이 커서 3시간에 한 번만 새로 받아요
        lambda: {"id": "mukbang", "name": L("먹방·레시피 영상", "Food videos", "美食视频", "グルメ動画"),
                 "source": L("YouTube (최근 2일, 조회수 순)", "YouTube (last 2 days, by views)", "YouTube（近2天，按播放量）", "YouTube（直近2日・再生回数順）"),
                 "items": yt_mukbang(), "every_h": 3},
    ]


TABS = {
    # 탭: (만드는 함수, 몇 시간마다 새로 받을지, 출처 이름, 출처 주소)
    "trend": (build_trend, 0, L("Google 트렌드 실시간 인기(대한민국)", "Google Trends – Trending now (Korea)", "Google 趋势 实时热门（韩国）", "Google トレンド 急上昇（韓国）"), "https://trends.google.co.kr/trending?geo=KR"),
    "news": (build_news, 0, L("Google 뉴스", "Google News", "Google 新闻", "Google ニュース"), "https://news.google.com/home?hl=ko&gl=KR&ceid=KR:ko"),
    "video": (build_video, 0, L("YouTube 한국 인기 동영상", "YouTube Korea most popular", "YouTube 韩国热门视频", "YouTube 韓国 人気動画"), "https://www.youtube.com/"),
    "music": (build_music, 3, L("Apple Music · YouTube", "Apple Music · YouTube", "Apple Music · YouTube", "Apple Music · YouTube"), ""),
    "movie": (build_movie, 3, L("영화진흥위원회 영화관입장권통합전산망", "KOBIS (Korean Film Council)", "韩国电影振兴委员会 KOBIS", "韓国映画振興委員会 KOBIS"), "https://www.kobis.or.kr/"),
    "wiki": (build_wiki, 3, L("위키백과 조회수 (Wikimedia)", "Wikipedia pageviews (Wikimedia)", "维基百科浏览量（Wikimedia）", "ウィキペディア閲覧数（Wikimedia）"), "https://ko.wikipedia.org/"),
    "shorts": (build_shorts, 0, L("YouTube 짧은 영상 (4분 이하)", "YouTube short videos (under 4 min)", "YouTube 短视频（4分钟以下）", "YouTube ショート動画（4分以下）"), "https://m.youtube.com/shorts"),
    "book": (build_book, 3, L("도서 DB 제공 : 알라딘 인터넷서점(www.aladin.co.kr)", "Book data: Aladin (www.aladin.co.kr)", "图书数据：阿拉丁书店 (www.aladin.co.kr)", "書籍データ：アラジン (www.aladin.co.kr)"), "https://www.aladin.co.kr/"),
    "show": (build_show, 3, L("공연예술통합전산망(KOPIS) 예매상황판 · 지난 7일", "KOPIS ticket sales board · last 7 days", "韩国演出艺术综合电算网 KOPIS · 近7天", "KOPIS 予約状況 · 直近7日"), "https://www.kopis.or.kr/"),
    "food": (build_food, 0, L("Google 트렌드 · Google 뉴스 · YouTube", "Google Trends · Google News · YouTube", "Google 趋势 · Google 新闻 · YouTube", "Google トレンド · Google ニュース · YouTube"), ""),
}


# ───────────────────────── 실행 ─────────────────────────
def load_json(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def due(state, name, hours):
    if not hours:
        return True
    last = state.setdefault("last_run", {}).get(name)
    return not last or (NOW - dt.datetime.fromisoformat(last)) >= dt.timedelta(hours=hours) - dt.timedelta(minutes=5)


def main(only=None):
    state = load_json(STATE_FILE, {})
    ctx = {"state": state}
    report = []
    order = ["trend", "news", "video", "shorts", "music", "movie", "book", "wiki", "food", "show"]   # trend 가 food 보다 먼저
    for tab in order:
        if only and tab not in only:
            continue
        builder, every_h, source, source_url = TABS[tab]
        path = os.path.join(OUT, tab + ".json")
        old = load_json(path, {})
        old_secs = {s["id"]: s for s in old.get("sections", [])}
        if not due(state, tab, every_h) and old:
            report.append("%s: skip (every %sh)" % (tab, every_h))
            continue
        made = builder(ctx)
        secs, changed = [], False
        for m in made:
            try:
                sec = m() if callable(m) else m
                every = sec.pop("every_h", 0)
                sid = sec["id"]
                if every and not due(state, tab + "/" + sid, every) and sid in old_secs:
                    secs.append(old_secs[sid])
                    continue
                items = sec["items"][:MAX]
                allow_empty = sec.pop("allow_empty", False)
                if not items and sid in old_secs and not allow_empty:
                    raise RuntimeError("empty")
                nochange = sec.pop("nochange", False)
                fixed = sec.pop("fixed", False) or nochange
                prev = old_secs.get(sid, {}).get("items")
                if fixed:      # 하루 자료는 같은 날 다시 받아도 변동 표시를 유지해요
                    prev = None
                sec["items"] = apply_changes(tab, sid, items, prev, state)
                if nochange:     # 모아 보기 칸은 ▲▼ 표시를 하지 않아요
                    for x in sec["items"]:
                        x.pop("ch", None); x.pop("d", None)
                if every:
                    state.setdefault("last_run", {})[tab + "/" + sid] = NOW.isoformat(timespec="minutes")
                secs.append(sec)
                changed = True
                report.append("%s/%s: %d" % (tab, sid, len(items)))
            except Exception as e:
                # 실패한 칸은 아래에서 예전 자료로 채워요
                report.append("%s: section failed (%s)" % (tab, str(e)[:120]))
        got = {s["id"] for s in secs}
        old_order = [s["id"] for s in old.get("sections", [])]
        for sid in old_order:
            if sid not in got:
                secs.append(old_secs[sid])
        if old_order:   # 예전 순서 유지
            pos = {sid: i for i, sid in enumerate(old_order)}
            secs.sort(key=lambda s: pos.get(s["id"], 999))
        if not changed and old:
            continue
        if not secs:
            continue
        out = {"tab": tab, "updated": NOW.isoformat(timespec="minutes"), "source": source, "sourceUrl": source_url, "sections": secs}
        save_json(path, out)
        state.setdefault("last_run", {})[tab] = NOW.isoformat(timespec="minutes")
    save_json(STATE_FILE, state)
    print("\n".join(report))
    return report


if __name__ == "__main__":
    main(sys.argv[1:] or None)
