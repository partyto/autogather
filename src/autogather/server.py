"""FastAPI 웹 서버 모듈

매장 데이터 조회, 검색, 엑셀 다운로드 API를 제공합니다.
"""

import io
from datetime import datetime

from fastapi import FastAPI, Query, Response
from fastapi.responses import StreamingResponse
from openpyxl import Workbook

from autogather import config, db
from autogather.utils import format_biz_reg_no, get_logger

logger = get_logger(__name__)

app = FastAPI(title="Autogather API", description="요식업 매장 폐업 추적 시스템 API")


def _get_conn():
    db.init_db()
    return db.get_connection()


# --- 현황 ---


@app.get("/stats")
def get_stats():
    """DB 현황 조회"""
    conn = _get_conn()
    try:
        return db.get_stats(conn)
    finally:
        conn.close()


# --- 매장 조회 ---


@app.get("/restaurants")
def list_restaurants(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=500),
    status: str | None = Query(None, description="국세청 상태 필터 (계속사업자/폐업자/휴업자)"),
    local_status: str | None = Query(None, description="지자체 상태 필터"),
    keyword: str | None = Query(None, description="매장명 검색"),
    address: str | None = Query(None, description="주소 검색"),
):
    """매장 목록 조회 (페이지네이션 + 필터)"""
    conn = _get_conn()
    try:
        conditions = []
        params = []

        if status:
            conditions.append("nts_status = ?")
            params.append(status)
        if local_status:
            conditions.append("local_status LIKE ?")
            params.append(f"%{local_status}%")
        if keyword:
            conditions.append("shop_name LIKE ?")
            params.append(f"%{keyword}%")
        if address:
            conditions.append("(address LIKE ? OR road_address LIKE ?)")
            params.extend([f"%{address}%", f"%{address}%"])

        where = ""
        if conditions:
            where = "WHERE " + " AND ".join(conditions)

        # 전체 건수
        count_row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM restaurants {where}", params
        ).fetchone()
        total = count_row["cnt"]

        # 페이지 데이터
        offset = (page - 1) * size
        rows = conn.execute(
            f"SELECT * FROM restaurants {where} ORDER BY id LIMIT ? OFFSET ?",
            params + [size, offset],
        ).fetchall()

        return {
            "total": total,
            "page": page,
            "size": size,
            "pages": (total + size - 1) // size if total > 0 else 0,
            "data": [dict(r) for r in rows],
        }
    finally:
        conn.close()


@app.get("/restaurants/{biz_reg_no}")
def get_restaurant(biz_reg_no: str):
    """사업자등록번호로 매장 조회"""
    normalized = format_biz_reg_no(biz_reg_no)
    if not normalized:
        return {"error": "유효하지 않은 사업자등록번호입니다."}

    conn = _get_conn()
    try:
        result = db.lookup_restaurant(conn, normalized)
        if not result:
            return {"error": "매장을 찾을 수 없습니다."}

        # 체크 이력도 포함
        history = conn.execute(
            """SELECT ch.prev_status, ch.new_status, ch.checked_at
               FROM check_history ch
               JOIN restaurants r ON r.id = ch.restaurant_id
               WHERE r.biz_reg_no = ?
               ORDER BY ch.checked_at DESC LIMIT 10""",
            (normalized,),
        ).fetchall()

        result["check_history"] = [dict(h) for h in history]
        return result
    finally:
        conn.close()


# --- 엑셀 다운로드 ---


def _build_excel(rows: list[dict]) -> io.BytesIO:
    """매장 데이터를 엑셀 파일로 변환"""
    wb = Workbook()
    ws = wb.active
    ws.title = "매장목록"

    # 헤더 (한글)
    headers = {
        "management_no": "관리번호",
        "biz_reg_no": "사업자등록번호",
        "shop_name": "사업장명",
        "address": "소재지전체주소",
        "road_address": "도로명전체주소",
        "category": "업태구분",
        "permit_date": "인허가일자",
        "local_status": "영업상태(지자체)",
        "local_detail_status": "상세영업상태",
        "local_closure_date": "폐업일자(지자체)",
        "nts_status": "영업상태(국세청)",
        "nts_tax_type": "과세유형",
        "nts_closure_date": "폐업일자(국세청)",
        "last_checked_at": "최종확인일시",
    }

    col_keys = list(headers.keys())
    ws.append(list(headers.values()))

    for row in rows:
        ws.append([row.get(k) for k in col_keys])

    # 열 너비 자동 조정
    for col_idx, key in enumerate(col_keys, 1):
        ws.column_dimensions[ws.cell(1, col_idx).column_letter].width = max(
            len(headers[key]) * 2, 12
        )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@app.get("/export/excel")
def export_excel(
    status: str | None = Query(None, description="국세청 상태 필터"),
    local_status: str | None = Query(None, description="지자체 상태 필터"),
    keyword: str | None = Query(None, description="매장명 검색"),
    address: str | None = Query(None, description="주소 검색"),
):
    """매장 데이터를 엑셀 파일로 다운로드

    필터를 적용하여 원하는 데이터만 다운로드할 수 있습니다.
    필터 없이 호출하면 전체 데이터를 다운로드합니다.
    """
    conn = _get_conn()
    try:
        conditions = []
        params = []

        if status:
            conditions.append("nts_status = ?")
            params.append(status)
        if local_status:
            conditions.append("local_status LIKE ?")
            params.append(f"%{local_status}%")
        if keyword:
            conditions.append("shop_name LIKE ?")
            params.append(f"%{keyword}%")
        if address:
            conditions.append("(address LIKE ? OR road_address LIKE ?)")
            params.extend([f"%{address}%", f"%{address}%"])

        where = ""
        if conditions:
            where = "WHERE " + " AND ".join(conditions)

        rows = conn.execute(
            f"SELECT * FROM restaurants {where} ORDER BY id", params
        ).fetchall()

        data = [dict(r) for r in rows]
    finally:
        conn.close()

    buf = _build_excel(data)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"autogather_{timestamp}.xlsx"

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# --- 체크 이력 ---


@app.get("/history")
def get_check_history(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    """상태 변경 이력 조회 (최신순)"""
    conn = _get_conn()
    try:
        count_row = conn.execute("SELECT COUNT(*) as cnt FROM check_history").fetchone()
        total = count_row["cnt"]

        offset = (page - 1) * size
        rows = conn.execute(
            """SELECT ch.id, ch.prev_status, ch.new_status, ch.checked_at,
                      r.shop_name, r.biz_reg_no, r.address
               FROM check_history ch
               JOIN restaurants r ON r.id = ch.restaurant_id
               ORDER BY ch.checked_at DESC
               LIMIT ? OFFSET ?""",
            (size, offset),
        ).fetchall()

        return {
            "total": total,
            "page": page,
            "size": size,
            "data": [dict(r) for r in rows],
        }
    finally:
        conn.close()


# --- 동기화 로그 ---


@app.get("/sync-logs")
def get_sync_logs(limit: int = Query(10, ge=1, le=50)):
    """최근 동기화 작업 로그"""
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM sync_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
