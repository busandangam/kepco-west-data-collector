"""
한국서부발전 환경·발전 데이터 수집 스크립트
공공데이터포털 Open API → CSV 저장 (output_data/)

수집 대상:
  1. 서부발전 대기환경 (5분)    B552522/AtmosphericEnvironmentService/getAtmosphericEnvironment
  2. 서부발전 발전실적 (월별)   B552522/pg/development/getDevelopment              [XML]
  3. 서부발전 연료소비 (월별)   B552522/pg/fuelConsumption/getFuelConsumption      [XML]
  4. 에어코리아 시도별 실시간   B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty
  5. 기상청 ASOS 일별           1360000/AsosDalyInfoService/getWthrDataList

* 모두 작동 확인됨. 2022~2024 풀 수집은 collect_competition_data.py 사용.

사용법:
  python kepco_west_data_collector.py
"""

import argparse
import os
import sys
import time
import json
import requests
import pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

# Windows 터미널 UTF-8 출력
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ─────────────────────────────────────────────
# 설정
# ─────────────────────────────────────────────
CONFIG = {
    "SERVICE_KEY": "f6aee0670dc9c7336f4c7b2f95d05f514510fa7b6ba93dd6e715cb06cee0506e",
    "OUTPUT_DIR": "./output_data",
    "PAGE_SIZE": 100,
    "MAX_PAGES": 500,
    "REQUEST_DELAY": 0.5,
    "TIMEOUT": 30,
}

# 서부발전 대기환경 발전소 코드 (API 명세서 코드표 기준)
PLANT_ATMS_CODES = {
    "태안1호기":  "8611", "태안2호기":  "8612", "태안3호기":  "8613", "태안4호기":  "8614",
    "태안5호기":  "8615", "태안6호기":  "8616", "태안7호기":  "8617", "태안8호기":  "8618",
    "태안9호기":  "8619", "태안10호기": "861A",
    "서인천1호기": "8751", "서인천2호기": "8752", "서인천3호기": "8753", "서인천4호기": "8754",
    "서인천5호기": "8755", "서인천6호기": "8756", "서인천7호기": "8757", "서인천8호기": "8758",
    "평택2CC#1":  "851A", "평택2CC#2":  "851B",
    "군산1호기":  "8901", "군산2호기":  "8902",
}

# 에어코리아 수집 시도 (서부발전 주요 발전소 인근)
AIRKOREA_SIDO_LIST = ["충남", "인천", "전북"]

# 기상청 ASOS 수집 기상 관측소 (서부발전 발전소 인근)
# 129: 서산(태안 인근), 140: 군산, 112: 인천, 201: 보령
ASOS_STN_LIST = [129, 140, 112, 201]


# ─────────────────────────────────────────────
# 공통 유틸리티
# ─────────────────────────────────────────────

def ensure_output_dir():
    os.makedirs(CONFIG["OUTPUT_DIR"], exist_ok=True)


def save_csv(df: pd.DataFrame, filename: str):
    path = os.path.join(CONFIG["OUTPUT_DIR"], filename)
    df.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"  → 저장 완료: {path}  ({len(df):,}행)")


def fetch_page(url: str, params: dict) -> dict | None:
    try:
        resp = requests.get(url, params=params, timeout=CONFIG["TIMEOUT"])
        if not resp.ok:
            print(f"  [오류] HTTP {resp.status_code}. 응답 body:\n{resp.text[:800]}")
            resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            print(f"  [경고] JSON 파싱 실패. 응답 (앞 500자):\n{resp.text[:500]}")
            return None
    except requests.RequestException as e:
        print(f"  [오류] 요청 실패: {e}")
        return None


def extract_items(raw: dict) -> list[dict]:
    """
    공공데이터포털 응답에서 items 추출.
    구조 A: response > body > items > item  (일반 패턴)
    구조 B: response > body > items         (에어코리아 — items가 바로 리스트)
    """
    try:
        body = raw["response"]["body"]
        items = body.get("items", {})
        if not items:
            return []
        # 구조 B: items 자체가 리스트
        if isinstance(items, list):
            return items
        # 구조 A: items 안에 item 키
        item = items.get("item", [])
        if isinstance(item, dict):
            return [item]
        return item if isinstance(item, list) else []
    except (KeyError, TypeError) as e:
        print(f"  [경고] 응답 파싱 오류: {e}")
        print(f"  raw (앞 800자):\n{json.dumps(raw, ensure_ascii=False)[:800]}")
        return []


