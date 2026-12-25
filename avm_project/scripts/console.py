"""한국어 Windows(cp949)에서 출력이 파이프로 잡히면 `—` 같은 문자가 UnicodeEncodeError 를 낸다."""
import sys


def tolerate_console_encoding() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
