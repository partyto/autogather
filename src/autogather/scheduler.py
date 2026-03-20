"""스케줄러 모듈 - 매일 자동으로 폐업 상태를 확인합니다."""

import signal
import sys

from apscheduler.schedulers.blocking import BlockingScheduler

from autogather import config
from autogather.checker import check_status
from autogather.collector import collect_from_file
from autogather.utils import get_logger

logger = get_logger(__name__)


def _run_check():
    logger.info("=== 스케줄 작업: 폐업 상태 확인 시작 ===")
    try:
        result = check_status()
        logger.info("스케줄 작업 완료: %s", result)
    except Exception as e:
        logger.error("스케줄 작업 실패: %s", e)


def _run_collect():
    logger.info("=== 스케줄 작업: 매장 목록 수집 시작 ===")
    try:
        result = collect_from_file()
        logger.info("스케줄 작업 완료: %s", result)
    except Exception as e:
        logger.error("스케줄 작업 실패: %s", e)


def start():
    """스케줄러 시작

    - 매일 지정 시간에 폐업 상태 확인 (CHECK_HOUR:CHECK_MINUTE)
    - 매월 지정일에 매장 목록 갱신 (COLLECT_DAY일)
    """
    scheduler = BlockingScheduler()

    # 매일 폐업 상태 확인
    scheduler.add_job(
        _run_check,
        "cron",
        hour=config.CHECK_HOUR,
        minute=config.CHECK_MINUTE,
        id="daily_check",
        name="매일 폐업 상태 확인",
    )

    # 매월 1회 매장 목록 갱신
    scheduler.add_job(
        _run_collect,
        "cron",
        day=config.COLLECT_DAY,
        hour=config.CHECK_HOUR,
        minute=0,
        id="monthly_collect",
        name="매월 매장 목록 갱신",
    )

    def _shutdown(signum, frame):
        logger.info("스케줄러 종료 중...")
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    logger.info(
        "스케줄러 시작 (체크: 매일 %02d:%02d, 수집: 매월 %d일)",
        config.CHECK_HOUR,
        config.CHECK_MINUTE,
        config.COLLECT_DAY,
    )
    scheduler.start()