def get_total_count(raw: dict) -> int:
    try:
        return int(raw["response"]["body"]["totalCount"])
    except (KeyError, TypeError, ValueError):
        return 0


def fetch_all_pages(url: str, base_params: dict, label: str = "") -> list[dict]:
    all_items = []
    page = 1
    total = None

    while page <= CONFIG["MAX_PAGES"]:
        params = {**base_params, "pageNo": page, "numOfRows": CONFIG["PAGE_SIZE"]}
        print(f"  [{label}] p{page}...", end="", flush=True)
        raw = fetch_page(url, params)

        if raw is None:
            print(" 실패")
            break

        items = extract_items(raw)
        if total is None:
            total = get_total_count(raw)
            print(f" total={total:,}", end="")

        if not items:
            print(" 데이터 없음")
            break

        all_items.extend(items)
        print(f" +{len(items)}건")

        if total and len(all_items) >= total:
            break

        page += 1
        time.sleep(CONFIG["REQUEST_DELAY"])

    return all_items


def fetch_all_xml_pages(url: str, base_params: dict, label: str = "") -> list[dict]:
    """XML 응답 페이지네이터. resultCode '00'이 아니면 중단, item 노드를 dict 리스트로 반환."""
    all_items = []
    page = 1
    total = None

    while page <= CONFIG["MAX_PAGES"]:
        params = {**base_params, "pageNo": page, "numOfRows": CONFIG["PAGE_SIZE"]}
        print(f"  [{label}] p{page}...", end="", flush=True)

        try:
            resp = requests.get(url, params=params, timeout=CONFIG["TIMEOUT"])
        except requests.RequestException as e:
            print(f" 요청 실패: {e}")
            break

        if not resp.ok:
            print(f" HTTP {resp.status_code}: {resp.text[:200]}")
            break

        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as e:
            print(f" XML 파싱 실패: {e} / 응답: {resp.text[:200]}")
            break

        result_code = root.findtext("./header/resultCode", default="")
        if result_code != "00":
            result_msg = root.findtext("./header/resultMsg", default="")
            print(f" {result_code} {result_msg}")
            break

        items = [
            {child.tag: child.text for child in item}
            for item in root.findall("./body/items/item")
        ]

        if total is None:
            try:
                total = int(root.findtext("./body/totalCount", default="0") or "0")
            except ValueError:
                total = 0
            print(f" total={total:,}", end="")

        if not items:
            print(" 데이터 없음")
            break

        all_items.extend(items)
        print(f" +{len(items)}건")

        if total and len(all_items) >= total:
            break

        page += 1
        time.sleep(CONFIG["REQUEST_DELAY"])

    return all_items


# ─────────────────────────────────────────────
# 1. 서부발전 대기환경 데이터 (5분 간격)
#    오퍼레이션: AtmosphericEnvironmentService/getAtmosphericEnvironment
#    필수 파라미터: serviceKey, type, plantAtms, fromDate(YYYY-MM-DD), toDate, clsf_cd
# ─────────────────────────────────────────────

