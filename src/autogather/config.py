"""설정 관리 모듈"""

import os
from pathlib import Path

from dotenv import load_dotenv

# .env 파일 로딩 (프로젝트 루트 기준)
_project_root = Path(__file__).resolve().parent.parent.parent
load_dotenv(_project_root / ".env")


def get(key: str, default: str | None = None) -> str | None:
    return os.getenv(key, default)


def require(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"환경변수 {key}가 설정되지 않았습니다. .env 파일을 확인하세요.")
    return val


# API 키
NTS_API_KEY = get("NTS_API_KEY", "")
RESTAURANT_API_KEY = get("RESTAURANT_API_KEY", "")

# DB 경로
DB_PATH = get("DB_PATH", str(_project_root / "autogather.db"))

# 스케줄러
CHECK_HOUR = int(get("CHECK_HOUR", "2"))
CHECK_MINUTE = int(get("CHECK_MINUTE", "0"))
COLLECT_DAY = int(get("COLLECT_DAY", "1"))

# 로그
LOG_LEVEL = get("LOG_LEVEL", "INFO")

# API 엔드포인트
NTS_STATUS_URL = "https://api.odcloud.kr/api/nts-businessman/v1/status"
LOCALDATA_RESTAURANT_URL = (
    "https://www.localdata.go.kr/datafile/each/07_24_04_P.xlsx"
)
