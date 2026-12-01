"""처음 보는 종목을 자동으로 분류한다.

CUSIP --(OpenFIGI)--> 티커·종류 --(SEC company_tickers)--> CIK --(SEC submissions)--> 업종코드(SIC)
찾은 결과는 cache/securities.json 에 저장해서 다음 실행부터는 새 종목만 찾는다.
업종코드를 묶음으로 바꾸는 규칙(sic_class)은 캐시와 따로 있어서, 규칙을 고치면 바로 반영된다.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "securities.json"
FUND_TYPES = {"ETP", "Mutual Fund", "Closed-End Fund", "Open-End Fund", "Unit Trust", "Fund of Funds"}

# 자주 나오는 업종코드는 정확히, 나머지는 범위로 나눈다. (묶음 id, 한글 설명, 영어 설명)
EXACT = {
    5065: ("tech", "전자부품 유통", "Electronics distribution"), 5122: ("health", "의약품 유통", "Drug distribution"),
    4481: ("cons", "크루즈", "Cruise lines"),
    1311: ("energy", "석유·가스 생산", "Oil & gas production"), 1381: ("energy", "석유 시추", "Oil drilling"),
    1382: ("energy", "석유·가스 탐사", "Oil & gas exploration"), 1389: ("energy", "석유·가스 서비스", "Oil & gas services"),
    1531: ("indus", "주택 건설", "Homebuilding"), 2080: ("cons", "음료", "Beverages"), 2082: ("cons", "맥주", "Beer"),
    2086: ("cons", "음료", "Beverages"), 2111: ("cons", "담배", "Tobacco"), 2834: ("health", "제약", "Pharmaceuticals"),
    2835: ("health", "진단 시약", "Diagnostics"), 2836: ("health", "바이오", "Biotech"), 2911: ("energy", "정유", "Oil refining"),
    3312: ("indus", "철강", "Steel"), 3571: ("tech", "컴퓨터·하드웨어", "Computers & hardware"),
    3572: ("tech", "저장장치", "Storage devices"), 3576: ("tech", "네트워크 장비", "Networking equipment"),
    3577: ("tech", "컴퓨터 주변기기", "Computer peripherals"), 3661: ("tech", "통신 장비", "Telecom equipment"),
    3663: ("tech", "통신 장비", "Telecom equipment"), 3672: ("tech", "전자 부품", "Electronic components"),
    3674: ("tech", "반도체", "Semiconductors"), 3711: ("cons", "자동차", "Automakers"), 3714: ("cons", "자동차 부품", "Auto parts"),
    3721: ("indus", "항공기", "Aircraft"), 3724: ("indus", "항공기 엔진", "Aircraft engines"),
    3728: ("indus", "항공기 부품", "Aircraft parts"), 3812: ("indus", "방산·항법 장비", "Defense & navigation"),
    3841: ("health", "의료기기", "Medical devices"), 3842: ("health", "의료용품", "Medical supplies"),
    3845: ("health", "의료 전자기기", "Medical electronics"), 3851: ("health", "안경·렌즈", "Eyewear & lenses"),
    4011: ("indus", "철도", "Railroads"), 4213: ("indus", "트럭 운송", "Trucking"), 4512: ("indus", "항공사", "Airlines"),
    4812: ("tech", "이동통신", "Wireless carriers"), 4813: ("tech", "통신 서비스", "Telecom services"),
    4833: ("cons", "방송", "Broadcasting"), 4841: ("cons", "케이블 TV", "Cable TV"), 4911: ("energy", "전력", "Electric utilities"),
    4922: ("energy", "가스 파이프라인", "Gas pipelines"), 4923: ("energy", "가스 운송", "Gas transmission"),
    4924: ("energy", "도시가스", "Gas distribution"), 4931: ("energy", "전력·가스", "Electric & gas utilities"),
    4932: ("energy", "가스", "Gas utilities"), 4941: ("energy", "수도", "Water utilities"),
    5311: ("cons", "백화점", "Department stores"), 5331: ("cons", "할인점", "Discount stores"),
    5411: ("cons", "슈퍼마켓", "Grocery stores"), 5651: ("cons", "의류 소매", "Apparel retail"),
    5731: ("cons", "전자제품 소매", "Electronics retail"), 5812: ("cons", "외식", "Restaurants"), 5912: ("health", "약국", "Pharmacies"),
    5961: ("cons", "온라인 쇼핑", "E-commerce"), 6021: ("fin", "은행", "Banks"), 6022: ("fin", "은행", "Banks"),
    6029: ("fin", "은행", "Banks"), 6035: ("fin", "저축은행", "Savings banks"), 6036: ("fin", "저축은행", "Savings banks"),
    6141: ("fin", "소비자 금융", "Consumer finance"), 6153: ("fin", "카드·여신", "Cards & credit"),
    6159: ("fin", "여신 금융", "Lending"), 6162: ("fin", "주택담보대출", "Mortgage lending"),
    6199: ("fin", "금융 서비스", "Financial services"), 6200: ("fin", "증권·거래소", "Brokers & exchanges"),
    6211: ("fin", "증권·투자은행", "Brokerage & investment banking"), 6282: ("fin", "자산운용", "Asset management"),
    6311: ("fin", "생명보험", "Life insurance"), 6321: ("fin", "상해보험", "Accident insurance"),
    6324: ("health", "건강보험", "Health insurance"), 6331: ("fin", "손해보험", "Property & casualty insurance"),
    6351: ("fin", "보증보험", "Surety insurance"), 6361: ("fin", "권원보험", "Title insurance"),
    6411: ("fin", "보험 중개", "Insurance brokers"), 6770: ("etc", "스팩(SPAC)", "SPAC"), 6798: ("etc", "리츠(부동산)", "REIT"),
    7011: ("cons", "호텔·카지노", "Hotels & casinos"), 7370: ("tech", "인터넷·IT 서비스", "Internet & IT services"),
    7371: ("tech", "IT 서비스", "IT services"), 7372: ("tech", "소프트웨어", "Software"),
    7373: ("tech", "시스템 통합", "Systems integration"), 7374: ("tech", "데이터 처리·결제", "Data processing & payments"),
    7812: ("cons", "영화·콘텐츠", "Film & content"), 7841: ("cons", "영상 스트리밍", "Video streaming"),
    7990: ("cons", "엔터테인먼트", "Entertainment"), 7997: ("cons", "레저", "Leisure"), 8011: ("health", "의료 서비스", "Health services"),
    8060: ("health", "병원", "Hospitals"), 8062: ("health", "병원", "Hospitals"), 8071: ("health", "의료 검사", "Medical labs"),
    8731: ("health", "바이오 연구", "Biotech research"),
}
RANGES = [
    (100, 999, "cons", "농업·식품", "Agriculture & food"), (1000, 1199, "indus", "광업", "Mining"),
    (1200, 1299, "energy", "석탄", "Coal"), (1300, 1399, "energy", "석유·가스", "Oil & gas"), (1400, 1499, "indus", "광업", "Mining"),
    (1500, 1799, "indus", "건설", "Construction"), (2000, 2099, "cons", "식품", "Food"), (2100, 2199, "cons", "담배", "Tobacco"),
    (2200, 2399, "cons", "의류·섬유", "Apparel & textiles"), (2400, 2499, "indus", "목재", "Lumber"),
    (2500, 2599, "cons", "가구", "Furniture"), (2600, 2699, "indus", "제지·포장", "Paper & packaging"),
    (2700, 2799, "cons", "출판·인쇄", "Publishing & printing"), (2800, 2829, "indus", "화학", "Chemicals"),
    (2830, 2839, "health", "제약·바이오", "Pharma & biotech"), (2840, 2849, "cons", "생활용품·화장품", "Household & personal care"),
    (2850, 2899, "indus", "화학", "Chemicals"), (2900, 2999, "energy", "정유", "Oil refining"),
    (3000, 3099, "indus", "고무·플라스틱", "Rubber & plastics"), (3100, 3199, "cons", "가죽·신발", "Footwear & leather"),
    (3200, 3299, "indus", "건자재", "Building materials"), (3300, 3399, "indus", "금속", "Metals"),
    (3400, 3499, "indus", "금속 가공", "Metal products"), (3500, 3569, "indus", "기계", "Machinery"),
    (3570, 3579, "tech", "컴퓨터·하드웨어", "Computers & hardware"), (3580, 3599, "indus", "기계", "Machinery"),
    (3600, 3629, "indus", "전기 장비", "Electrical equipment"), (3630, 3639, "cons", "가전", "Appliances"),
    (3640, 3649, "indus", "전기 장비", "Electrical equipment"), (3650, 3659, "cons", "가전·오디오", "Consumer electronics"),
    (3660, 3699, "tech", "전자·통신 장비", "Electronics & telecom equipment"), (3700, 3719, "cons", "자동차", "Automakers"),
    (3720, 3729, "indus", "항공·우주", "Aerospace"), (3730, 3749, "indus", "운송 장비", "Transport equipment"),
    (3750, 3759, "cons", "오토바이·자전거", "Motorcycles & bicycles"), (3760, 3769, "indus", "우주·방산", "Space & missiles"),
    (3770, 3799, "indus", "운송 장비", "Transport equipment"), (3800, 3821, "tech", "측정·전자 장비", "Instruments & electronics"),
    (3822, 3824, "indus", "산업용 계측·제어", "Industrial controls & instruments"), (3825, 3825, "tech", "계측 장비", "Test & measurement"),
    (3826, 3826, "health", "실험·분석 장비", "Lab & analytical instruments"), (3827, 3829, "tech", "측정·광학 장비", "Instruments & optics"),
    (3830, 3859, "health", "의료기기", "Medical devices"), (3860, 3899, "tech", "광학·전자 장비", "Optical & electronic equipment"),
    (3900, 3999, "cons", "잡화", "Miscellaneous goods"), (4000, 4799, "indus", "운송·물류", "Transportation & logistics"),
    (4800, 4829, "tech", "통신 서비스", "Telecom services"), (4830, 4889, "cons", "방송·미디어", "Broadcasting & media"), (4890, 4899, "tech", "통신 서비스", "Communications services"),
    (4950, 4959, "indus", "폐기물 처리", "Waste management"), (4900, 4999, "energy", "유틸리티", "Utilities"), (5140, 5149, "cons", "식품 유통", "Food distribution"), (5000, 5199, "indus", "도매", "Wholesale"), (5200, 5999, "cons", "소매", "Retail"),
    (6000, 6199, "fin", "은행·금융", "Banks & finance"), (6200, 6299, "fin", "증권·자산운용", "Brokerage & asset management"),
    (6300, 6499, "fin", "보험", "Insurance"), (6500, 6599, "etc", "부동산", "Real estate"),
    (6700, 6799, "fin", "지주·투자회사", "Holding & investment companies"), (7000, 7099, "cons", "호텔·숙박", "Hotels & lodging"),
    (7200, 7299, "cons", "생활 서비스", "Personal services"), (7300, 7369, "indus", "비즈니스 서비스", "Business services"),
    (7370, 7379, "tech", "IT 서비스", "IT services"), (7380, 7399, "indus", "비즈니스 서비스", "Business services"),
    (7500, 7599, "cons", "자동차 서비스", "Auto services"), (7800, 7999, "cons", "엔터테인먼트", "Entertainment"),
    (8000, 8099, "health", "의료 서비스", "Health services"), (8200, 8299, "cons", "교육", "Education"),
    (8700, 8799, "indus", "엔지니어링·컨설팅", "Engineering & consulting"),
]
FUND_LABEL = ("etc", "ETF·펀드", "ETF / fund")


def sic_class(sic):
    """업종코드 → (묶음 id, 한글 설명, 영어 설명)"""
    if not sic:
        return "etc", "", ""
    s = int(sic)
    if s in EXACT:
        return EXACT[s]
    for lo, hi, g, d, de in RANGES:
        if lo <= s <= hi:
            return g, d, de
    return "etc", "", ""


SUFFIX = re.compile(r"\s+(INC|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|PLC|LP|L P|LLC|NV|N V|SA|S A|AG|SE|HLDGS|HOLDINGS|"
                    r"GROUP|COM|NEW|DEL|CL [A-C]|CLASS [A-C]|ADR|SPONSORED ADR|SHS|ORD|THE)\.?$", re.I)


def clean_name(name):
    # "NU HOLDINGS LTD/CAYMAN ISLANDS" → 슬래시 뒤 제거. 단 "M/I HOMES"처럼 이름 자체에 든 슬래시는 둔다
    n = re.sub(r"\s*/THE$", "", name or "", flags=re.I)  # "WENDY'S CO/THE"
    n = re.sub(r"(?<=[A-Za-z0-9.]{3})\s*/.*$", "", n)
    n = re.sub(r"[-\s]+(CL[\s-]?[A-Z]|CLASS[\s-]?[A-Z]|SP(ON)?(\s?ADR)?|ADR|REG|ORD)\b.*$", "", n, flags=re.I)  # "-CL A", "INC - CLASS A"
    n = re.sub(r"\s+-\s*([A-Z]{1,2})?$", "", n)  # "NUTANIX INC - A", 끝에 남은 "-"
    n = re.sub(r"[.,]", " ", n).strip()
    n = re.sub(r"\s+", " ", n)
    while True:
        m = SUFFIX.sub("", n)
        if m == n or not m:
            break
        n = m
    small = {"OF": "of", "AND": "&", "THE": "the", "FOR": "for"}
    words = [small.get(w.upper(), w.upper() if len(w) <= 3 or any(ch.isdigit() for ch in w) else w.capitalize())
             for w in n.split()]
    return " ".join(words) or name


def _post_figi(jobs, key):
    req = urllib.request.Request("https://api.openfigi.com/v3/mapping", data=json.dumps(jobs).encode(),
                                 headers={"Content-Type": "application/json", **({"X-OPENFIGI-APIKEY": key} if key else {})})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:  # 요청이 너무 많음: 1분 쉬고 다시
                time.sleep(61)
                continue
            raise
        except Exception:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("OpenFIGI 응답 없음")


def _pick(data):
    """같은 종목이 여러 거래소에 있으면 미국 대표 시세(exchCode US)를 고른다."""
    us = [d for d in data if d.get("exchCode") == "US"]
    return (us or data)[0]


def lookup(cusips, sec_get, log=print):
    """CUSIP 목록 → {cusip: {t: 티커, n: 이름, st: 종류, sic: 업종코드}}"""
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    # 처음 보는 번호 + 예전에 CUSIP 방식으로만 찾다가 실패한 해외 번호(CINS)
    todo = sorted({c for c in cusips if c not in cache or (not cache[c].get("t") and c[:1].isalpha() and not cache[c].get("x"))})
    if todo:
        key = os.environ.get("OPENFIGI_API_KEY")
        size, pause = (100, 0.3) if key else (10, 2.5)
        log(f"  새 종목 {len(todo)}개 티커 찾는 중 (OpenFIGI)")
        for i in range(0, len(todo), size):
            batch = todo[i:i + size]
            # 해외 법인 번호는 첫 글자가 알파벳인 CINS라서 따로 물어본다
            res = _post_figi([{"idType": "ID_CINS" if c[:1].isalpha() else "ID_CUSIP", "idValue": c} for c in batch], key)
            for c, r in zip(batch, res):
                if r.get("data"):
                    p = _pick(r["data"])
                    cache[c] = {"t": re.sub(r"[^A-Z0-9.\-]", "", (p.get("ticker") or "").replace("/", "-").upper()),
                                "n": p.get("name") or "",
                                "st": p.get("securityType2") or p.get("securityType") or ""}
                else:
                    cache[c] = {"t": "", "n": "", "st": ""}
                if c[:1].isalpha():
                    cache[c]["x"] = 1  # CINS로 이미 찾아봄
            time.sleep(pause)
    # 티커 → CIK → 업종코드 (아직 업종코드를 찾아보지 않은 종목만)
    need = [c for c in cusips if cache.get(c, {}).get("t") and "sic" not in cache[c] and cache[c].get("st") not in FUND_TYPES]
    if need:
        tick = {v["ticker"].upper(): v["cik_str"] for v in json.loads(sec_get("https://www.sec.gov/files/company_tickers.json")).values()}
        sics = {}
        log(f"  업종코드 찾는 중 (SEC, 최대 {len(need)}개 회사)")
        for c in need:
            t = cache[c]["t"]
            cik = tick.get(t) or tick.get(t.replace("-", ".")) or tick.get(t.split("-")[0])
            if not cik:
                cache[c]["sic"] = ""  # SEC 목록에 없는 티커: 다시 찾지 않음
                continue
            if cik not in sics:
                try:
                    sics[cik] = json.loads(sec_get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")).get("sic") or ""
                except Exception:
                    sics[cik] = ""
            cache[c]["sic"] = sics[cik]
    if todo or need:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(dict(sorted(cache.items())), ensure_ascii=False, indent=0), encoding="utf-8")
    return {c: cache.get(c, {}) for c in cusips}
