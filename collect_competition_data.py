"""
한국서부발전 AI 대기오염 공모전 데이터 수집 스크립트
공공데이터포털 Open API → parquet 저장 (data/raw/)

수집 대상:
  1. ASOS 시간별 기상      1360000/AsosHourlyInfoService/getWthrDataList               [JSON]
  2. 에어코리아 시간별 대기 (표준 OpenAPI는 최대 3개월) — 3년치는 download_airkorea_csv.py 사용
  3. TMS 5분 대기환경      B552522/AtmosphericEnvironmentService/getAtmosphericEnvironment [JSON]
  4. 발전실적 (월별)        B552522/pg/development/getDevelopment                        [XML]
  5. 대기오염물질 배출량    B552522/tms/airPollutants/getAirPollutants                  [XML]

사용법:
  python collect_competition_data.py [--mode test|full] [--targets asos,tms,gen,pollutants]
"""

import sys
import time
import argparse
import xml.etree.ElementTree as ET
import requests
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ─────────────────────────────────────────────
# 설정
# ─────────────────────────────────────────────
SERVICE_KEY = "f6aee0670dc9c7336f4c7b2f95d05f514510fa7b6ba93dd6e715cb06cee0506e"
RAW_DIR = Path("data/raw")
TIMEOUT = 30
RETRY_COUNT = 3
RETRY_DELAY = 5
REQUEST_DELAY = 0.3

# PDF 명세서 첨부 기준
#  - 태안에는 ASOS 유인관서가 없어 가장 가까운 서산(129)을 사용
#  - 130은 울진(태안 아님)이라 사용자 원안에서 정정
ASOS_STATIONS = {
    "서산(태안인근)": 129,
    "수원": 119,
    "인천": 112,
    "군산": 140,
}

# 에어코리아 시간별 3년치 데이터는 표준 API 최대 3개월 한계로
# 별도 스크립트 download_airkorea_csv.py(에어코리아 최종확정자료 ZIP)에서 처리.
# 표준 측정소명: 태안읍 / 평택항 / 검단 / 신풍동
AIRKOREA_STATIONS = ["태안읍", "평택항", "검단", "신풍동"]

TMS_PLANTS = {
    "태안1호기":  "8611", "태안2호기":  "8612", "태안3호기":  "8613", "태안4호기":  "8614",
    "태안5호기":  "8615", "태안6호기":  "8616", "태안7호기":  "8617", "태안8호기":  "8618",
    "태안9호기":  "8619", "태안10호기": "861A",
    "서인천1호기": "8751", "서인천2호기": "8752", "서인천3호기": "8753", "서인천4호기": "8754",
    "서인천5호기": "8755", "서인천6호기": "8756", "서인천7호기": "8757", "서인천8호기": "8758",
    "평택2CC#1":  "851A", "평택2CC#2":  "851B",
    "군산1호기":  "8901", "군산2호기":  "8902",
}


# ─────────────────────────────────────────────
# 공통 유틸리티
# ─────────────────────────────────────────────

def request_with_retry(url: str, params: dict, label: str = "") -> requests.Response | None:
    """3회 재시도 + 지수 대기 (429는 60초 대기)"""
    last_err = None
    for attempt in range(1, RETRY_COUNT + 1):
        try:
            resp = requests.get(url, params=params, timeout=TIMEOUT)
            if resp.ok:
                return resp
            if resp.status_code == 429:
                wait = 60 * attempt
                print(f"      ⏳ [{label}] 429 rate limit, {wait}초 대기 후 재시도 ({attempt}/{RETRY_COUNT})")
                time.sleep(wait)
                last_err = f"HTTP 429: {resp.text[:100]}"
                continue
            last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
        except requests.RequestException as e:
            last_err = str(e)
        if attempt < RETRY_COUNT:
            time.sleep(RETRY_DELAY * attempt)
    print(f"      ❌ [{label}] 3회 실패: {last_err}")
    return None


def chunk_months(start: datetime, end: datetime):
    """[start, end] 사이를 월 단위로 (chunk_start, chunk_end) yield"""
    cur = start.replace(day=1)
    while cur <= end:
        if cur.month == 12:
            month_end = cur.replace(year=cur.year, month=12, day=31)
        else:
            month_end = cur.replace(month=cur.month + 1, day=1) - timedelta(days=1)
        yield max(cur, start), min(month_end, end)
        cur = month_end + timedelta(days=1)


