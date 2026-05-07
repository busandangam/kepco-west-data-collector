"""
한국서부발전 환경·발전 데이터 수집 스크립트
공공데이터포털 Open API → CSV 저장

수집 대상:
  1. 서부발전 대기환경 데이터    - B552522/AtmosphericEnvironmentService  [⚠️ 파라미터 미확인]
  2. 서부발전 발전 실적          - B552522/pg/development                  [❌ API 키 신청 필요]
  3. 서부발전 연료 소비 실적     - B552522/pg/fuelConsumption              [❌ API 키 신청 필요]
  4. 에어코리아 대기오염정보     - B552584/ArpltnInforInqireSvc           [✅ 확인 완료]
  5. 기상청 지상 일자료 (ASOS)   - 1360000/AsosDalyInfoService            [✅ 확인 완료]

사용법:
  python kepco_west_data_collector.py
"""

import os
import sys
import time
import json
import requests
import pandas as pd
from datetime import datetime, timedelta

# Windows 터미널 UTF-8 출력
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# .env 파일에서 API 키 로드 (python-dotenv 없이 직접 파싱)
def _load_env():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

_load_env()

# ─────────────────────────────────────────────
# 설정
# ─────────────────────────────────────────────
CONFIG = {
    "SERVICE_KEY": os.environ.get("SERVICE_KEY", ""),
    "OUTPUT_DIR": "./output_data",
    "PAGE_SIZE": 100,
    "MAX_PAGES": 500,
    "REQUEST_DELAY": 0.5,
    "TIMEOUT": 30,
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


# ─────────────────────────────────────────────
# 1. 서부발전 대기환경 데이터
#    엔드포인트: B552522/AtmosphericEnvironmentService/getAirMeasureInfo
#    ⚠️ 필수 파라미터 미확인 — data.go.kr Swagger UI에서 확인 후 아래 params 수정
#    https://www.data.go.kr/data/15156695/openapi.do
# ─────────────────────────────────────────────

def collect_atmos_env(start_date: str, end_date: str) -> pd.DataFrame:
    """
    start_date / end_date: 'YYYYMMDD' 형식
    필수 파라미터(fromDate, toDate 등)는 Swagger UI 확인 후 수정 필요
    """
    print("\n[1] 서부발전 대기환경 데이터 수집 시작")
    url = "https://apis.data.go.kr/B552522/AtmosphericEnvironmentService/getAirMeasureInfo"

    # ⚠️ 파라미터명 미확인 — Swagger UI 확인 후 수정
    params = {
        "serviceKey": CONFIG["SERVICE_KEY"],
        "type": "json",
        "fromDate": start_date,
        "toDate": end_date,
    }

    items = fetch_all_pages(url, params, label="대기환경")
    if not items:
        print("  수집된 데이터 없음 (파라미터 확인 필요)")
        print("  -> https://www.data.go.kr/data/15156695/openapi.do Swagger UI 참고")
        return pd.DataFrame()

    df = pd.DataFrame(items)
    print(f"  원본 컬럼: {list(df.columns)}")

    # ⚠️ 응답 필드명 미확인 — 실제 응답 후 수정
    rename_map = {
        "msrDt":    "측정일시",
        "plantNm":  "발전소명",
        "unitNm":   "호기명",
        "coVal":    "CO(ppm)",
        "dustVal":  "먼지(mg/Sm3)",
        "noxVal":   "NOx(ppm)",
        "o2Val":    "O2(%)",
        "soxVal":   "SOx(ppm)",
        "flowRate": "유량(Sm3/hr)",
        "vel":      "유속(m/s)",
        "temp":     "온도(℃)",
        "genAmt":   "발전량(MWh)",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    save_csv(df, "01_서부발전_대기환경데이터.csv")
    return df


# ─────────────────────────────────────────────
# 2. 서부발전 발전 실적
#    엔드포인트: B552522/pg/development
#    ❌ API 키 신청 필요: https://www.data.go.kr/data/15121627/openapi.do
# ─────────────────────────────────────────────

def collect_generation_performance(start_year: int, end_year: int) -> pd.DataFrame:
    print("\n[2] 서부발전 발전 실적 수집 시작")
    print("  [미신청] data.go.kr에서 해당 API 활용 신청 후 재시도 필요")
    print("  -> https://www.data.go.kr/data/15121627/openapi.do")

    # API 신청 완료 후 아래 주석 해제 및 파라미터 수정
    #
    # url = "https://apis.data.go.kr/B552522/pg/development/[오퍼레이션명]"
    # all_items = []
    # for year in range(start_year, end_year + 1):
    #     params = {
    #         "serviceKey": CONFIG["SERVICE_KEY"],
    #         "type": "json",
    #         "year": str(year),   # ⚠️ 파라미터명 미확인
    #     }
    #     items = fetch_all_pages(url, params, label=f"발전실적-{year}")
    #     all_items.extend(items)
    #     time.sleep(CONFIG["REQUEST_DELAY"])
    #
    # if not all_items:
    #     return pd.DataFrame()
    # df = pd.DataFrame(all_items)
    # rename_map = {
    #     "yyyyMm":    "연월",
    #     "plantNm":   "발전소명",
    #     "unitNm":    "호기명",
    #     "instCapa":  "설비용량(MW)",
    #     "genAmt":    "발전량(MWh)",
    #     "useFactor": "이용률(%)",
    #     "heatEff":   "열효율(%)",
    # }
    # df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    # save_csv(df, "02_서부발전_발전실적.csv")
    # return df

    return pd.DataFrame()


# ─────────────────────────────────────────────
# 3. 서부발전 연료 소비 실적
#    엔드포인트: B552522/pg/fuelConsumption
#    ❌ API 키 신청 필요: https://www.data.go.kr/data/15121572/openapi.do
# ─────────────────────────────────────────────

def collect_fuel_consumption(start_year: int, end_year: int) -> pd.DataFrame:
    print("\n[3] 서부발전 연료 소비 실적 수집 시작")
    print("  [미신청] data.go.kr에서 해당 API 활용 신청 후 재시도 필요")
    print("  -> https://www.data.go.kr/data/15121572/openapi.do")

    # API 신청 완료 후 아래 주석 해제 및 파라미터 수정
    #
    # url = "https://apis.data.go.kr/B552522/pg/fuelConsumption/[오퍼레이션명]"
    # all_items = []
    # for year in range(start_year, end_year + 1):
    #     params = {
    #         "serviceKey": CONFIG["SERVICE_KEY"],
    #         "type": "json",
    #         "year": str(year),
    #     }
    #     items = fetch_all_pages(url, params, label=f"연료소비-{year}")
    #     all_items.extend(items)
    #     time.sleep(CONFIG["REQUEST_DELAY"])
    #
    # if not all_items:
    #     return pd.DataFrame()
    # df = pd.DataFrame(all_items)
    # rename_map = {
    #     "yyyyMm":   "연월",
    #     "plantNm":  "발전소명",
    #     "unitNm":   "호기명",
    #     "fuelType": "연료종류",
    #     "coalAmt":  "유연탄(톤)",
    #     "lngAmt":   "LNG(천Nm3)",
    #     "fuelCost": "연료비(백만원)",
    # }
    # df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    # save_csv(df, "03_서부발전_연료소비실적.csv")
    # return df

    return pd.DataFrame()


# ─────────────────────────────────────────────
# 4. 에어코리아 대기오염정보 (실시간 시도별)
#    ✅ 응답 필드 실제 확인 완료
#    엔드포인트: B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty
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
# 5. 기상청 지상 일자료 (ASOS)
#    ✅ 응답 필드 실제 확인 완료
#    엔드포인트: 1360000/AsosDalyInfoService/getWthrDataList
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
    print("=" * 60)
    print("한국서부발전 데이터 수집")
    print(f"실행: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    ensure_output_dir()

    today = datetime.today()
    # 날짜 기반 수집 기간 (최근 30일, ASOS는 전날까지만 제공)
    start_date = (today - timedelta(days=30)).strftime("%Y%m%d")
    end_date = (today - timedelta(days=1)).strftime("%Y%m%d")
    # 연도 기반 수집 범위
    start_year = today.year - 2
    end_year = today.year

    print(f"\n수집 기간: {start_date} ~ {end_date}")
    print(f"수집 연도: {start_year} ~ {end_year}")

    results = {}

    results["atmos_env"]   = collect_atmos_env(start_date, end_date)
    results["generation"]  = collect_generation_performance(start_year, end_year)
    results["fuel"]        = collect_fuel_consumption(start_year, end_year)
    results["airkorea"]    = collect_airkorea()
    results["asos"]        = collect_asos(start_date, end_date)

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
