"""매장 목록 수집 모듈

LOCALDATA(지방행정인허가) xlsx 파일 또는 공공데이터포털 API에서
전국 일반음식점 데이터를 수집하여 DB에 저장합니다.
"""

import tempfile
from pathlib import Path

import httpx
import pandas as pd

from autogather import config, db
from autogather.utils import format_biz_reg_no, get_logger, retry

logger = get_logger(__name__)

# LOCALDATA xlsx 컬럼 매핑 (한글 컬럼명 → DB 필드명)
_COLUMN_MAP = {
    "관리번호": "management_no",
    "사업장명": "shop_name",
    "소재지전체주소": "address",
    "도로명전체주소": "road_address",
    "위생업태명": "category",
    "인허가일자": "permit_date",
    "영업상태명": "local_status",
    "상세영업상태명": "local_detail_status",
    "폐업일자": "local_closure_date",
    "사업자등록번호": "biz_reg_no",
}

BATCH_SIZE = 5000


@retry(max_retries=3, base_delay=2.0)
def download_localdata_file(dest_path: str | None = None) -> str:
    """LOCALDATA 일반음식점 xlsx 파일 다운로드"""
    if dest_path is None:
        dest_path = tempfile.mktemp(suffix=".xlsx")

    logger.info("LOCALDATA 파일 다운로드 시작: %s", config.LOCALDATA_RESTAURANT_URL)
    with httpx.Client(timeout=300, follow_redirects=True) as client:
        resp = client.get(config.LOCALDATA_RESTAURANT_URL)
        resp.raise_for_status()
        Path(dest_path).write_bytes(resp.content)

    size_mb = Path(dest_path).stat().st_size / (1024 * 1024)
    logger.info("다운로드 완료: %.1fMB → %s", size_mb, dest_path)
    return dest_path


def parse_xlsx(file_path: str) -> pd.DataFrame:
    """xlsx 파일을 파싱하여 필요한 컬럼만 추출"""
    logger.info("파일 파싱 시작: %s", file_path)
    df = pd.read_excel(file_path, engine="openpyxl", dtype=str)

    # 존재하는 컬럼만 매핑
    rename_map = {k: v for k, v in _COLUMN_MAP.items() if k in df.columns}
    df = df.rename(columns=rename_map)

    # 필요한 컬럼만 선택
    target_cols = [c for c in _COLUMN_MAP.values() if c in df.columns]
    df = df[target_cols]

    # 사업자등록번호 정규화
    if "biz_reg_no" in df.columns:
        df["biz_reg_no"] = df["biz_reg_no"].apply(
            lambda x: format_biz_reg_no(str(x)) if pd.notna(x) else None
        )

    # management_no가 없는 행 제거
    if "management_no" in df.columns:
        df = df.dropna(subset=["management_no"])

    logger.info("파싱 완료: %d건", len(df))
    return df


def collect_from_file(file_path: str | None = None, db_path: str | None = None) -> dict:
    """파일에서 매장 데이터를 수집하여 DB에 저장

    Args:
        file_path: xlsx 파일 경로. None이면 LOCALDATA에서 다운로드.
        db_path: DB 경로. None이면 기본값 사용.

    Returns:
        수집 결과 통계 딕셔너리
    """
    db.init_db(db_path)

    # 파일 준비
    downloaded = False
    if file_path is None:
        file_path = download_localdata_file()
        downloaded = True

    try:
        df = parse_xlsx(file_path)
    finally:
        if downloaded:
            Path(file_path).unlink(missing_ok=True)

    total = len(df)
    success = 0
    fail = 0

    conn = db.get_connection(db_path)
    try:
        log_id = db.create_sync_log(conn, "collect")

        # 배치 처리
        for start in range(0, total, BATCH_SIZE):
            batch = df.iloc[start : start + BATCH_SIZE]
            rows = batch.where(pd.notna(batch), None).to_dict("records")
            count = db.upsert_restaurants(conn, rows)
            conn.commit()
            success += count
            fail += len(rows) - count
            logger.info(
                "진행: %d/%d (성공: %d, 실패: %d)",
                min(start + BATCH_SIZE, total),
                total,
                success,
                fail,
            )

        db.finish_sync_log(conn, log_id, total, success, fail)
    except Exception:
        db.finish_sync_log(conn, log_id, total, success, fail, status="failed")
        raise
    finally:
        conn.close()

    result = {"total": total, "success": success, "fail": fail}
    logger.info("수집 완료: %s", result)
    return result


def collect_from_api(db_path: str | None = None) -> dict:
    """공공데이터포털 전국일반음식점 API에서 수집 (대안)"""
    api_key = config.RESTAURANT_API_KEY
    if not api_key:
        raise RuntimeError("RESTAURANT_API_KEY가 설정되지 않았습니다.")

    db.init_db(db_path)

    base_url = "https://api.odcloud.kr/api/15096283/v1/uddi:3e680f37-832a-44b3-b6f7-78a31c4e94ef"
    page = 1
    per_page = 1000
    total = 0
    success = 0
    fail = 0

    conn = db.get_connection(db_path)
    try:
        log_id = db.create_sync_log(conn, "collect")

        with httpx.Client(timeout=60) as client:
            while True:
                resp = client.get(
                    base_url,
                    params={
                        "serviceKey": api_key,
                        "page": page,
                        "perPage": per_page,
                    },
                )
                resp.raise_for_status()
                data = resp.json()

                items = data.get("data", [])
                if not items:
                    break

                rows = []
                for item in items:
                    rows.append(
                        {
                            "management_no": item.get("관리번호"),
                            "shop_name": item.get("사업장명", ""),
                            "address": item.get("소재지전체주소"),
                            "road_address": item.get("도로명전체주소"),
                            "category": item.get("위생업태명"),
                            "permit_date": item.get("인허가일자"),
                            "local_status": item.get("영업상태명"),
                            "local_detail_status": item.get("상세영업상태명"),
                            "local_closure_date": item.get("폐업일자"),
                            "biz_reg_no": format_biz_reg_no(
                                item.get("사업자등록번호", "")
                            ),
                        }
                    )

                count = db.upsert_restaurants(conn, rows)
                conn.commit()
                total += len(rows)
                success += count
                fail += len(rows) - count

                logger.info("API 페이지 %d: %d건 처리", page, len(rows))

                if len(items) < per_page:
                    break
                page += 1

        db.finish_sync_log(conn, log_id, total, success, fail)
    except Exception:
        db.finish_sync_log(conn, log_id, total, success, fail, status="failed")
        raise
    finally:
        conn.close()

    result = {"total": total, "success": success, "fail": fail}
    logger.info("API 수집 완료: %s", result)
    return result
