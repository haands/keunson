#!/usr/bin/env python3
"""SEC EDGAR에서 투자자별 최신 13F 공시 두 분기를 받아 site/data/<id>.json 으로 저장한다.

- 투자자 목록: investors.json
- 종목 분류표: classify.json (처음 보는 종목은 '기타'로 넣고 경고를 출력)
- 내용이 바뀐 파일만 다시 쓴다. 그래서 새 공시가 없으면 아무것도 안 바뀐다.

SEC는 연락처가 들어간 User-Agent를 요구한다. 환경변수 SEC_USER_AGENT에
"사이트이름 본인이메일" 형식으로 넣어서 실행한다.
"""
import gzip
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from autoclass import FUND_LABEL, FUND_TYPES, clean_name, lookup, sic_class

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"
UA = os.environ.get("SEC_USER_AGENT") or "keunson-portfolio research admin@example.org"


def get(url):
    """SEC에서 파일 하나를 받는다. 초당 10회 제한을 넘지 않게 잠깐 쉰다."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            time.sleep(0.2)
            return body
        except Exception as e:  # 일시적인 오류는 몇 번 다시 시도
            if attempt == 3:
                raise RuntimeError(f"{url} 받기 실패: {e}") from e
            time.sleep(2 * (attempt + 1))


def filings(cik):
    """13F-HR과 13F-HR/A 목록 (오래된 것부터)."""
    d = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
    r = d["filings"]["recent"]
    out = []
    for i, form in enumerate(r["form"]):
        if form in ("13F-HR", "13F-HR/A"):
            out.append({"form": form, "filed": r["filingDate"][i], "period": r["reportDate"][i],
                        "acc": r["accessionNumber"][i]})
    return sorted(out, key=lambda f: (f["filed"], f["acc"]))


def folder(cik, acc):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}"


def ns_of(root):
    return {"n": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {"n": ""}


def find(el, path, ns):
    return el.find("/".join(("n:" + p) if ns["n"] else p for p in path.split("/")), ns)


def amendment_type(cik, acc):
    """정정 공시가 전체를 다시 낸 것(RESTATEMENT)인지, 종목을 추가한 것(NEW HOLDINGS)인지."""
    root = ET.fromstring(get(folder(cik, acc) + "/primary_doc.xml"))
    for el in root.iter():
        if el.tag.endswith("amendmentType") and el.text:
            return el.text.strip().upper()
    return "RESTATEMENT"


def info_table(cik, acc):
    """공시 폴더에서 보유 종목 표(XML)를 찾아 종목별로 합친다. 옵션과 채권은 뺀다."""
    idx = json.loads(get(folder(cik, acc) + "/index.json"))
    names = [it["name"] for it in idx["directory"]["item"]
             if it["name"].lower().endswith(".xml") and it["name"] != "primary_doc.xml"]
    for name in names:
        root = ET.fromstring(get(folder(cik, acc) + "/" + name))
        if not root.tag.endswith("informationTable"):
            continue
        ns = ns_of(root)
        rows = {}
        for it in root:
            if not it.tag.endswith("infoTable"):
                continue
            if find(it, "putCall", ns) is not None:
                continue  # 콜·풋 옵션은 실제 주식이 아니라서 제외
            if (find(it, "shrsOrPrnAmt/sshPrnamtType", ns).text or "").strip() != "SH":
                continue  # 채권(원금 금액)은 제외
            cusip = find(it, "cusip", ns).text.strip().upper()
            a = rows.setdefault(cusip, {"name": find(it, "nameOfIssuer", ns).text.strip(),
                                        "cusip": cusip, "value": 0, "shares": 0})
            a["value"] += int(float(find(it, "value", ns).text))
            a["shares"] += int(float(find(it, "shrsOrPrnAmt/sshPrnamt", ns).text))
        # 2023년부터 금액은 달러 단위지만, 아직 천 달러 단위로 내는 곳이 있다.
        # 주당 가격 중간값이 1달러도 안 되면 천 달러 단위로 보고 1,000을 곱한다.
        prices = sorted(r["value"] / r["shares"] for r in rows.values() if r["shares"])
        if prices and prices[len(prices) // 2] < 1:
            for r in rows.values():
                r["value"] *= 1000
        return rows
    raise RuntimeError(f"{acc}: 보유 종목 표를 찾지 못함")


def holdings(cik, flist):
    """한 분기의 원래 공시와 정정 공시를 순서대로 적용한 최종 보유 현황."""
    base = {}
    for f in flist:
        rows = info_table(cik, f["acc"])
        if f["form"] == "13F-HR" or amendment_type(cik, f["acc"]) == "RESTATEMENT":
            base = rows
        else:  # NEW HOLDINGS: 기존 표에 종목 추가
            for k, v in rows.items():
                if k in base:
                    base[k]["value"] += v["value"]
                    base[k]["shares"] += v["shares"]
                else:
                    base[k] = v
    return base


NAME_NOISE = {"CORP", "CORPORATION", "INC", "CO", "LTD", "PLC", "HOLDINGS", "HLDGS", "HOLDING", "NEW", "GROUP", "THE",
              "LP", "SA", "NV", "AG", "SE", "CL", "A", "B", "C", "COM", "SHS", "ORD", "ADR"}


def norm_name(name):
    """회사 이름 비교용: 꼬리말(CORP, HOLDINGS 등)과 띄어쓰기를 뺀다. EXXON MOBIL CORP == EXXONMOBIL HOLDINGS CORP"""
    return "".join(w for w in re.sub(r"[^A-Z0-9 ]", " ", name.upper()).split() if w not in NAME_NOISE)


def classify(cusip, name13f, cl, info):
    """분류 순서: classify.json의 cusip → classify.json의 ticker → SEC 업종코드 자동 분류."""
    if cusip in cl["cusip"]:
        return dict(cl["cusip"][cusip]), False
    i = info.get(cusip) or {}
    t = i.get("t", "")
    o = cl.get("ticker", {}).get(t, {})
    g, d, de = FUND_LABEL if i.get("st") in FUND_TYPES else sic_class(i.get("sic"))
    nm = clean_name(i.get("n") or name13f)  # 영어 표시 이름
    e = {"id": o.get("id") or (t.split("-")[0] if t else cusip).lower(),
         "ko": o.get("ko") or nm, "nm": o.get("nm") or nm, "tk": t,
         "g": o.get("g", g), "d": o.get("d", d), "de": o.get("de", de)}
    return e, not t and not o


def build(inv, cl):
    # cik가 목록이면 여러 회사(자회사)가 나눠 낸 13F를 모두 합친다 (예: 뱅가드)
    ciks = inv["cik"] if isinstance(inv["cik"], list) else [inv["cik"]]
    per = {c: filings(c) for c in ciks}
    periods = sorted({f["period"] for fl in per.values() for f in fl if f["form"] == "13F-HR"}, reverse=True)
    if len(periods) < 2:
        raise RuntimeError(f"{inv['id']}: 비교할 13F가 두 개 이상 필요함")
    cur_p, prev_p = periods[0], periods[1]

    def gather(period):
        total, used = {}, []
        for c, fl in per.items():
            fs = [f for f in fl if f["period"] == period]
            if not any(f["form"] == "13F-HR" for f in fs):
                continue
            used += fs
            for k, v in holdings(c, fs).items():
                t = total.setdefault(k, {"name": v["name"], "cusip": k, "value": 0, "shares": 0})
                t["value"] += v["value"]
                t["shares"] += v["shares"]
        return total, used

    (q3, cur_f), (q2, prev_f) = gather(cur_p), gather(prev_p)

    keys = sorted(set(q3) | set(q2))
    info = lookup([k for k in keys if k not in cl["cusip"]], get)
    unknown, co = [], {}
    for k in keys:
        a, b = q3.get(k), q2.get(k)
        v = a or b
        m, unk = classify(k, v["name"], cl, info)
        if unk:
            unknown.append({"cusip": k, "name": v["name"]})
        c = co.setdefault(m["id"], {"id": m["id"], "ko": m["ko"], "nm": m.get("nm") or m["ko"], "tk": m["tk"],
                                    "g": m["g"], "d": m["d"], "de": m.get("de", ""),
                                    "v": 0, "pv": 0, "sh": 0, "prev": 0, "tr": 0, "nn": norm_name(v["name"])})
        if a:
            c["v"] += a["value"]; c["sh"] += a["shares"]
        if b:
            c["pv"] += b["value"]; c["prev"] += b["shares"]
        if a and b and a["shares"]:
            c["tr"] += (a["shares"] - b["shares"]) * a["value"] / a["shares"]  # 분기 말 주가로 추정
        elif a:
            c["tr"] += a["value"]  # 신규 매수
        else:
            c["tr"] -= b["value"]  # 전량 매도: 직전 분기 말 평가액으로 추정
    # 본사 이전·합병 등으로 종목 번호만 바뀐 경우: '전부 매도'와 '신규 매수'가 같은 회사면 하나로 합친다
    news = {}
    for c in co.values():
        if c["pv"] == 0 and c["v"] > 0 and c["nn"]:
            news.setdefault(c["nn"], c)
    for o in [c for c in co.values() if c["v"] == 0 and c["pv"] > 0]:
        n = news.get(o["nn"])
        if n and n is not o:
            n["pv"] += o["pv"]
            n["prev"] += o["prev"]
            n["tr"] = (n["sh"] - n["prev"]) * (n["v"] / n["sh"] if n["sh"] else 0)
            del co[o["id"]]
    for c in co.values():
        c.pop("nn", None)
    rows = sorted(co.values(), key=lambda c: (-c["v"], -c["pv"], c["id"]))
    for c in rows:
        for f in ("v", "pv", "tr"):
            c[f] = round(c[f] / 1e6, 1)  # 백만 달러 단위
    orig = lambda fs: next(f for f in fs if f["form"] == "13F-HR")
    data = {
        "investor": {k: v for k, v in inv.items() if k != "cik"},  # 이름·소개 (한국어와 *_en 영어)
        "cik": ciks[0], "filers": len(ciks), "period": cur_p, "prevPeriod": prev_p,
        "filed": max(f["filed"] for f in cur_f), "acc": orig(cur_f)["acc"], "prevAcc": orig(prev_f)["acc"],
        "groups": cl["groups"], "rows": rows, "unknown": unknown,
    }
    return data


def write_if_changed(path, obj):
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def write_indexes(invs):
    """투자자 메뉴(index.json)와 종목 검색(search.json)을 지금 있는 데이터 파일로 만든다."""
    idx, data = [], {}
    for inv in invs:
        p = OUT / f"{inv['id']}.json"
        if not p.exists():
            continue
        d = data[inv["id"]] = json.loads(p.read_text(encoding="utf-8"))
        held = [r for r in d["rows"] if r["v"] > 0]
        idx.append({"id": inv["id"], "name": inv["name"], "short": inv["short"], "manager": inv.get("manager", ""),
                    "name_en": inv.get("name_en", inv["name"]), "short_en": inv.get("short_en", inv["short"]),
                    "manager_en": inv.get("manager_en", ""),
                    "period": d["period"], "filed": d["filed"], "total": round(sum(r["v"] for r in held), 1),
                    "n": len(held)})
    write_if_changed(OUT / "index.json", idx)

    # 종목별로 "누가 얼마나 갖고 있나" 모으기. 크기를 줄이려고 배열로 저장한다.
    # c: [id, 한글이름, 티커, 영어이름, 설명, 업종, 보유목록]
    # 보유목록 한 칸: [투자자 번호, 비중%, 평가액(백만 달러), 변화] 변화는 숫자(%), "N"(신규), "X"(빠짐)
    ids = [x["id"] for x in idx]
    comp = {}
    for i, iid in enumerate(ids):
        rows = data[iid]["rows"]
        tot = sum(r["v"] for r in rows) or 1
        for r in rows:
            # [id, 한글 이름, 영어 이름(한글 이름과 같으면 ""), 티커, 한글 설명, 영어 설명, 업종]
            nm = r["nm"] if r["nm"] != r["ko"] else ""
            c = comp.setdefault(r["id"], {"m": [r["id"], r["ko"], nm, r["tk"], r["d"], r["de"], r["g"]], "h": [], "v": 0})
            if r["v"] > 0:
                ch = "N" if r["prev"] == 0 else round((r["sh"] / r["prev"] - 1) * 100, 1)
                c["h"].append([i, round(r["v"] / tot * 100, 3), r["v"], ch])
                c["v"] += r["v"]
            elif r["prev"] > 0:
                c["h"].append([i, 0, r["pv"], "X"])
    out = [c["m"] + [sorted(c["h"], key=lambda h: -h[1])] for c in sorted(comp.values(), key=lambda c: -c["v"])]
    write_if_changed(OUT / "search.json", {"inv": ids, "c": out})
    write_overview(invs, ids, data)


def write_overview(invs, ids, data):
    """전체 보기(overview.json): 투자자 비교, 업종 비중, 큰손들이 많이 가진/같이 산/같이 판 종목.
    지수를 따라가는 성격이 강한 곳(passive: true)은 '같이 산·판' 집계에서 뺀다."""
    meta = {i["id"]: i for i in invs}
    groups = data[ids[0]]["groups"] if ids else []
    gids = [g["id"] for g in groups]
    rows_out, comp = [], {}
    for k, iid in enumerate(ids):
        d, m = data[iid], meta[iid]
        held = sorted([r for r in d["rows"] if r["v"] > 0], key=lambda r: -r["v"])
        tot = sum(r["v"] for r in held) or 1
        buy = sum(r["tr"] for r in d["rows"] if r["tr"] > 0)
        sell = -sum(r["tr"] for r in d["rows"] if r["tr"] < 0)
        sec = [round(sum(r["v"] for r in held if r["g"] == g) / tot * 100, 2) for g in gids]
        rows_out.append({"id": iid, "short": m["short"], "short_en": m.get("short_en", m["short"]),
                         "manager": m.get("manager", ""), "manager_en": m.get("manager_en", ""),
                         "passive": bool(m.get("passive")), "period": d["period"], "total": round(tot, 1),
                         "n": len(held), "top5": round(sum(r["v"] for r in held[:5]) / tot * 100, 1),
                         "top": [held[0]["ko"], held[0]["nm"]] if held else ["", ""],
                         "net": round(buy - sell, 1), "sec": sec})
        if m.get("passive"):
            continue
        for r in d["rows"]:
            c = comp.setdefault(r["id"], {"m": [r["id"], r["ko"], r["nm"], r["tk"], r["d"], r["de"], r["g"]],
                                          "hold": [], "buy": [], "sell": [], "ba": 0, "sa": 0})
            if r["v"] > 0:
                c["hold"].append([k, round(r["v"] / tot * 100, 2)])
            ch = "N" if r["prev"] == 0 else ("X" if r["sh"] == 0 else round((r["sh"] / r["prev"] - 1) * 100, 1))
            if r["tr"] > 0:
                c["buy"].append([k, ch]); c["ba"] += r["tr"]
            elif r["tr"] < 0:
                c["sell"].append([k, ch]); c["sa"] -= r["tr"]
    cs = list(comp.values())
    pop = sorted([c for c in cs if c["hold"]], key=lambda c: (-len(c["hold"]), -sum(h[1] for h in c["hold"])))[:15]
    buys = sorted([c for c in cs if c["buy"]], key=lambda c: (-len(c["buy"]), -c["ba"]))[:12]
    sells = sorted([c for c in cs if c["sell"]], key=lambda c: (-len(c["sell"]), -c["sa"]))[:12]
    write_if_changed(OUT / "overview.json", {
        "groups": groups, "inv": rows_out,
        "active": sum(1 for r in rows_out if not r["passive"]),
        "period": max((r["period"] for r in rows_out), default=""),
        "filed": max((data[i]["filed"] for i in ids), default=""),
        # [메타..., 개수, 금액(백만 달러), [[투자자 번호, 비중 또는 변화]...]]
        "popular": [c["m"] + [len(c["hold"]), 0, sorted(c["hold"], key=lambda h: -h[1])] for c in pop],
        "buys": [c["m"] + [len(c["buy"]), round(c["ba"], 1), c["buy"]] for c in buys],
        "sells": [c["m"] + [len(c["sell"]), round(c["sa"], 1), c["sell"]] for c in sells],
    })


def main():
    invs = json.loads((ROOT / "investors.json").read_text(encoding="utf-8"))
    cl = json.loads((ROOT / "classify.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    if "--index-only" in sys.argv:  # 공시는 다시 받지 않고 메뉴·검색 파일만 새로 만들 때
        write_indexes(invs)
        return
    failed = False
    for inv in invs:
        try:
            data = build(inv, cl)
        except Exception as e:
            print(f"[실패] {inv['id']}: {e}", file=sys.stderr)
            failed = True
            continue
        path = OUT / f"{inv['id']}.json"
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        status = "변경 없음" if old == text else "업데이트"
        if old != text:
            path.write_text(text, encoding="utf-8")
        total = sum(r["v"] for r in data["rows"])
        etc = sum(1 for r in data["rows"] if r["g"] == "etc")
        print(f"[{status}] {inv['id']}: {data['period']} 기준, {len(data['rows'])}개 종목 (기타 {etc}개), "
              f"합계 {total:,.1f}백만 달러")
        for u in data["unknown"][:15]:
            print(f"  [분류 필요] {u['cusip']} {u['name']} -> classify.json에 추가하세요")
        if len(data["unknown"]) > 15:
            print(f"  [분류 필요] 외 {len(data['unknown']) - 15}개")

    write_indexes(invs)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