def collect_atmos_env(start_date: str, end_date: str) -> pd.DataFrame:
    """
    start_date / end_date: 'YYYYMMDD' 형식
    API 명세서 날짜 형식(YYYY-MM-DD)으로 내부 변환 후 전송.
    PLANT_ATMS_CODES 의 전 발전소를 순차 수집 후 합산 반환.
    """
    print("\n[1] 서부발전 대기환경 데이터 수집 시작")
    url = "https://apis.data.go.kr/B552522/AtmosphericEnvironmentService/getAtmosphericEnvironment"

    # API 명세서 요구 날짜 형식: YYYY-MM-DD
    from_dt = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    to_dt   = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"

    all_items = []
    for plant_nm, plant_code in PLANT_ATMS_CODES.items():
        print(f"  발전소: {plant_nm} ({plant_code})")
        params = {
            "serviceKey": CONFIG["SERVICE_KEY"],
            "type":       "json",
            "plantAtms":  plant_code,
            "fromDate":   from_dt,
            "toDate":     to_dt,
            "clsf_cd":    "A0",
        }
        items = fetch_all_pages(url, params, label=f"대기환경-{plant_nm}")
        all_items.extend(items)
        time.sleep(CONFIG["REQUEST_DELAY"])

    if not all_items:
        print("  수집된 데이터 없음")
        return pd.DataFrame()

    df = pd.DataFrame(all_items)
    print(f"  원본 컬럼: {list(df.columns)}")

    rename_map = {
        "pwst_cd":           "발전소코드",
        "prcs_ymd":          "처리일자(UTC)",
        "comm_line_stts_cd": "통신회선상태코드",
        "cbmx_dnst":         "CO농도(ppm)",
        "cbmx_ehqty":        "CO배출량",
        "dust_dnst":         "먼지농도(mg/Sm3)",
        "dust_ehqty":        "먼지배출량",
        "flow":              "유량(Sm3/hr)",
        "nox_dnst":          "NOx농도(ppm)",
        "nox_ehqty":         "NOx배출량",
        "oxyg_dnst":         "O2농도(%)",
        "sox_dnst":          "SOx농도(ppm)",
        "sox_ehqty":         "SOx배출량",
        "velo":              "유속(m/s)",
        "tp":                "온도(℃)",
        "gen_pout":          "발전출력(MW)",
        "docm_type_cd":      "자료유형코드",
        "rep_code":          "표준코드",
        "info_sn":           "정보일련번호",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    # mail_f 는 명세서상 미사용 컬럼이므로 제거
    df = df.drop(columns=["mail_f"], errors="ignore")

    save_csv(df, "01_서부발전_대기환경데이터.csv")
    return df


# ─────────────────────────────────────────────
# 2. 서부발전 발전실적 (월별)
#    오퍼레이션: pg/development/getDevelopment
#    필수: startDate(YYYYMM), endDate(YYYYMM), mode(monthly|daily)
#    응답: XML 전용 / 개발계정 일일 트래픽 100건
# ─────────────────────────────────────────────

def collect_generation_performance(start_ym: str, end_ym: str) -> pd.DataFrame:
    """
    start_ym / end_ym: YYYYMM 형식 (monthly 모드)
    """
    print("\n[2] 서부발전 발전 실적 수집 시작")
    url = "https://apis.data.go.kr/B552522/pg/development/getDevelopment"

    params = {
        "serviceKey": CONFIG["SERVICE_KEY"],
        "startDate":  start_ym,
        "endDate":    end_ym,
        "mode":       "monthly",
    }
    items = fetch_all_xml_pages(url, params, label=f"발전실적-{start_ym}~{end_ym}")

    if not items:
        print("  수집된 데이터 없음")
        return pd.DataFrame()

    df = pd.DataFrame(items)
    rename_map = {
        "date":   "연월",
        "genNm":  "발전소명",
        "hoki":   "호기",
        "fuelNm": "연료종류",
        "qcap":   "설비용량(MW)",
        "qvod":   "발전량(MWh)",
        "td11":   "열효율(%)",
        "td13":   "이용률(%)",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    save_csv(df, "02_서부발전_발전실적.csv")
    return df


# ─────────────────────────────────────────────
# 3. 서부발전 연료소비실적 (월별)
#    오퍼레이션: pg/fuelConsumption/getFuelConsumption
#    필수: startDate(YYYYMM), endDate(YYYYMM)
#    응답: XML 전용 / 연료사용량 단위: Ton
# ─────────────────────────────────────────────

def collect_fuel_consumption(start_ym: str, end_ym: str) -> pd.DataFrame:
    """
    start_ym / end_ym: YYYYMM 형식
    """
    print("\n[3] 서부발전 연료 소비 실적 수집 시작")
    url = "https://apis.data.go.kr/B552522/pg/fuelConsumption/getFuelConsumption"

    params = {
        "serviceKey": CONFIG["SERVICE_KEY"],
        "startDate":  start_ym,
        "endDate":    end_ym,
    }
    items = fetch_all_xml_pages(url, params, label=f"연료소비-{start_ym}~{end_ym}")

    if not items:
        print("  수집된 데이터 없음")
        return pd.DataFrame()

    df = pd.DataFrame(items)
    rename_map = {
        "date":   "연월",
        "genNm":  "발전소명",
        "fuelNm": "연료종류",
        "qkwh":   "연료사용량(Ton)",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    save_csv(df, "03_서부발전_연료소비실적.csv")
    return df


# ─────────────────────────────────────────────
# 4. 에어코리아 시도별 실시간 대기오염
#    오퍼레이션: B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty
#    참고: 본 오퍼레이션은 최근 데이터만 제공. 과거 시간별 데이터는
#          download_airkorea_csv.py(에어코리아 최종확정자료 ZIP) 사용.
# ─────────────────────────────────────────────

def collect_airkorea() -> pd.DataFrame:
    print("\n[4] 에어코리아 대기오염정보 수집 시작")
    url = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty"

    all_items = []
    for sido in AIRKOREA_SIDO_LIST:
        print(f"  시도: {sido}")
        params = {
            "serviceKey": CONFIG["SERVICE_KEY"],
            "returnType": "json",
            "sidoName": sido,
            "ver": "1.0",
        }
        items = fetch_all_pages(url, params, label=f"에어코리아-{sido}")
        all_items.extend(items)
        time.sleep(CONFIG["REQUEST_DELAY"])

    if not all_items:
        print("  수집된 데이터 없음")
        return pd.DataFrame()

    df = pd.DataFrame(all_items)

    rename_map = {
        "sidoName":    "시도",
        "stationName": "측정소명",
        "dataTime":    "측정일시",
        "so2Value":    "SO2(ppm)",
        "coValue":     "CO(ppm)",
        "no2Value":    "NO2(ppm)",
        "o3Value":     "O3(ppm)",
        "pm10Value":   "PM10(㎍/㎥)",
        "pm25Value":   "PM2.5(㎍/㎥)",
        "khaiValue":   "통합대기환경지수",
        "khaiGrade":   "통합등급",
        "so2Grade":    "SO2등급",
        "coGrade":     "CO등급",
        "no2Grade":    "NO2등급",
        "o3Grade":     "O3등급",
        "pm10Grade":   "PM10등급",
        "pm25Grade":   "PM2.5등급",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    # 등급 플래그 컬럼 제거 (coFlag, pm10Flag 등 — 결측 표시용)
    flag_cols = [c for c in df.columns if "Flag" in c]
    df = df.drop(columns=flag_cols, errors="ignore")

    save_csv(df, "04_에어코리아_대기오염정보.csv")
    return df


# ─────────────────────────────────────────────
# 5. 기상청 ASOS 지상 일자료
#    오퍼레이션: 1360000/AsosDalyInfoService/getWthrDataList
#    시간별이 필요하면 collect_competition_data.py 의 ASOS Hourly 사용.
# ─────────────────────────────────────────────

def collect_asos(start_date: str, end_date: str) -> pd.DataFrame:
    """
    start_date / end_date: 'YYYYMMDD' 형식
    관측소 ID(ASOS_STN_LIST): 129=서산, 140=군산, 112=인천, 201=보령
    """
    print("\n[5] 기상청 ASOS 지상 일자료 수집 시작")
    url = "https://apis.data.go.kr/1360000/AsosDalyInfoService/getWthrDataList"

    all_items = []
    for stn_id in ASOS_STN_LIST:
        params = {
            "serviceKey": CONFIG["SERVICE_KEY"],
            "pageNo": 1,
            "numOfRows": CONFIG["PAGE_SIZE"],
            "dataType": "JSON",
            "dataCd": "ASOS",
            "dateCd": "DAY",
            "startDt": start_date,
            "endDt": end_date,
            "stnIds": stn_id,
        }
        items = fetch_all_pages(url, params, label=f"ASOS-{stn_id}")
        all_items.extend(items)
        time.sleep(CONFIG["REQUEST_DELAY"])

    if not all_items:
        print("  수집된 데이터 없음")
        return pd.DataFrame()

    df = pd.DataFrame(all_items)

    rename_map = {
        "stnId":         "관측소ID",
        "stnNm":         "관측소명",
        "tm":            "일자",
        "avgTa":         "평균기온(℃)",
        "minTa":         "최저기온(℃)",
        "maxTa":         "최고기온(℃)",
        "sumRn":         "일강수량(mm)",
        "avgWs":         "평균풍속(m/s)",
        "maxWs":         "최대풍속(m/s)",
        "maxWd":         "최대풍향(16방위)",
        "avgRhm":        "평균상대습도(%)",
        "avgPa":         "평균현지기압(hPa)",
        "avgPs":         "평균해면기압(hPa)",
        "ssDur":         "가조시간(hr)",
        "sumSsHr":       "합계일조시간(hr)",
        "sumGsr":        "합계일사량(MJ/m²)",
        "avgTs":         "평균지면온도(℃)",
        "minTg":         "최저초상온도(℃)",
        "avgTd":         "평균이슬점온도(℃)",
        "avgPv":         "평균수증기압(hPa)",
        "avgTca":        "평균전운량(1/10)",
        "maxInsWs":      "최대순간풍속(m/s)",
        "hr1MaxRn":      "1시간최다강수량(mm)",
        "mi10MaxRn":     "10분최다강수량(mm)",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    save_csv(df, "05_기상청_ASOS_지상일자료.csv")
    return df


# ─────────────────────────────────────────────
# 메인 실행
# ─────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["test", "full"], default="test",
                    help="test: 작은 범위 검증 / full: 2022~2024 전체")
    ap.add_argument("--targets", default="gen,fuel",
                    help="수집할 소스 (콤마구분: gen,fuel,atmos,airkorea)")
    ap.add_argument("--start", default=None,
                    help="시작 연월 (YYYYMM 또는 YYYYMMDD)")
    ap.add_argument("--end", default=None,
                    help="종료 연월 (YYYYMM 또는 YYYYMMDD)")
    args = ap.parse_args()

    ensure_output_dir()

    if args.mode == "test":
        start_date = (datetime.today() - timedelta(days=30)).strftime("%Y%m%d")
        end_date = (datetime.today() - timedelta(days=1)).strftime("%Y%m%d")
        start_ym = (datetime.today() - timedelta(days=365)).strftime("%Y%m")
        end_ym = datetime.today().strftime("%Y%m")
        suffix = "test"
    else:
        if args.start and args.end:
            s = args.start[:6]
            e = args.end[:6]
            start_ym = s
            end_ym = e
            start_date = args.start[:8] if len(args.start) >= 8 else s + "01"
            end_date = args.end[:8] if len(args.end) >= 8 else e + "31"
            suffix = f"{start_ym}_{end_ym}"
        else:
            start_date = "20220101"
            end_date = "20241231"
            start_ym = "202201"
            end_ym = "202412"
            suffix = "2022_2024"

    targets = [t.strip() for t in args.targets.split(",") if t.strip()]

    print("=" * 60)
    print("한국서부발전 데이터 수집")
    print(f"실행: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"기간(일): {start_date}  기간(월): {start_ym} ~ {end_ym}")
    print(f"대상: {targets}")
    print(f"저장 경로: {os.path.abspath(CONFIG['OUTPUT_DIR'])}")
    print("=" * 60)

    results = {}
    if "atmos_env" in targets or "atmos" in targets:
        results["atmos_env"] = collect_atmos_env(start_date, end_date)
    if "gen" in targets:
        results["generation"] = collect_generation_performance(start_ym, end_ym)
    if "fuel" in targets:
        results["fuel"] = collect_fuel_consumption(start_ym, end_ym)
    if "airkorea" in targets:
        results["airkorea"] = collect_airkorea()
    if "asos" in targets:
        results["asos"] = collect_asos(start_date, end_date)

    print("\n" + "=" * 60)
    print("수집 완료 요약")
    print("=" * 60)
    labels = {
        "atmos_env":  "[1] 대기환경 데이터",
        "generation": "[2] 발전 실적",
        "fuel":       "[3] 연료 소비 실적",
        "airkorea":   "[4] 에어코리아",
        "asos":       "[5] 기상청 ASOS",
    }
    for key, df in results.items():
        status = f"{len(df):,}행" if not df.empty else "0행 (미수집)"
        print(f"  {labels[key]}: {status}")

    print(f"\n출력 폴더: {os.path.abspath(CONFIG['OUTPUT_DIR'])}")


if __name__ == "__main__":
    main()
