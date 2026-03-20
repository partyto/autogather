"""SQLite 데이터베이스 관리 모듈"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime

from autogather import config
from autogather.utils import get_logger

logger = get_logger(__name__)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS restaurants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    management_no TEXT UNIQUE,
    biz_reg_no TEXT,
    shop_name TEXT NOT NULL,
    address TEXT,
    road_address TEXT,
    category TEXT,
    permit_date TEXT,
    local_status TEXT,
    local_detail_status TEXT,
    local_closure_date TEXT,
    nts_status TEXT,
    nts_tax_type TEXT,
    nts_closure_date TEXT,
    last_checked_at TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_biz_reg_no ON restaurants(biz_reg_no);
CREATE INDEX IF NOT EXISTS idx_nts_status ON restaurants(nts_status);
CREATE INDEX IF NOT EXISTS idx_last_checked ON restaurants(last_checked_at);
CREATE INDEX IF NOT EXISTS idx_local_status ON restaurants(local_status);

CREATE TABLE IF NOT EXISTS check_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL,
    prev_status TEXT,
    new_status TEXT,
    checked_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (restaurant_id) REFERENCES restaurants(id)
);

CREATE INDEX IF NOT EXISTS idx_history_restaurant ON check_history(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_history_date ON check_history(checked_at);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    total_count INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    fail_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'running'
);
"""


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or config.DB_PATH
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")  # 64MB
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(db_path: str | None = None) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        logger.info("데이터베이스 초기화 완료: %s", db_path or config.DB_PATH)
    finally:
        conn.close()


@contextmanager
def transaction(db_path: str | None = None):
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def upsert_restaurants(conn: sqlite3.Connection, rows: list[dict]) -> int:
    """매장 데이터 UPSERT. management_no 기준 중복 시 업데이트."""
    sql = """
    INSERT INTO restaurants (
        management_no, biz_reg_no, shop_name, address, road_address,
        category, permit_date, local_status, local_detail_status,
        local_closure_date, updated_at
    ) VALUES (
        :management_no, :biz_reg_no, :shop_name, :address, :road_address,
        :category, :permit_date, :local_status, :local_detail_status,
        :local_closure_date, datetime('now')
    )
    ON CONFLICT(management_no) DO UPDATE SET
        biz_reg_no = COALESCE(excluded.biz_reg_no, biz_reg_no),
        shop_name = excluded.shop_name,
        address = excluded.address,
        road_address = excluded.road_address,
        category = excluded.category,
        local_status = excluded.local_status,
        local_detail_status = excluded.local_detail_status,
        local_closure_date = excluded.local_closure_date,
        updated_at = datetime('now')
    """
    count = 0
    for row in rows:
        try:
            conn.execute(sql, row)
            count += 1
        except sqlite3.Error as e:
            logger.warning("UPSERT 실패 (management_no=%s): %s", row.get("management_no"), e)
    return count


def update_nts_status(
    conn: sqlite3.Connection,
    biz_reg_no: str,
    nts_status: str,
    nts_tax_type: str,
    nts_closure_date: str | None,
) -> bool:
    """국세청 상태 업데이트. 상태 변경 시 이력 기록."""
    now = datetime.now().isoformat()

    row = conn.execute(
        "SELECT id, nts_status FROM restaurants WHERE biz_reg_no = ?",
        (biz_reg_no,),
    ).fetchone()
    if not row:
        return False

    prev_status = row["nts_status"]
    conn.execute(
        """UPDATE restaurants
           SET nts_status = ?, nts_tax_type = ?, nts_closure_date = ?,
               last_checked_at = ?, updated_at = ?
           WHERE id = ?""",
        (nts_status, nts_tax_type, nts_closure_date, now, now, row["id"]),
    )

    if prev_status != nts_status:
        conn.execute(
            "INSERT INTO check_history (restaurant_id, prev_status, new_status) VALUES (?, ?, ?)",
            (row["id"], prev_status, nts_status),
        )

    return True


def get_unchecked_biz_numbers(
    conn: sqlite3.Connection, limit: int | None = None
) -> list[tuple[int, str]]:
    """국세청 미확인 또는 오래된 매장의 사업자등록번호 조회."""
    sql = """
    SELECT id, biz_reg_no FROM restaurants
    WHERE biz_reg_no IS NOT NULL AND biz_reg_no != ''
    ORDER BY last_checked_at ASC NULLS FIRST
    """
    if limit:
        sql += f" LIMIT {limit}"
    return [(r["id"], r["biz_reg_no"]) for r in conn.execute(sql).fetchall()]


def create_sync_log(conn: sqlite3.Connection, task_type: str) -> int:
    cur = conn.execute(
        "INSERT INTO sync_log (task_type, started_at, status) VALUES (?, datetime('now'), 'running')",
        (task_type,),
    )
    conn.commit()
    return cur.lastrowid  # type: ignore[return-value]


def finish_sync_log(
    conn: sqlite3.Connection,
    log_id: int,
    total: int,
    success: int,
    fail: int,
    status: str = "completed",
) -> None:
    conn.execute(
        """UPDATE sync_log
           SET finished_at = datetime('now'), total_count = ?, success_count = ?,
               fail_count = ?, status = ?
           WHERE id = ?""",
        (total, success, fail, status, log_id),
    )
    conn.commit()


def cleanup_check_history(conn: sqlite3.Connection, days: int = 90) -> int:
    """오래된 체크 이력 정리. 상태가 변경된 기록은 보존."""
    cur = conn.execute(
        """DELETE FROM check_history
           WHERE checked_at < datetime('now', ?)
           AND prev_status = new_status""",
        (f"-{days} days",),
    )
    count = cur.rowcount
    conn.commit()
    logger.info("%d일 이전 변경 없는 이력 %d건 삭제", days, count)
    return count


def lookup_restaurant(conn: sqlite3.Connection, biz_reg_no: str) -> dict | None:
    """사업자등록번호로 매장 조회"""
    row = conn.execute(
        "SELECT * FROM restaurants WHERE biz_reg_no = ?", (biz_reg_no,)
    ).fetchone()
    if not row:
        return None
    return dict(row)


def get_stats(conn: sqlite3.Connection) -> dict:
    """DB 통계 조회"""
    stats = {}

    row = conn.execute("SELECT COUNT(*) as cnt FROM restaurants").fetchone()
    stats["total"] = row["cnt"]

    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM restaurants WHERE biz_reg_no IS NOT NULL AND biz_reg_no != ''"
    ).fetchone()
    stats["with_biz_no"] = row["cnt"]

    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM restaurants WHERE last_checked_at IS NOT NULL"
    ).fetchone()
    stats["checked"] = row["cnt"]

    for status_name, status_val in [
        ("active", "계속사업자"),
        ("closed", "폐업자"),
        ("suspended", "휴업자"),
    ]:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM restaurants WHERE nts_status = ?",
            (status_val,),
        ).fetchone()
        stats[status_name] = row["cnt"]

    for local_name in ["영업", "폐업", "휴업"]:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM restaurants WHERE local_status LIKE ?",
            (f"%{local_name}%",),
        ).fetchone()
        stats[f"local_{local_name}"] = row["cnt"]

    return stats
