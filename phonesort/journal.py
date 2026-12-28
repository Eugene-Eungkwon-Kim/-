"""이동 기록 저널.

수천 개 파일을 옮기다 중단되면 무엇까지 처리했는지 알 수 없다.
처리 직후 한 줄씩 append 해두고, 다시 실행할 때 이미 끝난 파일을 건너뛴다.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import TextIO

JOURNAL_NAME = ".phonesort_journal.jsonl"


class Journal:
    """JSONL 저널. `enabled=False` 면 아무것도 쓰지 않는다(미리보기 모드)."""

    def __init__(self, path: Path, enabled: bool = True):
        self.path = path
        self.enabled = enabled
        self._handle = None

    def _entries(self):
        """저널을 한 줄씩 읽는다. 깨진 줄은 건너뛴다."""
        if not self.path.exists():
            return
        # 글자 중간에서 잘린 줄이 있어도 나머지는 읽어야 한다
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue  # 중단 시점에 잘린 마지막 줄

    def completed_sources(self) -> set[str]:
        """이미 처리가 끝난 원본 경로 집합.

        `move-failed` 는 원본이 이미 사라졌지만 결과를 신뢰할 수 없다는 기록일
        뿐 '완료'가 아니므로 재개 시 건너뛰기 대상에서 뺀다.
        """
        return {
            entry["source"] for entry in self._entries()
            if entry.get("source") and entry.get("action") != "move-failed"
        }

    def completed_stats(self) -> dict[str, tuple[int, int] | None]:
        """처리가 끝난 원본 경로 → 처리 당시의 (크기, 수정 시각). 옛 항목은 None."""
        return {
            entry["source"]: (entry["size"], entry["mtime_ns"]) if "mtime_ns" in entry else None
            for entry in self._entries()
            if entry.get("source") and entry.get("action") != "move-failed"
        }

    def completed_moves(self) -> dict[str, str]:
        """이전 실행에서 목적지로 옮긴 보존본의 `해시 → 목적지 경로`.

        재개할 때 이미 옮겨진 보존본은 이번 실행의 파일 목록에 없다. 이 기록이
        없으면 남은 사본 중 하나가 새 보존본으로 승격돼 같은 내용이 목적지에
        두 벌 남는다.
        """
        moves = {}
        for entry in self._entries():
            if entry.get("action") != "move":
                continue
            digest, destination = entry.get("digest"), entry.get("destination")
            if digest and destination:
                moves[digest] = destination
        return moves

    def record(self, action: str, source: Path, destination: Path | None = None,
               digest: str | None = None, origin: os.stat_result | None = None) -> None:
        """`origin` 은 옮기기 전 원본의 상태. 같은 이름의 새 파일을 구분하는 데 쓴다."""
        if not self.enabled:
            return
        if self._handle is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self._open_for_append()
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "action": action,
            "source": str(source),
        }
        if destination is not None:
            entry["destination"] = str(destination)
        if digest is not None:
            entry["digest"] = digest
        if origin is not None:
            entry["size"], entry["mtime_ns"] = origin.st_size, origin.st_mtime_ns
        self._handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._handle.flush()

    def _open_for_append(self) -> TextIO:
        """앞선 실행이 줄 중간에서 끊겼으면 줄을 바꾼 뒤 쓴다. 안 그러면 새 기록까지 깨진다."""
        cut = False
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb") as existing:
                existing.seek(-1, os.SEEK_END)
                cut = existing.read(1) != b"\n"
        handle = self.path.open("a", encoding="utf-8")
        if cut:
            handle.write("\n")
        return handle

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
