#!/usr/bin/env python3
"""투자자별 최근 뉴스를 구글 뉴스 RSS에서 받아 site/data/news.json 으로 저장한다.

- 검색어: investors.json 의 news_ko (한국어 뉴스), news_en (영어 뉴스)
- 최근 30일 기사 중 최신 6개. 제목·언론사·날짜·링크만 저장한다 (본문은 저작권 때문에 가져오지 않음)
- 실패해도 기존 뉴스 파일은 그대로 둔다
"""
import email.utils
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data" / "news.json"
UA = "Mozilla/5.0 (compatible; keunson-portfolio news reader)"
LOCALE = {"ko": "hl=ko&gl=KR&ceid=KR:ko", "en": "hl=en-US&gl=US&ceid=US:en"}
KEEP = 6


def fetch(query, lang):
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query + " when:30d") + "&" + LOCALE[lang])
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    items, seen = [], set()
    for it in root.iter("item"):
        source = (it.findtext("source") or "").strip()
        title = (it.findtext("title") or "").strip()
        if source and title.endswith(" - " + source):  # 제목 끝의 " - 언론사" 떼기
            title = title[: -len(source) - 3].strip()
        key = re.sub(r"\W+", "", title.lower())[:60]
        if not title or key in seen:
            continue
        seen.add(key)
        try:
            when = email.utils.parsedate_to_datetime(it.findtext("pubDate")).strftime("%Y-%m-%d")
        except Exception:
            when = ""
        items.append({"t": title, "s": source, "d": when, "u": (it.findtext("link") or "").strip()})
    items.sort(key=lambda x: x["d"], reverse=True)
    return items[:KEEP]


def main():
    invs = json.loads((ROOT / "investors.json").read_text(encoding="utf-8"))
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"items": {}}
    news = {}
    for inv in invs:
        news[inv["id"]] = {}
        for lang in ("ko", "en"):
            q = inv.get("news_" + lang)
            try:
                news[inv["id"]][lang] = fetch(q, lang) if q else []
            except Exception as e:  # 한 곳이 실패하면 예전 뉴스를 그대로 쓴다
                print(f"[뉴스 실패] {inv['id']} {lang}: {e}", file=sys.stderr)
                news[inv["id"]][lang] = old.get("items", {}).get(inv["id"], {}).get(lang, [])
            time.sleep(1)
        print(f"[뉴스] {inv['id']}: 한국어 {len(news[inv['id']]['ko'])}개, 영어 {len(news[inv['id']]['en'])}개")
    OUT.write_text(json.dumps({"items": news}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
