"""수집 모듈 테스트"""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from autogather import db
from autogather.collector import parse_xlsx, collect_from_file


@pytest.fixture
def tmp_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    db.init_db(path)
    yield path
    Path(path).unlink(missing_ok=True)


@pytest.fixture
def sample_xlsx():
    """테스트용 xlsx 파일 생성"""
    df = pd.DataFrame(
        {
            "관리번호": ["MGT001", "MGT002", "MGT003"],
            "사업장명": ["한식당", "중식당", "일식당"],
            "소재지전체주소": ["서울시 강남구", "서울시 서초구", "서울시 종로구"],
            "도로명전체주소": ["강남대로 1", "서초대로 2", "종로 3"],
            "위생업태명": ["한식", "중식", "일식"],
            "인허가일자": ["20200101", "20210201", "20220301"],
            "영업상태명": ["영업", "영업", "폐업"],
            "상세영업상태명": ["영업중", "영업중", "폐업"],
            "폐업일자": [None, None, "20230601"],
            "사업자등록번호": ["123-45-67890", "098-76-54321", None],
        }
    )
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        df.to_excel(f.name, index=False, engine="openpyxl")
        yield f.name
    Path(f.name).unlink(missing_ok=True)


def test_parse_xlsx(sample_xlsx):
    df = parse_xlsx(sample_xlsx)
    assert len(df) == 3
    assert "shop_name" in df.columns
    assert "biz_reg_no" in df.columns
    # 사업자등록번호 정규화 확인
    assert df.iloc[0]["biz_reg_no"] == "1234567890"
    assert df.iloc[1]["biz_reg_no"] == "0987654321"
    assert pd.isna(df.iloc[2]["biz_reg_no"])


def test_collect_from_file(sample_xlsx, tmp_db):
    result = collect_from_file(file_path=sample_xlsx, db_path=tmp_db)
    assert result["total"] == 3
    assert result["success"] == 3
    assert result["fail"] == 0

    conn = db.get_connection(tmp_db)
    count = conn.execute("SELECT COUNT(*) as cnt FROM restaurants").fetchone()["cnt"]
    assert count == 3
    conn.close()
