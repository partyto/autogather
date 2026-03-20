"""DB 모듈 테스트"""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from autogather import db


@pytest.fixture
def tmp_db():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    db.init_db(path)
    yield path
    Path(path).unlink(missing_ok=True)


def test_init_db_creates_tables(tmp_db):
    conn = db.get_connection(tmp_db)
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    ]
    conn.close()
    assert "restaurants" in tables
    assert "check_history" in tables
    assert "sync_log" in tables


def test_upsert_restaurants(tmp_db):
    conn = db.get_connection(tmp_db)
    rows = [
        {
            "management_no": "MGT001",
            "biz_reg_no": "1234567890",
            "shop_name": "테스트식당",
            "address": "서울시 강남구",
            "road_address": "서울시 강남구 테헤란로 1",
            "category": "한식",
            "permit_date": "20200101",
            "local_status": "영업",
            "local_detail_status": "영업중",
            "local_closure_date": None,
        },
        {
            "management_no": "MGT002",
            "biz_reg_no": "0987654321",
            "shop_name": "맛집",
            "address": "서울시 서초구",
            "road_address": None,
            "category": "중식",
            "permit_date": "20210301",
            "local_status": "영업",
            "local_detail_status": "영업중",
            "local_closure_date": None,
        },
    ]
    count = db.upsert_restaurants(conn, rows)
    conn.commit()
    assert count == 2

    # 중복 UPSERT
    rows[0]["shop_name"] = "테스트식당 수정"
    count = db.upsert_restaurants(conn, rows)
    conn.commit()
    assert count == 2

    row = conn.execute(
        "SELECT shop_name FROM restaurants WHERE management_no = 'MGT001'"
    ).fetchone()
    assert row["shop_name"] == "테스트식당 수정"
    conn.close()


def test_update_nts_status(tmp_db):
    conn = db.get_connection(tmp_db)
    db.upsert_restaurants(
        conn,
        [
            {
                "management_no": "MGT001",
                "biz_reg_no": "1234567890",
                "shop_name": "테스트",
                "address": None,
                "road_address": None,
                "category": None,
                "permit_date": None,
                "local_status": None,
                "local_detail_status": None,
                "local_closure_date": None,
            }
        ],
    )
    conn.commit()

    # 최초 상태 설정
    updated = db.update_nts_status(conn, "1234567890", "계속사업자", "일반과세자", None)
    conn.commit()
    assert updated is True

    # 상태 변경 → 이력 기록
    updated = db.update_nts_status(conn, "1234567890", "폐업자", "일반과세자", "20240101")
    conn.commit()
    assert updated is True

    history = conn.execute(
        "SELECT * FROM check_history WHERE prev_status = '계속사업자'"
    ).fetchone()
    assert history is not None
    assert history["new_status"] == "폐업자"

    # 존재하지 않는 사업자번호
    updated = db.update_nts_status(conn, "0000000000", "폐업자", "일반과세자", None)
    assert updated is False
    conn.close()


def test_get_unchecked_biz_numbers(tmp_db):
    conn = db.get_connection(tmp_db)
    for i in range(5):
        db.upsert_restaurants(
            conn,
            [
                {
                    "management_no": f"MGT{i:03d}",
                    "biz_reg_no": f"{i:010d}",
                    "shop_name": f"식당{i}",
                    "address": None,
                    "road_address": None,
                    "category": None,
                    "permit_date": None,
                    "local_status": None,
                    "local_detail_status": None,
                    "local_closure_date": None,
                }
            ],
        )
    conn.commit()

    results = db.get_unchecked_biz_numbers(conn, limit=3)
    assert len(results) == 3

    results = db.get_unchecked_biz_numbers(conn)
    assert len(results) == 5
    conn.close()


def test_get_stats(tmp_db):
    conn = db.get_connection(tmp_db)
    stats = db.get_stats(conn)
    assert stats["total"] == 0
    assert stats["active"] == 0
    conn.close()


def test_sync_log(tmp_db):
    conn = db.get_connection(tmp_db)
    log_id = db.create_sync_log(conn, "check")
    assert log_id > 0

    db.finish_sync_log(conn, log_id, 100, 95, 5)
    row = conn.execute("SELECT * FROM sync_log WHERE id = ?", (log_id,)).fetchone()
    assert row["status"] == "completed"
    assert row["total_count"] == 100
    conn.close()
