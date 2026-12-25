import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import requests

KST = ZoneInfo("Asia/Seoul")

TRADE_KEY = unquote(os.environ.get("MOLIT_TRADE_API_KEY", "").strip())
RENT_KEY = unquote(os.environ.get("MOLIT_RENT_API_KEY", "").strip())

BASE_REGIONS = {
    "서울 강동구": "11740",
    "경기 하남시": "41450",
    "서울 송파구": "11710",
    "경기 남양주시(덕소)": "41360",
}

# 시군구 전체가 아니라 와부읍(덕소 생활권)만 수집할 때의 법정동 필터
REGION_DONGS = {
    "경기 남양주시(덕소)": {"와부읍 덕소리", "와부읍 도곡리", "와부읍 팔당리", "와부읍 월문리", "와부읍 율석리"},
}

# 추가 추적 단위 (data/my_apartments.json 의 '내 아파트'·'보유 아파트')
# 기본 지역(강동·송파·하남·남양주 덕소)의 59~113㎡ 범위 밖이거나 다른 광역시(울산 북구)여도 아래 단지·면적 구간은 계속 수집한다.
# 기존 231곳 목록/trades 기록과는 무관하게 '내 아파트'·'보유 아파트' 탭에서만 조회한다.
TRACKED_UNITS = [
    {"region": "서울 강동구", "lawd_cd": "11740", "apt": "강동리엔파크14단지", "area_min": 47.0, "area_max": 52.0},
    {"region": "울산 북구", "lawd_cd": "31200", "apt": "드림인시티에일린의뜰1차", "area_min": 82.0, "area_max": 87.0},
]


def in_scope(region_name, apt, area):
    """기본 지역은 59~113㎡, 추가 추적 단위는 지정 면적 구간을 수집한다."""
    apt_clean = (apt or "").strip()
    for unit in TRACKED_UNITS:
        if apt_clean == unit["apt"] and unit["area_min"] <= area <= unit["area_max"]:
            return True
    return region_name in BASE_REGIONS and 59.0 <= area <= 113.0

TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
RENT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
NUM_OF_ROWS = 1000


def parse_int(text):
    if not text:
        return None
    digits = re.sub(r"[^0-9]", "", text)
    return int(digits) if digits else None


def parse_float(text):
    if not text:
        return None
    try:
        return float(text.strip())
    except ValueError:
        return None


def target_months(months_back=12):
    """이번 달을 포함해 최근 months_back개월(기본 12개월)의 YYYYMM 목록."""
    now = datetime.now(KST)
    out = []
    y, m = now.year, now.month
    for _ in range(months_back):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return sorted(out)


def mask_key(text, key):
    if not text:
        return ""
    if key:
        text = text.replace(key, "***")
    return re.sub(r"(serviceKey=)[^&\s]+", r"\1***", text)


def fetch_items(url, service_key, lawd_cd, deal_ymd):
    rows = []
    page_no = 1

    while True:
        params = {
            "serviceKey": service_key,
            "LAWD_CD": lawd_cd,
            "DEAL_YMD": deal_ymd,
            "numOfRows": NUM_OF_ROWS,
            "pageNo": page_no,
        }
        res = None
        last_err = None
        for attempt in range(1, 5):
            try:
                res = requests.get(
                    url,
                    params=params,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; gangdong-hanam-tracker/1.0)"},
                    timeout=30,
                )
                break
            except requests.RequestException as err:
                last_err = err
                if attempt < 4:
                    time.sleep(2 * attempt)
        if res is None:
            raise RuntimeError(
                f"MOLIT request failed after retries ({url.rsplit('/', 1)[-1]}, LAWD_CD={lawd_cd}, DEAL_YMD={deal_ymd}): {last_err}"
            )
        if not res.ok:
            snippet = mask_key(res.text[:500].strip(), service_key)
            raise RuntimeError(
                f"MOLIT HTTP {res.status_code} ({url.rsplit('/', 1)[-1]}, LAWD_CD={lawd_cd}, DEAL_YMD={deal_ymd}): "
                f"{snippet or res.reason}"
            )

        root = ET.fromstring(res.text)

        # API 에러 코드 확인
        result_code = root.findtext(".//resultCode")
        if result_code and result_code not in ("00", "000"):
            result_msg = root.findtext(".//resultMsg") or "Unknown error"
            raise RuntimeError(
                f"MOLIT API Error ({result_code}, LAWD_CD={lawd_cd}, DEAL_YMD={deal_ymd}): {result_msg}"
            )

        batch = [
            {child.tag: (child.text or "").strip() for child in item}
            for item in root.findall(".//item")
        ]
        rows.extend(batch)

        total_count = parse_int(root.findtext(".//totalCount"))
        if not batch or total_count is None or len(rows) >= total_count:
            break
        page_no += 1

    return rows


