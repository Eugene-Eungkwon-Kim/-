"""콘솔 인코딩 방어."""

import sys


def tolerate_encoding() -> None:
    """cp949 로 리다이렉트하면 `—`, `█`, 이모지 파일명 하나에 작업이 중간에 멈춘다.

    글자를 `?` 로 바꿔서라도 끝까지 진행한다.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
