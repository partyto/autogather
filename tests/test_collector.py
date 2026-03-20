"""수집 모듈 테스트"""

import tempfile
from pathlib import Path

from openpyxl import Workbook
import pytest

from autogather import db
from autogather.collector import _iter_xlsx_rows, collect_from_file


@pytest.fixture
def tmp_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    db.init_db(path)
    yield path
    Path(path).unlink(missing_ok=True)


@pytest.fixture
def sample_xlsx():
    """테스트용 xlsx 파일 생성 (openpyxl 직접 사용)"""
    wb = Workbook()
    ws = wb.active
    # 헤더
    ws.append([
        "관리번호", "사업장명", "소재지전체주소", "도로명전체주소",
        "위생업태명", "인허가일자", "영업상태명", "상세영업상태명",
        "폐업일자", "사업자등록번호",
    ])
    # 데이터
    ws.append(["MGT001", "한식당", "서울시 강남구", "강남대로 1", "한식", "20200101", "영업", "영업중", None, "123-45-67890"])
    ws.append(["MGT002", "중식당", "서울시 서초구", "서초대로 2", "중식", "20210201", "영업", "영업중", None, "098-76-54321"])
    ws.append(["MGT003", "일식당", "서울시 종로구", "종로 3", "일식", "20220301", "폐업", "폐업", "20230601", None])

    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        wb.save(f.name)
        path = f.name
    yield path
    Path(path).unlink(missing_ok=True)


def test_iter_xlsx_rows(sample_xlsx):
    rows = list(_iter_xlsx_rows(sample_xlsx))
    assert len(rows) == 3
    assert rows[0]["shop_name"] == "한식당"
    assert rows[0]["biz_reg_no"] == "1234567890"
    assert rows[1]["biz_reg_no"] == "0987654321"
    assert rows[2]["biz_reg_no"] is None


def test_collect_from_file(sample_xlsx, tmp_db):
    result = collect_from_file(file_path=sample_xlsx, db_path=tmp_db)
    assert result["total"] == 3
    assert result["success"] == 3
    assert result["fail"] == 0

    conn = db.get_connection(tmp_db)
    count = conn.execute("SELECT COUNT(*) as cnt FROM restaurants").fetchone()["cnt"]
    assert count == 3
    conn.close()
