"""폐업 확인 모듈 테스트"""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from autogather import db
from autogather.checker import _parse_nts_result, check_status


@pytest.fixture
def tmp_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    db.init_db(path)
    yield path
    Path(path).unlink(missing_ok=True)


def _seed_restaurants(db_path, count=3):
    conn = db.get_connection(db_path)
    for i in range(count):
        db.upsert_restaurants(
            conn,
            [
                {
                    "management_no": f"MGT{i:03d}",
                    "biz_reg_no": f"{i + 1:010d}",
                    "shop_name": f"식당{i}",
                    "address": None,
                    "road_address": None,
                    "category": None,
                    "permit_date": None,
                    "local_status": "영업",
                    "local_detail_status": None,
                    "local_closure_date": None,
                }
            ],
        )
    conn.commit()
    conn.close()


def test_parse_nts_result():
    item = {
        "b_no": "1234567890",
        "b_stt": "계속사업자",
        "b_stt_cd": "01",
        "tax_type": "일반과세자",
        "tax_type_cd": "01",
        "end_dt": "",
    }
    result = _parse_nts_result(item)
    assert result["biz_reg_no"] == "1234567890"
    assert result["nts_status"] == "계속사업자"
    assert result["nts_tax_type"] == "일반과세자"
    assert result["nts_closure_date"] is None


def test_parse_nts_result_closed():
    item = {
        "b_no": "0987654321",
        "b_stt": "폐업자",
        "tax_type": "일반과세자",
        "end_dt": "20240115",
    }
    result = _parse_nts_result(item)
    assert result["nts_status"] == "폐업자"
    assert result["nts_closure_date"] == "20240115"


def test_check_status_with_mock(tmp_db):
    _seed_restaurants(tmp_db, 3)

    mock_response = [
        {"b_no": "0000000001", "b_stt": "계속사업자", "tax_type": "일반과세자", "end_dt": ""},
        {"b_no": "0000000002", "b_stt": "폐업자", "tax_type": "일반과세자", "end_dt": "20240101"},
        {"b_no": "0000000003", "b_stt": "휴업자", "tax_type": "간이과세자", "end_dt": ""},
    ]

    with patch("autogather.checker._call_nts_api", return_value=mock_response):
        result = check_status(db_path=tmp_db)

    assert result["total"] == 3
    assert result["success"] == 3
    assert result["fail"] == 0

    # DB 확인
    conn = db.get_connection(tmp_db)
    row = conn.execute(
        "SELECT nts_status FROM restaurants WHERE biz_reg_no = '0000000002'"
    ).fetchone()
    assert row["nts_status"] == "폐업자"
    conn.close()


def test_check_status_empty_db(tmp_db):
    result = check_status(db_path=tmp_db)
    assert result["total"] == 0
