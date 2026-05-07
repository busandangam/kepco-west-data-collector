한국서부발전 AI 대기오염 공모전 — 데이터 수집 가능 항목 정리
============================================================

목적: 공공데이터포털 OpenAPI + 에어코리아 최종확정자료를 사용하여
      2022~2024년 환경/발전/기상 데이터를 수집한다.


[1] API 검증 완료 — 즉시 수집 가능
============================================================

#1  TMS 5분 대기환경
    출처:   B552522/AtmosphericEnvironmentService/getAtmosphericEnvironment
    항목:   SOx, NOx, 먼지, CO, O2, 유량, 발전출력
    단위:   5분 / 22발전소
    실행:   python collect_competition_data.py --targets tms

#2  발전실적
    출처:   B552522/pg/development/getDevelopment        (XML)
    항목:   발전량(MWh), 이용률(%), 열효율(%), 호기별 용량
    단위:   일별 또는 월별 (mode=daily|monthly)
    실행:   python collect_competition_data.py --targets gen

#3  연료소비실적
    출처:   B552522/pg/fuelConsumption/getFuelConsumption (XML)
    항목:   유연탄/LNG 사용량(Ton)
    단위:   월별 / 호기별
    실행:   python kepco_west_data_collector.py

#4  대기오염물질 배출량 현황
    출처:   B552522/tms/airPollutants/getAirPollutants    (XML)
    항목:   SOx/NOx/먼지 배출허용기준 + 실측값
    단위:   일별 / 태안·평택·서인천
    실행:   python collect_competition_data.py --targets pollutants

#5  기상청 ASOS 시간별
    출처:   1360000/AsosHourlyInfoService/getWthrDataList
    항목:   기온, 풍향, 풍속, 습도, 기압, 강수, 시정 등 38개 항목
    단위:   1시간 / 서산(129)·수원(119)·인천(112)·군산(140)
    실행:   python collect_competition_data.py --targets asos
    참고:   태안에는 ASOS 유인관서가 없어 가장 가까운 서산을 사용

#6  기상청 ASOS 일별
    출처:   1360000/AsosDalyInfoService/getWthrDataList
    단위:   1일 / 4관측소
    실행:   python kepco_west_data_collector.py

#7  에어코리아 시도별 실시간 대기오염
    출처:   B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty
    항목:   PM2.5, PM10, SO2, NO2, CO, O3
    단위:   실시간만 (과거 데이터 제공 안 함)
    실행:   python kepco_west_data_collector.py

#8  에어코리아 시간별 3년치 (최종확정자료 ZIP 다운로드)
    출처:   www.airkorea.or.kr 연도별 ZIP
    항목:   PM2.5, PM10, SO2, NO2, CO, O3
    단위:   1시간 / 태안읍·평택항·검단·신풍동
    실행:   python download_airkorea_csv.py --years 2022 2023 2024
    참고:   표준 OpenAPI는 dataTerm 최대 3MONTH 한계로 3년치 불가능.
            그래서 사이트의 연도별 ZIP을 직접 받아 압축 해제 후 4개 측정소만 필터링.


[2] 제약사항
============================================================

- TMS 5분 × 22발전소 × 3년 = 약 7,000만 행 / 8만 호출
  → 개발계정 일일 트래픽 100건이면 약 800일 소요.
     해결책: 발전소를 줄이거나(태안만 등), 활용계정으로 승급 신청.

- 발전실적 / 연료소비 3년치도 일일 트래픽 100건 한계.
  3년치는 약 2~5일에 걸쳐 분할 수집 필요.

- 에어코리아 ZIP 한 해 약 350MB. 3년치 약 1GB 다운로드 필요.


[3] 표준 OpenAPI로 불가능 / 수동 참조용
============================================================

- 에어코리아 3년 시간별: 표준 API는 최대 3개월.
  → #8의 ZIP 다운로드 방식으로 해결.

- 대기환경보전법 시행규칙 별표(배출허용기준):
  법령 정보 페이지에서 PDF/HTML 직접 참조.
  https://www.law.go.kr/LSW/lsByllInfoPLinkR.do?lsiSeq=283605&lsNm=대기환경보전법+시행규칙&bylNo=0008


[4] 측정소/지점 매핑 정보
============================================================

ASOS 관측소 (서부발전 인근):
    서산(129) - 태안 인근  ※ 130은 울진(태안 아님 — 사용자 원안에서 정정)
    수원(119)
    인천(112)
    군산(140)

에어코리아 측정소 (사용자 원안 → 실제 등록 측정소명):
    태안군    → 태안읍
    평택시    → 평택항
    인천 서구 → 검단
    군산시    → 신풍동

대기오염물질 배출량 발전소 코드:
    태안   → ta
    평택   → py
    서인천 → wi
    (군산은 본 API에서 미지원)


[5] 본격 수집 명령 (3년치 풀 다운로드)
============================================================

# OpenAPI 4종
python collect_competition_data.py --mode full --targets asos,tms,gen,pollutants

# 에어코리아 시간별 ZIP 다운로드 + 압축 해제 + 필터
python download_airkorea_csv.py --years 2022 2023 2024


[6] 산출물 저장 위치
============================================================

data/raw/
  asos_hourly_2022_2024.parquet
  tms_raw_2022_2024.parquet
  gen_raw_2022_2024.parquet
  pollutants_raw_2022_2024.parquet
  airkorea_hourly_2022_2024.parquet
  airkorea_zip/   (다운로드 캐시 — git에 올리지 않음)

output_data/      (kepco_west_data_collector.py CSV 출력)
  01_서부발전_대기환경데이터.csv
  02_서부발전_발전실적.csv
  03_서부발전_연료소비실적.csv
  04_에어코리아_대기오염정보.csv
  05_기상청_ASOS_지상일자료.csv


[7] 의존성
============================================================

pip install requests pandas pyarrow openpyxl


[8] 진단/오류 노트 (작업 중 발견된 사항)
============================================================

- 사용자 원안의 "에어코리아 getAirQltyDataList" 엔드포인트는 존재하지 않음(404).
  표준 ArpltnInforInqireSvc 서비스의 실제 오퍼레이션 5종 중 어느 것도
  3년치 시간별 데이터를 제공하지 않음. → ZIP 다운로드 방식으로 우회.

- 사용자 원안의 ASOS 코드 "태안: 130"은 실제로 울진. 태안에는 ASOS 유인관서
  없으며 가장 가까운 서산(129) 사용으로 정정.

- 발전실적/연료소비/대기환경 API는 처음 호출 시 모두 500 또는 404가 났는데,
  원인은 모두 "오퍼레이션명(/getXXX)이 베이스 URL 뒤에 빠진 것"이었음.
  서버 장애가 아니라 클라이언트 호출 형식 문제.

- 대기오염물질 배출량 응답 XML에서 발전소명 필드가 발전소마다 다름:
  태안은 <genNm>, 평택/서인천은 <genName>. 수집 후 통합 처리됨.
