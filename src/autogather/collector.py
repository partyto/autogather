"""매장 목록 수집 모듈

LOCALDATA(지방행정인허가) xlsx 파일 또는 공공데이터포털 API에서
전국 일반음식점 데이터를 수집하여 DB에 저장합니다.
"""

import tempfile
from pathlib import Path

import httpx
from openpyxl import load_workbook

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
    """LOCALDATA 일반음식점 xlsx 파일을 스트리밍으로 다운로드"""
    if dest_path is None:
        dest_path = tempfile.mktemp(suffix=".xlsx")

    logger.info("LOCALDATA 파일 다운로드 시작: %s", config.LOCALDATA_RESTAURANT_URL)
    with httpx.Client(timeout=300, follow_redirects=True) as client:
        with client.stream("GET", config.LOCALDATA_RESTAURANT_URL) as resp:
            resp.raise_for_status()
            with open(dest_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)

    size_mb = Path(dest_path).stat().st_size / (1024 * 1024)
    logger.info("다운로드 완료: %.1fMB → %s", size_mb, dest_path)
    return dest_path


def _iter_xlsx_rows(file_path: str):
    """openpyxl read_only 모드로 xlsx를 행 단위 스트리밍.

    메모리에 전체 파일을 올리지 않고 한 행씩 yield합니다.
    """
    wb = load_workbook(file_path, read_only=True, data_only=True)
    ws = wb.active

    headers = None
    header_indices = {}  # col_index -> db_field_name

    for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
        if row_idx == 0:
            # 헤더 행: 컬럼 매핑 구성
            headers = [str(cell) if cell else "" for cell in row]
            for col_idx, header in enumerate(headers):
                if header in _COLUMN_MAP:
                    header_indices[col_idx] = _COLUMN_MAP[header]
            if not header_indices:
                raise ValueError("xlsx 파일에서 매핑 가능한 컬럼을 찾지 못했습니다.")
            logger.info("매핑된 컬럼: %s", list(header_indices.values()))
            continue

        # 데이터 행
        record = {}
        for col_idx, field_name in header_indices.items():
            val = row[col_idx] if col_idx < len(row) else None
            record[field_name] = str(val) if val is not None else None

        # management_no 필수
        if not record.get("management_no"):
            continue

        # 사업자등록번호 정규화
        if record.get("biz_reg_no"):
            record["biz_reg_no"] = format_biz_reg_no(record["biz_reg_no"])

        yield record

    wb.close()


def collect_from_file(file_path: str | None = None, db_path: str | None = None) -> dict:
    """파일에서 매장 데이터를 수집하여 DB에 저장

    openpyxl read_only 모드로 스트리밍하여 메모리 효율적으로 처리합니다.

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

    total = 0
    success = 0
    fail = 0

    conn = db.get_connection(db_path)
    try:
        log_id = db.create_sync_log(conn, "collect")

        batch = []
        for record in _iter_xlsx_rows(file_path):
            batch.append(record)
            total += 1

            if len(batch) >= BATCH_SIZE:
                count = db.upsert_restaurants(conn, batch)
                conn.commit()
                success += count
                fail += len(batch) - count
                logger.info(
                    "진행: %d건 처리 (성공: %d, 실패: %d)",
                    total,
                    success,
                    fail,
                )
                batch = []

        # 남은 배치 처리
        if batch:
            count = db.upsert_restaurants(conn, batch)
            conn.commit()
            success += count
            fail += len(batch) - count

        db.finish_sync_log(conn, log_id, total, success, fail)
    except Exception:
        db.finish_sync_log(conn, log_id, total, success, fail, status="failed")
        raise
    finally:
        conn.close()
        if downloaded:
            Path(file_path).unlink(missing_ok=True)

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
