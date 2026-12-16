# -*- coding: utf-8 -*-

import os
import sys
from loguru import logger

logger.remove()
console_enabled = True

custom_format = "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> - <level>{message}</level>"

logger.add(
    sink=sys.stderr,
    format=custom_format,
    level="DEBUG",
    colorize=True,
    filter=lambda record: console_enabled,
    enqueue=True
)

script_path = os.path.split(os.path.realpath(sys.argv[0]))[0]

logger.add(
    f"{script_path}/logs/streamget.log",
    level="DEBUG",
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} - {message}",
    filter=lambda i: i["level"].name != "INFO" and not i["extra"].get("recorder"),
    serialize=False,
    enqueue=True,
    retention=1,
    rotation="300 KB",
    encoding='utf-8'
)

logger.add(
    f"{script_path}/logs/PlayURL.log",
    level="INFO",
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {message}",
    filter=lambda i: i["extra"].get("play_url", False),
    serialize=False,
    enqueue=True,
    retention=1,
    rotation="300 KB",
    encoding='utf-8'
)

logger.add(
    f"{script_path}/logs/recorder.log",
    level="DEBUG",
    filter=lambda record: not record["extra"].get("play_url"),
    rotation="5 MB",
    retention=3,
    enqueue=True,
    encoding="utf-8",
)


def disable_console_log():
    global console_enabled
    console_enabled = False