def save_and_report(df: pd.DataFrame, filename: str) -> None:
    """parquet 저장 + 행수/컬럼/결측률 출력"""
    path = RAW_DIR / filename
    if df.empty:
        print(f"  ⚠ {path}: 데이터 없음 (저장 안 함)")
        return
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    print(f"\n  ✅ 저장: {path}")
    print(f"     행수: {len(df):,}  컬럼수: {len(df.columns)}")
    print(f"     컬럼: {list(df.columns)}")
    null_rate = (df.isnull().sum() / len(df) * 100).round(2)
    nz = null_rate[null_rate > 0].sort_values(ascending=False)
    if not nz.empty:
        top = nz.head(8).to_dict()
        more = "" if len(nz) <= 8 else f" (+{len(nz)-8}컬럼)"
        print(f"     결측률(%): {top}{more}")
    else:
        print(f"     결측 없음")


# ─────────────────────────────────────────────
# 1. ASOS 시간별 기상
# ─────────────────────────────────────────────

def collect_asos_hourly(start: datetime, end: datetime) -> pd.DataFrame:
    print(f"\n[1] ASOS 시간별 기상 ({start:%Y-%m-%d} ~ {end:%Y-%m-%d})")
    url = "https://apis.data.go.kr/1360000/AsosHourlyInfoService/getWthrDataList"

    all_items = []
    for stn_nm, stn_id in ASOS_STATIONS.items():
        print(f"  관측소: {stn_nm} ({stn_id})")
        for cs, ce in chunk_months(start, end):
            page = 1
            while page <= 50:
                params = {
                    "serviceKey": SERVICE_KEY,
                    "pageNo": page,
                    "numOfRows": 999,
                    "dataType": "JSON",
                    "dataCd": "ASOS",
                    "dateCd": "HR",
                    "startDt": cs.strftime("%Y%m%d"),
                    "startHh": "00",
                    "endDt":   ce.strftime("%Y%m%d"),
                    "endHh":   "23",
                    "stnIds":  stn_id,
                }
                resp = request_with_retry(url, params, label=f"ASOS-{stn_nm}-{cs:%Y%m}-p{page}")
                if resp is None:
                    break
                try:
                    j = resp.json()
                    body = j["response"]["body"]
                    items_raw = body.get("items") or {}
                    items = items_raw.get("item", []) if isinstance(items_raw, dict) else items_raw
                    if isinstance(items, dict):
                        items = [items]
                    if not items:
                        break
                    all_items.extend(items)
                    total = int(body.get("totalCount", 0))
                    if page == 1:
                        print(f"    {cs:%Y-%m}: total={total:,}, +{len(items)}건")
                    if page * 999 >= total:
                        break
                    page += 1
                    time.sleep(REQUEST_DELAY)
                except (KeyError, ValueError, TypeError) as e:
                    print(f"    {cs:%Y-%m} 파싱오류: {e}")
                    break

    df = pd.DataFrame(all_items) if all_items else pd.DataFrame()
    return df


# ─────────────────────────────────────────────
# 2. 에어코리아 시간별 대기오염
#    표준 OpenAPI(B552584/ArpltnInforInqireSvc)는 dataTerm 최대 3MONTH로 3년치 불가.
#    → 에어코리아 최종확정자료(연도별 ZIP)를 download_airkorea_csv.py 로 수집하세요.
# ─────────────────────────────────────────────

def collect_airkorea_hourly(start: datetime, end: datetime) -> pd.DataFrame:
    print(f"\n[2] 에어코리아 시간별 — 표준 API로는 3년치 불가")
    print("    → 별도 스크립트 사용:")
    print("      python download_airkorea_csv.py --years 2022 2023 2024")
    return pd.DataFrame()


# ─────────────────────────────────────────────
# 3. TMS 5분 대기환경
# ─────────────────────────────────────────────

