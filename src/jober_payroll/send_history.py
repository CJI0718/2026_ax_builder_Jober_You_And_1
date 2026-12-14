"""모의 발송 이력. 손상된 줄이 있으면 읽을 수 있는 기록만 표시하고 새 발송은 막는다."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import tempfile


class HistoryError(Exception):
    """기존 이력을 바꾸지 못했으므로 발송 완료로 처리할 수 없다."""


def _valid(entry):
    if not isinstance(entry, dict):
        return False
    for key in ("at", "record_id", "name", "workplace", "channel", "result"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            return False
    if not entry["result"].startswith(("모의 발송 완료", "차단")):
        return False
    # 이전 버전에는 명세서 지문이 없었다. 조회용으로만 표시한다.
    if "version" in entry and (not isinstance(entry["version"], str)
                               or not re.fullmatch(r"[0-9a-f]{64}", entry["version"])):
        return False
    for key in ("file", "kind", "contact", "period", "birth", "by"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            return False
    net = entry.get("net")
    return net is None or bool(re.fullmatch(r"-?\d{1,24}(?:\.\d{1,24})?", str(net)))


def _encode(rows):
    return b"".join((json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode() for row in rows)


class SendHistory:
    def __init__(self, path):
        self.path = Path(path)
        self.rows = []
        self.problem = ""
        self.raw = b""
        try:
            self.raw = self._read()
        except OSError:
            self.problem = "발송 이력을 열 수 없어 발송을 잠시 멈췄어요. 저장 폴더와 읽기 권한을 확인해 주세요."
            return
        damaged = []
        for no, line in enumerate(self.raw.split(b"\n"), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line.decode("utf-8-sig" if no == 1 else "utf-8"))
                if not _valid(row):
                    raise ValueError
                # 단독 서로게이트가 섞이면 화면을 UTF-8로 보낼 수 없다.
                json.dumps(row, ensure_ascii=False, allow_nan=False).encode()
            except (ValueError, RecursionError):
                damaged.append(no)
            else:
                self.rows.append(row)
        if damaged:
            where = ", ".join(f"{i}행" for i in damaged[:4])
            if len(damaged) > 4:
                where += f" 외 {len(damaged) - 4}건"
            self.problem = (f"발송 이력 {where}을 읽을 수 없어요. 중복을 방지하기 위해 발송을 잠시 멈췄어요. "
                            "정상 기록만 표시합니다. 원본을 보관한 뒤 send_log.jsonl을 정상 백업으로 복구해 주세요.")

    def _read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return b""

    def check(self):
        if self.problem:
            raise HistoryError(self.problem)

    def _commit(self, updated):
        """기존 기록을 보존하고 묶음 전체가 저장됐을 때만 교체한다."""
        self.check()
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("wb", dir=self.path.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(updated)
                f.flush()
                os.fsync(f.fileno())
            if self._read() != self.raw:
                raise HistoryError("확인 중 발송 이력이 바뀌었어요. 이력을 다시 열고 남은 직원만 선택해 주세요.")
            os.replace(tmp, self.path)
            self.raw = updated
        except OSError as exc:
            raise HistoryError("발송 이력을 저장하지 못했어요. 저장 공간과 쓰기 권한을 확인한 뒤 다시 시도해 주세요.") from exc
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass  # 저장에 실패한 이유를 임시 파일 정리 오류로 덮지 않는다.

    @contextmanager
    def batch(self):
        self.check()
        entries = []
        yield entries
        if not entries:
            return
        if not all(_valid(x) for x in entries):
            raise HistoryError("발송 이력에 필요한 값이 올바르지 않아요. 직원 정보와 명세서를 다시 확인해 주세요.")
        sep = b"\n" if self.raw and not self.raw.endswith(b"\n") else b""
        self._commit(self.raw + sep + _encode(entries))
        self.rows.extend(entries)

    def remove_company(self, wp):
        """회사 초기화 요청 전용. 정상적으로 읽힌 이력에서만 해당 회사를 제외한다."""
        self.check()
        keep = [x for x in self.rows if x["workplace"] != wp]
        if len(keep) < len(self.rows):
            self._commit(_encode(keep))
            self.rows = keep
