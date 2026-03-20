"""폐업 상태 확인 모듈

국세청 사업자등록정보 상태조회 API를 사용하여
매장의 폐업/휴업 상태를 확인하고 DB를 업데이트합니다.
"""

import httpx

from autogather import config, db
from autogather.utils import RateLimiter, get_logger, retry

logger = get_logger(__name__)

NTS_BATCH_SIZE = 100  # API 1회 최대 100건


@retry(max_retries=3, base_delay=2.0)
def _call_nts_api(biz_numbers: list[str], rate_limiter: RateLimiter) -> list[dict]:
    """국세청 상태조회 API 호출"""
    api_key = config.NTS_API_KEY
    if not api_key:
        raise RuntimeError("NTS_API_KEY가 설정되지 않았습니다.")

    rate_limiter.acquire()

    payload = {"b_no": biz_numbers}

    with httpx.Client(timeout=30) as client:
        resp = client.post(
            config.NTS_STATUS_URL,
            json=payload,
            params={"serviceKey": api_key},
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        result = resp.json()

    if result.get("status_code") != "OK":
        raise RuntimeError(f"API 오류: {result.get('msg', 'unknown')}")

    return result.get("data", [])


def _parse_nts_result(item: dict) -> dict:
    """API 응답 항목을 파싱"""
    return {
        "biz_reg_no": item.get("b_no", ""),
        "nts_status": item.get("b_stt", ""),       # 계속사업자 / 폐업자 / 휴업자
        "nts_tax_type": item.get("tax_type", ""),   # 일반과세자 / 간이과세자 / 면세사업자
        "nts_closure_date": item.get("end_dt", "") or None,  # 폐업일자 (YYYYMMDD)
    }


def check_status(limit: int | None = None, db_path: str | None = None) -> dict:
    """매장 폐업 상태 일괄 확인

    Args:
        limit: 최대 확인 건수. None이면 전체.
        db_path: DB 경로.

    Returns:
        확인 결과 통계
    """
    db.init_db(db_path)
    rate_limiter = RateLimiter(requests_per_second=10.0)

    conn = db.get_connection(db_path)
    try:
        targets = db.get_unchecked_biz_numbers(conn, limit)
        if not targets:
            logger.info("확인할 매장이 없습니다.")
            return {"total": 0, "success": 0, "fail": 0, "changed": 0}

        total = len(targets)
        success = 0
        fail = 0
        changed = 0

        log_id = db.create_sync_log(conn, "check")
        logger.info("폐업 상태 확인 시작: %d건", total)

        # 배치 처리 (100건씩)
        for batch_start in range(0, total, NTS_BATCH_SIZE):
            batch = targets[batch_start : batch_start + NTS_BATCH_SIZE]
            biz_numbers = [bno for _, bno in batch]

            try:
                results = _call_nts_api(biz_numbers, rate_limiter)
            except Exception as e:
                logger.error("API 호출 실패 (배치 %d~%d): %s", batch_start, batch_start + len(batch), e)
                fail += len(batch)
                continue

            for item in results:
                parsed = _parse_nts_result(item)
                bno = parsed["biz_reg_no"]

                # 기존 상태 확인 (변경 감지)
                row = conn.execute(
                    "SELECT nts_status FROM restaurants WHERE biz_reg_no = ?",
                    (bno,),
                ).fetchone()
                prev_status = row["nts_status"] if row else None

                updated = db.update_nts_status(
                    conn,
                    bno,
                    parsed["nts_status"],
                    parsed["nts_tax_type"],
                    parsed["nts_closure_date"],
                )
                if updated:
                    success += 1
                    if prev_status != parsed["nts_status"]:
                        changed += 1
                else:
                    fail += 1

            conn.commit()

            processed = min(batch_start + NTS_BATCH_SIZE, total)
            logger.info(
                "진행: %d/%d (성공: %d, 변경: %d, 실패: %d)",
                processed,
                total,
                success,
                changed,
                fail,
            )

        db.finish_sync_log(conn, log_id, total, success, fail)
    except Exception:
        db.finish_sync_log(conn, log_id, total, success, fail, status="failed")
        raise
    finally:
        conn.close()

    result = {"total": total, "success": success, "fail": fail, "changed": changed}
    logger.info("확인 완료: %s", result)
    return result