def collect_tms_5min(start: datetime, end: datetime, plants: dict | None = None) -> pd.DataFrame:
    print(f"\n[3] TMS 5분 대기환경 ({start:%Y-%m-%d} ~ {end:%Y-%m-%d})")
    url = "https://apis.data.go.kr/B552522/AtmosphericEnvironmentService/getAtmosphericEnvironment"

    plants = plants if plants is not None else TMS_PLANTS

    all_items = []
    for plant_nm, plant_cd in plants.items():
        print(f"  발전소: {plant_nm} ({plant_cd})")
        for cs, ce in chunk_months(start, end):
            page = 1
            collected_for_chunk = 0
            while page <= 200:
                params = {
                    "serviceKey": SERVICE_KEY,
                    "pageNo": page,
                    "numOfRows": 100,
                    "fromDate": cs.strftime("%Y-%m-%d"),
                    "toDate":   ce.strftime("%Y-%m-%d"),
                    "type":     "json",
                    "plantAtms": plant_cd,
                    "clsf_cd":   "A0",
                }
                resp = request_with_retry(url, params, label=f"TMS-{plant_nm}-{cs:%Y%m}-p{page}")
                if resp is None:
                    break
                try:
                    j = resp.json()
                    code = j["response"]["header"]["resultCode"]
                    if code != "00":
                        if code == "03":  # 데이터 없음
                            pass
                        else:
                            msg = j["response"]["header"].get("resultMsg", "")
                            print(f"    {cs:%Y-%m} p{page} {code} {msg}")
                        break
                    items = j["response"]["body"].get("items", [])
                    if isinstance(items, dict):
                        items = items.get("item", [])
                    if isinstance(items, dict):
                        items = [items]
                    if not items:
                        break
                    all_items.extend(items)
                    collected_for_chunk += len(items)
                    total = int(j["response"]["body"].get("totalCount", 0))
                    if page * 100 >= total:
                        break
                    page += 1
                    time.sleep(REQUEST_DELAY)
                except (KeyError, ValueError) as e:
                    print(f"    {cs:%Y-%m} p{page} 파싱오류: {e}")
                    break
            print(f"    {cs:%Y-%m}: +{collected_for_chunk:,}건")

    df = pd.DataFrame(all_items) if all_items else pd.DataFrame()
    return df


# ─────────────────────────────────────────────
# 4. 발전실적 (월별)
#    오퍼레이션: B552522/pg/development/getDevelopment
#    필수: startDate(YYYYMM), endDate(YYYYMM), mode (monthly|daily)
#    응답: XML 전용
# ─────────────────────────────────────────────

def collect_generation(start: datetime, end: datetime) -> pd.DataFrame:
    print(f"\n[4] 발전실적 ({start:%Y%m} ~ {end:%Y%m}, monthly)")
    url = "https://apis.data.go.kr/B552522/pg/development/getDevelopment"

    all_items = []
    for cs, ce in chunk_months(start, end):
        print(f"  {cs:%Y-%m} 수집 중...")
        page = 1
        while page <= 200:
            params = {
                "serviceKey": SERVICE_KEY,
                "pageNo": page,
                "numOfRows": 100,
                "startDate": cs.strftime("%Y%m"),
                "endDate":   ce.strftime("%Y%m"),
                "mode":      "monthly",
            }
            resp = request_with_retry(url, params, label=f"GEN-{cs:%Y%m}-p{page}")
            if resp is None:
                break
            try:
                root = ET.fromstring(resp.content)
                code = root.findtext("./header/resultCode", "")
                if code != "00":
                    msg = root.findtext("./header/resultMsg", "")
                    print(f"    p{page} {code} {msg}")
                    break
                items = [{c.tag: c.text for c in item} for item in root.findall("./body/items/item")]
                if not items:
                    break
                all_items.extend(items)
                total = int(root.findtext("./body/totalCount", "0") or "0")
                if page == 1:
                    print(f"    total={total:,}, +{len(items)}건")
                if page * 100 >= total:
                    break
                page += 1
                time.sleep(REQUEST_DELAY)
            except (ET.ParseError, KeyError) as e:
                print(f"    p{page} 파싱오류: {e}")
                break

    df = pd.DataFrame(all_items) if all_items else pd.DataFrame()
    return df


# ─────────────────────────────────────────────
# 5. 대기오염물질 배출량 현황 (B552522/tms/airPollutants)
#    오퍼레이션: tms/airPollutants/getAirPollutants
#    필수: startDate(YYYYMMDD), endDate(YYYYMMDD), 선택: genNm (ta/py/wi)
#    응답: XML 전용 / 발전소 단위(태안 ta, 평택 py, 서인천 wi)
#    참고: 응답에서 발전소명 필드가 'genNm'(태안)와 'genName'(평택/서인천)으로 불일치
# ─────────────────────────────────────────────

AIR_POLLUTANTS_PLANTS = {
    "태안":   "ta",
    "평택":   "py",
    "서인천": "wi",
}


