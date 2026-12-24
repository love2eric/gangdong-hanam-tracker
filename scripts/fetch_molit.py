import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import requests

TRADE_KEY = os.environ.get("MOLIT_TRADE_API_KEY", "").strip()
RENT_KEY = os.environ.get("MOLIT_RENT_API_KEY", "").strip()

BASE_REGIONS = {
    "서울 강동구": "11740",
    "경기 하남시": "41450",
}

TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
RENT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"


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


def target_months():
    now = datetime.now()
    prev = now.replace(day=1) - timedelta(days=1)
    return sorted({prev.strftime("%Y%m"), now.strftime("%Y%m")})


def fetch_items(url, service_key, lawd_cd, deal_ymd):
    params = {
        "serviceKey": service_key,
        "LAWD_CD": lawd_cd,
        "DEAL_YMD": deal_ymd,
        "numOfRows": 1000,
        "pageNo": 1,
    }
    res = requests.get(url, params=params, timeout=30)
    res.raise_for_status()
    root = ET.fromstring(res.text)

    # API 에러 코드 확인
    result_code = root.findtext(".//resultCode")
    if result_code and result_code not in ("00", "000"):
        result_msg = root.findtext(".//resultMsg") or "Unknown error"
        raise RuntimeError(f"MOLIT API Error ({result_code}): {result_msg}")

    rows = []
    for item in root.findall(".//item"):
        row = {child.tag: (child.text or "").strip() for child in item}
        rows.append(row)
    return rows


def main():
    if not TRADE_KEY or not RENT_KEY:
        raise RuntimeError("MOLIT_TRADE_API_KEY 또는 MOLIT_RENT_API_KEY 시크릿이 비어 있습니다.")

    regions = dict(BASE_REGIONS)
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
            # 1. 매매 실거래
            for item in fetch_items(TRADE_URL, TRADE_KEY, lawd_cd, ym):
                area = parse_float(item.get("excluUseAr"))
                price = parse_int(item.get("dealAmount"))
                if area is None or price is None or not (59.0 <= area <= 113.0):
                    continue
                apt = item.get("aptNm", "")
                dong = item.get("umdNm", "")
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
                if area is None or deposit is None or not (59.0 <= area <= 113.0):
                    continue
                apt = item.get("aptNm", "")
                dong = item.get("umdNm", "")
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
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "records": records,
    }
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
