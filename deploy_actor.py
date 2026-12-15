"""Create/update the custom Apify actor from ./actor and build it."""
import os, sys, json, time, urllib.request, urllib.error
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")
TOKEN = os.environ["APIFY_TOKEN"]
ACTOR_DIR = ROOT / "actor"
NAME = "hkex-social-sentiment-scraper"
FILES = ["Dockerfile", "package.json", "src/main.js",
         ".actor/actor.json", ".actor/input_schema.json"]


def api(method, path, body=None, **q):
    url = f"https://api.apify.com/v2/{path}?token={TOKEN}"
    for k, v in q.items():
        url += f"&{k}={v}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r).get("data")
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code}: {e.read().decode()[:400]}")
        raise


source_files = [{"name": f, "format": "TEXT",
                 "content": (ACTOR_DIR / f).read_text(encoding="utf-8")}
                for f in FILES]
version = {"versionNumber": "0.0", "sourceType": "SOURCE_FILES",
           "buildTag": "latest", "sourceFiles": source_files}

me = api("GET", "users/me")
username = me["username"]
try:
    act = api("GET", f"acts/{username}~{NAME}")
    print(f"actor exists: {act['id']} — updating version")
    api("PUT", f"acts/{act['id']}/versions/0.0", version)
except urllib.error.HTTPError:
    print("creating actor…")
    act = api("POST", "acts", {"name": NAME,
                               "title": "HKEX Social Sentiment Scraper (LIHKG + Futu/Moomoo)",
                               "isPublic": False, "versions": [version]})

actor_id = act["id"]
print(f"ACTOR_ID  = {actor_id}")
print(f"ACTOR_REF = {username}/{NAME}")

print("building (this takes a few minutes — Puppeteer image)…")
build = api("POST", f"acts/{actor_id}/builds", None, version="0.0", waitForFinish="300")
bid = build["id"]
while build["status"] in ("READY", "RUNNING"):
    time.sleep(10)
    build = api("GET", f"actor-builds/{bid}", None, waitForFinish="60")
print("build status:", build["status"])
if build["status"] != "SUCCEEDED":
    log = urllib.request.urlopen(
        f"https://api.apify.com/v2/logs/{bid}?token={TOKEN}").read().decode()
    print("---- build log tail ----"); print(log[-2500:])
    sys.exit(1)
Path(ROOT / "out" / "actor_id.txt").write_text(
    f"{username}/{NAME}\n{actor_id}\n", encoding="utf-8")
print("OK — actor built and ready")