def collect_air_pollutants(start: datetime, end: datetime) -> pd.DataFrame:
    print(f"\n[5] 대기오염물질 배출량 현황 ({start:%Y-%m-%d} ~ {end:%Y-%m-%d})")
    url = "https://apis.data.go.kr/B552522/tms/airPollutants/getAirPollutants"

    all_items = []
    for plant_label, gen_cd in AIR_POLLUTANTS_PLANTS.items():
        print(f"  발전소: {plant_label} (genNm={gen_cd})")
        for cs, ce in chunk_months(start, end):
            page = 1
            collected_for_chunk = 0
            while page <= 200:
                params = {
                    "serviceKey": SERVICE_KEY,
                    "pageNo":    page,
                    "numOfRows": 100,
                    "startDate": cs.strftime("%Y%m%d"),
                    "endDate":   ce.strftime("%Y%m%d"),
                    "genNm":     gen_cd,
                }
                resp = request_with_retry(url, params, label=f"PLT-{plant_label}-{cs:%Y%m}-p{page}")
                if resp is None:
                    break
                try:
                    root = ET.fromstring(resp.content)
                except ET.ParseError as e:
                    print(f"    {cs:%Y-%m} p{page} XML 파싱 실패: {e}")
                    break

                code = root.findtext("./header/resultCode", "")
                if code != "00":
                    msg = root.findtext("./header/resultMsg", "")
                    print(f"    {cs:%Y-%m} p{page} {code} {msg}")
                    break

                items = [{c.tag: c.text for c in item} for item in root.findall("./body/items/item")]
                if not items:
                    break
                all_items.extend(items)
                collected_for_chunk += len(items)
                total = int(root.findtext("./body/totalCount", "0") or "0")
                if page == 1:
                    print(f"    {cs:%Y-%m}: total={total:,}, +{len(items)}건")
                if page * 100 >= total:
                    break
                page += 1
                time.sleep(REQUEST_DELAY)

    df = pd.DataFrame(all_items) if all_items else pd.DataFrame()
    # API 버그 보정: genNm / genName 두 컬럼을 하나로 통합
    if not df.empty and {"genNm", "genName"}.issubset(df.columns):
        df["genNm"] = df["genNm"].fillna(df["genName"])
        df = df.drop(columns=["genName"])
    return df


# ─────────────────────────────────────────────
# 메인
# ─────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["test", "full"], default="test",
                    help="test: 작은 범위 검증 / full: 2022~2024 전체")
    ap.add_argument("--targets", default="asos,airkorea,tms,gen,pollutants",
                    help="수집할 소스 (콤마구분: asos,airkorea,tms,gen,pollutants)")
    ap.add_argument("--start", default=None,
                    help="검색 시작일 (YYYYMMDD)")
    ap.add_argument("--end", default=None,
                    help="검색 종료일 (YYYYMMDD)")
    args = ap.parse_args()

    if args.start or args.end:
        if not args.start or not args.end:
            raise SystemExit("Both --start and --end must be provided together.")
        start = datetime.strptime(args.start, "%Y%m%d")
        end = datetime.strptime(args.end, "%Y%m%d")
        tms_plants = TMS_PLANTS
        suffix = f"{args.start}_{args.end}"
    elif args.mode == "test":
        start = datetime(2024, 12, 1)
        end   = datetime(2024, 12, 7)
        tms_plants = {"태안1호기": "8611", "서인천1호기": "8751"}
        suffix = "test_2024_12"
    else:
        start = datetime(2022, 1, 1)
        end   = datetime(2024, 12, 31)
        tms_plants = TMS_PLANTS
        suffix = "2022_2024"

    targets = [t.strip() for t in args.targets.split(",")]

    print("=" * 60)
    print(f"한국서부발전 공모전 데이터 수집 ({args.mode.upper()} 모드)")
    print(f"기간: {start:%Y-%m-%d} ~ {end:%Y-%m-%d}")
    print(f"대상: {targets}")
    print(f"저장 경로: {RAW_DIR.resolve()}")
    print("=" * 60)

    if "asos" in targets:
        df = collect_asos_hourly(start, end)
        save_and_report(df, f"asos_hourly_{suffix}.parquet")

    if "airkorea" in targets:
        df = collect_airkorea_hourly(start, end)
        save_and_report(df, f"airkorea_hourly_{suffix}.parquet")

    if "tms" in targets:
        df = collect_tms_5min(start, end, plants=tms_plants)
        save_and_report(df, f"tms_raw_{suffix}.parquet")

    if "gen" in targets:
        df = collect_generation(start, end)
        save_and_report(df, f"gen_raw_{suffix}.parquet")

    if "pollutants" in targets:
        df = collect_air_pollutants(start, end)
        save_and_report(df, f"pollutants_raw_{suffix}.parquet")

    print("\n" + "=" * 60)
    print("수집 완료")


if __name__ == "__main__":
    main()
