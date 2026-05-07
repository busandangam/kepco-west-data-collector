"""
에어코리아 최종확정자료(시간별) CSV/Excel 자동 다운로드 + 필터 + parquet 저장

소스: https://www.airkorea.or.kr/web/last_amb_hour_data?pMENU_NO=123
방식: 연도별 ZIP(분기 4개 xlsx) → 4개 측정소만 필터링 → 통합 parquet 저장

사용법:
  python download_airkorea_csv.py [--years 2022 2023 2024] [--keep-zip]
"""

import argparse
import io
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ─── 설정 ────────────────────────────────────────────
DOWNLOAD_URL = "https://www.airkorea.or.kr/jfile/readDownloadFile.do?fileId=1657eebba9237&fileSeq={seq}"
REFERER = "https://www.airkorea.or.kr/web/last_amb_hour_data?pMENU_NO=123"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": REFERER,
}

TARGET_STATIONS = ["태안읍", "평택항", "검단", "신풍동"]

RAW_DIR = Path("data/raw")
ZIP_DIR = Path("data/raw/airkorea_zip")

DOWNLOAD_TIMEOUT = 600   # 600초 (대용량 ZIP)
RETRY_COUNT = 3
CHUNK = 1024 * 1024      # 1MB

# ─── 유틸 ────────────────────────────────────────────

def fmt_size(n: int) -> str:
    return f"{n/1024/1024:.1f}MB" if n >= 1024*1024 else f"{n/1024:.1f}KB"


def decode_zip_name(name: str) -> str:
    """ZIP 파일명 디코딩 — 구버전(cp437→euc-kr) / 신버전(이미 유니코드) 양쪽 처리"""
    # 이미 한글이 정상이면 그대로
    if any("가" <= ch <= "힣" for ch in name):
        return name
    try:
        return name.encode("cp437").decode("euc-kr")
    except (UnicodeDecodeError, UnicodeEncodeError):
        try:
            return name.encode("cp437").decode("cp949")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return name


# ─── 다운로드 ────────────────────────────────────────

def download_year_zip(year: int) -> Path | None:
    seq = year - 2000
    if seq < 1 or seq > 99:
        print(f"  [경고] {year}년은 이 사이트의 fileSeq 범위 밖일 수 있습니다.")
    zip_path = ZIP_DIR / f"airkorea_{year}.zip"

    if zip_path.exists() and zip_path.stat().st_size > 1_000_000:
        print(f"  {zip_path.name} 이미 존재 ({fmt_size(zip_path.stat().st_size)}) - 다운로드 생략")
        return zip_path

    url = DOWNLOAD_URL.format(seq=seq)
    for attempt in range(1, RETRY_COUNT + 1):
        try:
            print(f"  [{attempt}/{RETRY_COUNT}] {year}년 ZIP 다운로드 중...")
            with requests.get(url, headers=HEADERS, stream=True, timeout=DOWNLOAD_TIMEOUT) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length", 0))
                cd = resp.headers.get("Content-Disposition", "")
                if "attachment" not in cd.lower():
                    print(f"    응답이 첨부파일이 아님 (CD={cd!r}) — 스킵")
                    return None

                with open(zip_path, "wb") as f:
                    downloaded = 0
                    last_pct = -1
                    for chunk in resp.iter_content(chunk_size=CHUNK):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total:
                                pct = int(downloaded / total * 100)
                                if pct != last_pct and pct % 10 == 0:
                                    print(f"    {pct}% ({fmt_size(downloaded)} / {fmt_size(total)})")
                                    last_pct = pct
                print(f"    완료: {fmt_size(zip_path.stat().st_size)}")
                return zip_path
        except (requests.RequestException, OSError) as e:
            print(f"    실패: {e}")
            if attempt < RETRY_COUNT:
                time.sleep(5 * attempt)
    print(f"  ❌ {year}년 다운로드 최종 실패")
    return None


# ─── ZIP → DataFrame ─────────────────────────────────

def extract_filtered(zip_path: Path, stations: list[str]) -> pd.DataFrame:
    items: list[pd.DataFrame] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            # 디렉토리 엔트리 스킵
            if info.is_dir():
                continue
            name = info.filename
            decoded = decode_zip_name(name)

            # xlsx만 처리
            if not decoded.lower().endswith((".xlsx", ".xls")):
                print(f"    ⏭  {decoded} (xlsx 아님) 스킵")
                continue

            try:
                with zf.open(info) as fh:
                    df = pd.read_excel(fh, engine="openpyxl")
            except Exception as e:
                print(f"    ❌ {decoded} 로드 실패: {e}")
                continue

            if "측정소명" not in df.columns:
                print(f"    ⚠ {decoded} '측정소명' 컬럼 없음 (실제: {list(df.columns)})")
                continue

            filtered = df[df["측정소명"].isin(stations)].copy()
            print(f"    {decoded}: 전체 {len(df):,}행 → 필터 {len(filtered):,}행")
            items.append(filtered)

    return pd.concat(items, ignore_index=True) if items else pd.DataFrame()


# ─── 통계 출력 ─────────────────────────────────────

def report(df: pd.DataFrame, path: Path) -> None:
    print(f"\n  ✅ 저장: {path}")
    print(f"     행수: {len(df):,}, 컬럼수: {len(df.columns)}")
    print(f"     컬럼: {list(df.columns)}")
    if "측정소명" in df.columns:
        print(f"     측정소별: {df['측정소명'].value_counts().to_dict()}")
    null_rate = (df.isnull().sum() / len(df) * 100).round(2) if len(df) else None
    if null_rate is not None:
        nz = null_rate[null_rate > 0]
        if not nz.empty:
            print(f"     결측률(%): {nz.to_dict()}")
        else:
            print("     결측 없음")


# ─── 메인 ────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", nargs="+", type=int, default=[2022, 2023, 2024],
                    help="다운로드할 연도 (예: --years 2022 2023 2024)")
    ap.add_argument("--keep-zip", action="store_true",
                    help="다운로드한 ZIP 파일 보관 (기본: 처리 후 삭제 안 함)")
    args = ap.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    ZIP_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("에어코리아 시간별 자료 다운로드")
    print(f"연도: {args.years}")
    print(f"측정소: {TARGET_STATIONS}")
    print(f"저장: {RAW_DIR.resolve()}")
    print("=" * 60)

    all_dfs: list[pd.DataFrame] = []
    for year in args.years:
        print(f"\n[{year}]")
        zip_path = download_year_zip(year)
        if zip_path is None:
            continue
        print(f"  → ZIP 파싱 시작")
        df = extract_filtered(zip_path, TARGET_STATIONS)
        if not df.empty:
            all_dfs.append(df)

    if not all_dfs:
        print("\n수집된 데이터 없음")
        return

    final = pd.concat(all_dfs, ignore_index=True)

    # 측정일시 정렬
    if "측정일시" in final.columns:
        final = final.sort_values(["측정소명", "측정일시"]).reset_index(drop=True)

    suffix = f"{min(args.years)}_{max(args.years)}"
    out = RAW_DIR / f"airkorea_hourly_{suffix}.parquet"
    final.to_parquet(out, index=False)
    report(final, out)


if __name__ == "__main__":
    main()