def main():
    if not TRADE_KEY or not RENT_KEY:
        raise RuntimeError("MOLIT_TRADE_API_KEY 또는 MOLIT_RENT_API_KEY 시크릿이 비어 있습니다.")

    regions = dict(BASE_REGIONS)
    for unit in TRACKED_UNITS:
        regions.setdefault(unit["region"], unit["lawd_cd"])
    extra_raw = os.environ.get("EXTRA_REGIONS_JSON", "").strip()
    if extra_raw:
        regions.update(json.loads(extra_raw))

    os.makedirs("data", exist_ok=True)
    history_path = "data/trades_history.json"
    if os.path.exists(history_path):
        with open(history_path, "r", encoding="utf-8") as f:
            history = json.load(f)
    else:
        history = {"updated_at": None, "records": []}

    existing_map = {r["key"]: r for r in history.get("records", []) if "key" in r}

    for ym in target_months():
        for region_name, lawd_cd in regions.items():
            # 1. 매매 실거래 (해제 거래 제외)
            for item in fetch_items(TRADE_URL, TRADE_KEY, lawd_cd, ym):
                if (item.get("cdealType") or "").strip().upper() == "O":
                    continue
                area = parse_float(item.get("excluUseAr"))
                price = parse_int(item.get("dealAmount"))
                apt = item.get("aptNm", "")
                if area is None or price is None or not in_scope(region_name, apt, area):
                    continue
                dong = item.get("umdNm", "")
                if region_name in REGION_DONGS and dong not in REGION_DONGS[region_name]:
                    continue
                day = item.get("dealDay", "1").zfill(2)
                floor = item.get("floor", "")
                deal_date = f"{ym[:4]}-{ym[4:6]}-{day}"
                key = f"trade|{lawd_cd}|{apt}|{dong}|{area}|{floor}|{deal_date}|{price}"
                existing_map[key] = {
                    "key": key,
                    "type": "trade",
                    "region": region_name,
                    "lawd_cd": lawd_cd,
                    "apt": apt,
                    "dong": dong,
                    "area_m2": area,
                    "floor": floor,
                    "build_year": parse_int(item.get("buildYear")),
                    "deal_date": deal_date,
                    "price_manwon": price,
                }

            # 2. 전세 실거래 (월세 제외: monthlyRent == 0)
            for item in fetch_items(RENT_URL, RENT_KEY, lawd_cd, ym):
                monthly = parse_int(item.get("monthlyRent")) or 0
                if monthly > 0:
                    continue
                area = parse_float(item.get("excluUseAr"))
                deposit = parse_int(item.get("deposit"))
                apt = item.get("aptNm", "")
                if area is None or deposit is None or not in_scope(region_name, apt, area):
                    continue
                dong = item.get("umdNm", "")
                if region_name in REGION_DONGS and dong not in REGION_DONGS[region_name]:
                    continue
                day = item.get("dealDay", "1").zfill(2)
                floor = item.get("floor", "")
                deal_date = f"{ym[:4]}-{ym[4:6]}-{day}"
                key = f"jeonse|{lawd_cd}|{apt}|{dong}|{area}|{floor}|{deal_date}|{deposit}"
                existing_map[key] = {
                    "key": key,
                    "type": "jeonse",
                    "region": region_name,
                    "lawd_cd": lawd_cd,
                    "apt": apt,
                    "dong": dong,
                    "area_m2": area,
                    "floor": floor,
                    "build_year": parse_int(item.get("buildYear")),
                    "deal_date": deal_date,
                    "price_manwon": deposit,
                }

    records = sorted(existing_map.values(), key=lambda x: x["deal_date"], reverse=True)
    output = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "records": records,
    }
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
