"""공통 유틸리티"""

import logging
import sys
import time
from functools import wraps

from autogather import config


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(name)s: %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(getattr(logging, config.LOG_LEVEL, logging.INFO))
    return logger


def retry(max_retries: int = 3, base_delay: float = 1.0):
    """Exponential backoff 재시도 데코레이터"""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    if attempt < max_retries:
                        delay = base_delay * (2**attempt)
                        logging.getLogger(func.__module__).warning(
                            "재시도 %d/%d (%.1fs 후): %s",
                            attempt + 1,
                            max_retries,
                            delay,
                            e,
                        )
                        time.sleep(delay)
            raise last_exc  # type: ignore[misc]

        return wrapper

    return decorator


def format_biz_reg_no(raw: str) -> str | None:
    """사업자등록번호를 10자리 숫자 문자열로 정규화. 유효하지 않으면 None."""
    if not raw:
        return None
    digits = "".join(c for c in str(raw) if c.isdigit())
    if len(digits) == 10:
        return digits
    return None
