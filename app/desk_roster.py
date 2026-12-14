"""PC 명부 대조. 번호는 원본을 읽는 요청에서만 쓰고 화면 확인용으로 뒷자리만 남긴다."""
from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import secrets
import tempfile
import time

from jober_payroll import delivery

TTL = 15 * 60


def import_rows(upload, workplace, period=None):
    suffix = Path(upload.filename or "").suffix.lower() if upload else ""
    if suffix not in (".xlsx", ".xls", ".csv"):
        return [], "직원 명부는 엑셀이나 CSV 파일을 골라 주세요."
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("roster" + suffix)
            upload.save(path)
            return delivery.read_roster(str(path), workplace=workplace, period=period), ""
    except ValueError as exc:
        return [], str(exc) if str(exc).startswith(("첫 시트", "같은 종류", "명부의 ", "직원 명부")) else "명부의 열과 파일 형식을 확인해 주세요."
    except Exception:
        return [], "명부 파일을 열지 못했어요. 암호가 없는 엑셀이나 CSV를 골라 주세요."


def template(wp, period, rows, example=False):
    """문자열 전용 엑셀. 이 달의 직원과 식별 근거만 넣고 금액은 넣지 않는다."""
    import openpyxl
    from openpyxl.styles import PatternFill, Font
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "시연용 가상 명부" if example else "직원 명부"
    headers = ("사업장명", "귀속월", "이름", "생년월일", "사번", "휴대폰")
    ws.append(headers)
    ws.freeze_panes = "A2"
    for j, width in enumerate((30, 14, 16, 18, 20, 23), 1):
        ws.column_dimensions[get_column_letter(j)].width = width
        cell = ws.cell(1, j)
        cell.fill = PatternFill("solid", fgColor="233667")
        cell.font = Font(b=True, color="FFFFFF")
    for i, row in enumerate(rows, 1):
        e = row["r"].employee
        phone = f"010-0000-{i:04}" if example else ""
        for j, value in enumerate((wp, period, e.name, e.birth, e.emp_no, phone), 1):
            cell = ws.cell(i + 1, j, str(value or ""))
            cell.data_type = "s"
            cell.number_format = "@"
            if j == 6:
                cell.fill = PatternFill("solid", fgColor="F4F9D6")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _fingerprint(rows):
    return tuple(sorted((row["r"].record_id, row["r"].file_sha, delivery.version(row["r"]), row["can"])
                        for row in rows))


@dataclass(frozen=True)
class Preview:
    token: str
    expires: float
    fingerprint: tuple
    recipients: dict


def preview(state, key, rows, roster):
    """다시 올리면 같은 회사·월의 이전 탭은 무효. 미일치 번호를 가상 번호로 대체하지 않는다."""
    contacts = delivery.roster_contacts([row["r"] for row in rows], roster)
    recipients = {}
    for row in rows:
        rid = row["r"].record_id
        contact = contacts[rid]
        row["contact"] = contact
        if row["can"] and contact.phone:
            recipients[rid] = contact.phone
    if not recipients:
        return None
    cache = state.setdefault("desk_rosters", {})
    now = time.monotonic()
    for k in list(cache):
        if cache[k].expires <= now:
            del cache[k]
    if len(cache) >= 32:
        del cache[next(iter(cache))]
    view = Preview(secrets.token_urlsafe(24), now + TTL, _fingerprint(rows), recipients)
    cache[key] = view
    return view


def consume(state, key, rows, token, ids):
    cache = state.get("desk_rosters", {})
    view = cache.get(key)
    if not view or view.token != token:
        return None
    if (view.expires <= time.monotonic() or view.fingerprint != _fingerprint(rows)
            or not ids or not set(ids) <= view.recipients.keys()):
        return None
    return cache.pop(key).recipients
