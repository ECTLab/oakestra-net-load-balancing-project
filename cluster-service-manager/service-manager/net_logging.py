import sys
import logging
from logging.handlers import RotatingFileHandler


def configure_logging():
    my_logger = logging.getLogger("cluster_service_manager")
    if my_logger.handlers:
        return my_logger

    format_str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    formatter = logging.Formatter(format_str)

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.DEBUG)
    stdout_handler.setFormatter(formatter)
    rotating_handler = RotatingFileHandler("cm.log", maxBytes=1500, backupCount=2, encoding="utf-8")
    rotating_handler.setFormatter(formatter)
    # Dependency logs share the same file handle and rotation lock.
    logging.basicConfig(handlers=[rotating_handler], level=logging.DEBUG)
    my_logger.propagate = False
    my_logger.addHandler(stdout_handler)
    my_logger.addHandler(rotating_handler)
    return my_logger
