"""
ConsoleChronicle — Auto Article Publisher
Runs daily via GitHub Actions.
Images: Google Images (via Serper) → Pexels fallback
"""

import os, re, json, base64, datetime
import requests
from groq import Groq

# ── Credentials (GitHub Secrets) ─────────────────────────────
GROQ_KEY    = os.environ["GROQ_KEY"]
GROQ_WRITE  = "llama-3.3-70b-versatile"
GROQ_FAST   = "llama-3.1-8b-instant"
SERPER_KEY  = os.environ["SERPER_KEY"]
PEXELS_KEY  = os.environ["PEXELS_KEY"]
WP_URL      = os.environ["WP_URL"]
WP_USER     = os.environ["WP_USER"]
WP_PASS     = os.environ["WP_PASS"]

# ── Settings ─────────────────────────────────────────────────
ARTICLES_PER_RUN = 3
PUBLISH_STATUS   = "publish"
ARTICLE_LENGTH   = "medium"

client = Groq(api_key=GROQ_KEY)

# ── Utilities ─────────────────────────────────────────────────
def today():
    return datetime.date.today().strftime("%B %d, %Y")

def wp_auth():
    return base64.b64encode(f"{WP_USER}:{WP_PASS}".encode()).decode()

def clean_title(t):
    t = re.sub(r"[^\w\s\-]", "", t.strip(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()

def strip_ctrl(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)

def safe_filename(name):
    name = name.encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^\w\.\-]", "-", name)
    name = re.sub(r"-+", "-", name).strip("-")
    return name or "image.jpg"

# ── Image fetching: Google → Pexels fallback ─────────────────
def fetch_google_image(query):
    """Search Google Images via Serper, try up to 5 results until one downloads."""
    try:
        r = requests.post(
            "https://google.serper.dev/images",
            headers={"X-API-KEY": SERPER_KEY, "Content-Type": "application/json"},
            json={"q": f"{query} gaming", "num": 5},
            timeout=10
        )
        for img in r.json().get("images", []):
            url = img.get("imageUrl", "")
            if not url:
                continue
            try:
                resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
                ct = resp.headers.get("Content-Type", "")
                size = len(resp.content)
                if (resp.status_code == 200
                        and ct.startswith("image/")
                        and 5000 < size < 100 * 1024):
                    ext = ct.split("/")[-1].split(";")[0].strip().lower()
                    if ext not in ["jpg","jpeg","png","webp","gif"]:
                        ext = url.split("?")[0].rsplit(".", 1)[-1].lower()
                    if ext not in ["jpg","jpeg","png","webp","gif"]:
                        ext = "jpg"
                    filename = safe_filename(re.sub(r"[^\w]","-",query.lower())[:35] + f".{ext}")
                    print(f"   ✅ Google Image found ({size//1024}KB, {ct})")
                    return resp.content, filename
            except Exception:
                continue
    except Exception as e:
        print(f"   ⚠️  Google Image search error: {e}")
    return None, None

def fetch_pexels_image(query):
    """Pexels fallback."""
    try:
        r = requests.get(
            "https://api.pexels.com/v1/search",
            headers={"Authorization": PEXELS_KEY},
            params={"query": query, "per_page": 3, "orientation": "landscape"},
            timeout=10
        )
        for photo in r.json().get("photos", []):
            try:
                img_data = requests.get(photo["src"]["medium"], timeout=8).content
                if len(img_data) > 5000:
                    filename = safe_filename(re.sub(r"[^\w]","-",query.lower())[:35]+".jpg")
                    print(f"   ✅ Pexels image found (ID {photo['id']})")
                    return img_data, filename
            except Exception:
                continue
    except Exception as e:
        print(f"   ⚠️  Pexels error: {e}")
    return None, None

def get_image(query):
    """Try Google Images first, then Pexels."""
    print(f"   🔎 Searching Google Images for: {query}")
    img_bytes, filename = fetch_google_image(query)
    if img_bytes:
        return img_bytes, filename
    print(f"   🔄 Google failed — trying Pexels...")
    return fetch_pexels_image(query)

def upload_image(img_bytes, filename):
    filename = safe_filename(filename)
    ext  = filename.rsplit(".", 1)[-1].lower()
    mime = {"png":"image/png","gif":"image/gif","webp":"image/webp"}.get(ext,"image/jpeg")
    r = requests.post(
        f"{WP_URL}/wp-json/wp/v2/media",
        headers={"Authorization":       f"Basic {wp_auth()}",
                 "Content-Disposition": f'attachment; filename="{filename}"',
                 "Content-Type":        mime},
        data=img_bytes
    )
    if r.status_code == 201:
        return r.json()["id"]
    print(f"   ⚠️  WP upload failed ({r.status_code})")
    return None

# ── Topic detection ───────────────────────────────────────────
TYPE_KW = {
    "news":        ["announced","reveals","update","patch","trailer","leaked","confirmed"],
    "review":      ["review","verdict","rating","score","worth buying"],
    "esports":     ["esports","tournament","championship","competitive","worlds"],
    "tips":        ["tips","tricks","how to","beginner","improve","best settings"],
    "walkthrough": ["walkthrough","collectibles","secret","boss fight"],
    "launch":      ["available now","launches","out now","day one"],
    "guide":       ["guide","build","best weapons","tier list","loadout","unlock"],
}
CAT_KW = {
    "Gaming News":     ["announced","reveals","update","patch","trailer","leaked","release"],
    "Game Guides":     ["guide","how to","build","walkthrough","tips","best weapons"],
    "Reviews":         ["review","verdict","rating","score"],
    "Esports":         ["esports","tournament","championship","competitive"],
    "Tips and Tricks": ["tips","tricks","settings","beginner","improve"],
}

def detect_type(title):
    t = title.lower()
    for art_type, kws in TYPE_KW.items():
        if any(k in t for k in kws):
            return art_type
    return "guide"

def detect_category(title):
    t = title.lower()
    for cat, kws in CAT_KW.items():
        if any(k in t for k in kws):
            return cat
    return "Gaming News"

def find_trending_topics(num):
    queries = [
        f"trending gaming news {datetime.date.today().year}",
        "new game releases this week",
        "popular game guides tips",
        "esports results highlights",
        "game updates patches announced",
    ]
    seen, topics = set(), []
    for q in queries:
        if len(topics) >= num * 3:
            break
        r = requests.post(
            "https://google.serper.dev/news",
            headers={"X-API-KEY": SERPER_KEY, "Content-Type": "application/json"},
            json={"q": q, "num": 5}
        )
        for item in r.json().get("news", []):
            raw = item.get("title", "").strip()
            for sep in [" - ", " | ", " – "]:
                if sep in raw:
                    raw = raw.split(sep)[0].strip()
            title = clean_title(raw)
            if title and title not in seen and len(title) > 15:
                seen.add(title)
                topics.append(title)
    return topics[:num]

# ── Web research ──────────────────────────────────────────────
def web_search(query):
    year, lines = datetime.date.today().year, []
    r1 = requests.post("https://google.serper.dev/search",
                       headers={"X-API-KEY": SERPER_KEY, "Content-Type": "application/json"},
                       json={"q": f"{query} {year}", "num": 5})
    for i in r1.json().get("organic", [])[:5]:
        lines.append(f"[WEB] {i.get('title','')}: {i.get('snippet','')}")
    r2 = requests.post("https://google.serper.dev/news",
                       headers={"X-API-KEY": SERPER_KEY, "Content-Type": "application/json"},
                       json={"q": query, "num": 5})
    for i in r2.json().get("news", [])[:5]:
        lines.append(f"[NEWS {i.get('date','')}] {i.get('title','')}: {i.get('snippet','')}")
    return "\n".join(lines)

# ── SEO metadata ──────────────────────────────────────────────
def generate_seo(title, context):
    prompt = (
        f"SEO expert for gaming site using RankMath. Today: {today()}\n"
        f'Title: "{title}"\nContext: {context[:400]}\n\n'
        "Return ONLY raw JSON:\n"
        '{"seo_title":"50-60 chars | ConsoleChronicle",'
        '"meta_desc":"150-160 chars",'
        '"focus_kw":"2-4 word phrase",'
        '"tags":["t1","t2","t3","t4","t5"],'
        '"slug":"url-slug"}'
    )
    resp = client.chat.completions.create(
        model=GROQ_FAST,
        messages=[{"role":"user","content":prompt}],
        temperature=0.3, max_tokens=350)
    raw = strip_ctrl(re.sub(r"```[a-z]*\s*|```", "", resp.choices[0].message.content).strip())
    try:
        return json.loads(raw)
    except Exception:
        slug = re.sub(r"\s+", "-", re.sub(r"[^\w\s]", "", title.lower()))[:50]
        return {"seo_title": title[:55]+" | ConsoleChronicle",
                "meta_desc": f"Latest {title} on ConsoleChronicle.",
                "focus_kw":  " ".join(title.split()[:3]),
                "tags":      ["gaming","guide","tips","consolechronicle"],
                "slug":      slug}

# ── Article writer ────────────────────────────────────────────
def write_article(title, context, length, art_type, focus_kw):
    words = {"short":600,"medium":1000,"long":1600}.get(length,1000)
    style = {
        "guide":       "step-by-step how-to guide with numbered steps and pro tips",
        "news":        "gaming news article with punchy lead, key facts, player impact",
        "tips":        "tips & tricks listicle with 8+ actionable tips",
        "walkthrough": "full walkthrough with progression, boss tips, secrets",
        "review":      "game review: gameplay, graphics, story, sound, score /10",
        "esports":     "esports article: teams, match results, meta analysis",
        "launch":      "new game launch: features, platforms, pricing",
    }.get(art_type,"gaming article")

    system = (
        f"Senior gaming writer for ConsoleChronicle.com. Today: {today()}. "
        "CRITICAL: Use ONLY the provided research. Ignore training data. "
        f"Write a {style} (~{words} words). "
        f'Keyword "{focus_kw}": first sentence, 2+ H2s, 3-5x in body. '
        "Short paragraphs. FAQ section (3 Q&As). End: <h2>Final Thoughts</h2>. "
        "HTML only: h2,h3,p,ul,ol,li,strong,em. No title in content. "
        'JSON only: {"content":"<html>"}'
    )
    user = f"Title:{title}\nKW:{focus_kw}\nDate:{today()}\n\n=RESEARCH=\n{context}\n=END="

    resp = client.chat.completions.create(
        model=GROQ_WRITE,
        messages=[{"role":"system","content":system},{"role":"user","content":user}],
        temperature=0.65, max_tokens=4096)

    raw = strip_ctrl(re.sub(r"```[a-z]*\s*|```","",resp.choices[0].message.content.strip()).strip())
    try:
        return json.loads(raw)["content"]
    except Exception:
        m = re.search(r'"content"\s*:\s*"(.*?)"\s*\}\s*$', raw, re.DOTALL)
        if m:
            return m.group(1).replace("\\n","\n").replace('\\"','"')
        if "<" in raw:
            return raw
        raise ValueError("Parse failed: " + raw[:200])

# ── WordPress ─────────────────────────────────────────────────
def get_wp_categories():
    r = requests.get(f"{WP_URL}/wp-json/wp/v2/categories",
                     headers={"Authorization": f"Basic {wp_auth()}"},
                     params={"per_page":100})
    return {c["name"]:c["id"] for c in r.json()} if r.status_code==200 else {"Uncategorized":1}

def resolve_category(cat_name, wp_cats):
    if cat_name in wp_cats: return wp_cats[cat_name]
    for key in wp_cats:
        if cat_name.lower() in key.lower(): return wp_cats[key]
    return list(wp_cats.values())[0]

def get_or_create_tags(names):
    ids, ah = [], {"Authorization": f"Basic {wp_auth()}"}
    for name in names:
        r = requests.get(f"{WP_URL}/wp-json/wp/v2/tags", headers=ah, params={"search":name,"per_page":1})
        if r.status_code==200 and r.json():
            ids.append(r.json()[0]["id"])
        else:
            r2 = requests.post(f"{WP_URL}/wp-json/wp/v2/tags",
                               headers={**ah,"Content-Type":"application/json"},
                               json={"name":name})
            if r2.status_code==201: ids.append(r2.json()["id"])
    return ids

def publish_post(title, content, seo, cat_id, tag_ids, media_id=None):
    ah = {"Authorization":f"Basic {wp_auth()}","Content-Type":"application/json"}
    payload = {
        "title":title,"content":content,"excerpt":seo["meta_desc"],
        "slug":seo["slug"],"status":PUBLISH_STATUS,
        "categories":[cat_id],"tags":tag_ids,
        "meta":{
            "rank_math_title":               seo["seo_title"],
            "rank_math_description":         seo["meta_desc"],
            "rank_math_focus_keyword":       seo["focus_kw"],
            "rank_math_robots":              ["index","follow"],
            "rank_math_facebook_title":      seo["seo_title"],
            "rank_math_facebook_description":seo["meta_desc"],
            "rank_math_twitter_title":       seo["seo_title"],
            "rank_math_twitter_description": seo["meta_desc"],
        }
    }
    if media_id: payload["featured_media"] = media_id
    r = requests.post(f"{WP_URL}/wp-json/wp/v2/posts", headers=ah, json=payload)
    return r.json().get("link","Published!") if r.status_code==201 else f"Error {r.status_code}: {r.text[:300]}"

# ── MAIN ──────────────────────────────────────────────────────
def main():
    print(f"\n{'='*50}\n  ConsoleChronicle Auto Publisher — {today()}\n{'='*50}\n")
    print(f"🔍 Finding {ARTICLES_PER_RUN} trending topics...")
    topics = find_trending_topics(ARTICLES_PER_RUN)
    if not topics:
        print("❌ No topics found. Exiting."); return

    wp_cats = get_wp_categories()

    for i, topic in enumerate(topics, 1):
        print(f"\n── [{i}/{len(topics)}] {topic}")
        art_type = detect_type(topic)
        cat_name = detect_category(topic)
        cat_id   = resolve_category(cat_name, wp_cats)
        print(f"   Type: {art_type} | Category: {cat_name}")

        ctx      = web_search(topic)
        seo      = generate_seo(topic, ctx)
        tag_ids  = get_or_create_tags(seo["tags"])
        print(f"🖼️  Fetching image...")
        img_bytes, img_name = get_image(seo["focus_kw"])
        media_id = upload_image(img_bytes, img_name) if img_bytes else None
        if media_id: print(f"   📸 Uploaded to WP (ID {media_id})")
        else: print("   ⚠️  No image — publishing without")

        try:
            content = write_article(topic, ctx, ARTICLE_LENGTH, art_type, seo["focus_kw"])
        except Exception as e:
            print(f"   ❌ Writing failed: {e}"); continue

        result = publish_post(topic, content, seo, cat_id, tag_ids, media_id)
        icon = "🎉" if not result.startswith("Error") else "❌"
        print(f"   {icon} {result}")

    print(f"\n{'='*50}\n✅ Done — {len(topics)} articles processed\n{'='*50}\n")

if __name__ == "__main__":
    main()
