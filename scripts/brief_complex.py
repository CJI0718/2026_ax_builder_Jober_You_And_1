"""2026-12-17 합성 시연 기록. check_complex.py와 check_scan.py의 화면으로 오프라인 브리핑을 만든다."""
from argparse import ArgumentParser
from base64 import b64encode
from pathlib import Path
import json

# 첫 여덟 장은 같은 PDF, 뒤 세 장은 별도의 한글·워드 대장이다.
STEPS = [
    ("list-1366", "검토 목록", "세무대리인 · PC", "급여 명세서 열 장이 한 파일로 왔습니다",
     "한 쪽에 한 명씩, 7월 급여 내역 열 건이 담긴 PDF입니다. 원본순으로 훑거나 직원 이름을 검색합니다.", "10명", "검토 대기"),
    ("review-1366", "원본 대조", "세무대리인 · PC", "이 금액은 어디에서 읽었을까요?",
     "정여름 씨의 기본급을 선택했습니다. 오른쪽 항목과 왼쪽 원본의 2쪽 4행 2열이 같이 강조됩니다. 세 가지 합계도 대조합니다.", "4,499,530원", "원본과 같은 기본급"),
    ("owner-390", "사장님 홈", "소상공인 · 모바일 웹", "같은 질문을 한곳에 모읍니다",
     "확인할 사람은 열 명입니다. 사무소에 물을 내용은 한 가지입니다. 같은 사유의 문의를 묶어 보여 줍니다.", "10건 → 1가지", "PDF 쪽별 항목 대조"),
    ("expanded-390", "문의 펼치기", "소상공인 · 모바일 웹", "원본의 몇 쪽인지 바로 찾습니다",
     "문의 한 건을 펼치면 직원별 원본 위치가 나옵니다. 정여름 씨의 두 번째 쪽으로 들어갑니다.", "2쪽 2~7행", "해당 직원의 원본 범위"),
    ("employee-390", "직원 원본", "소상공인 · 모바일 웹", "한 사람의 금액을 따로 봅니다",
     "PC와 같은 파일의 같은 쪽입니다. 한 직원의 원본만 보여 주고 기본급과 실지급액이 나온 위치를 표시합니다.", "4,279,810원", "정여름 씨 실지급액"),
    ("draft-390", "문의 초안", "소상공인 · 모바일 웹", "보내기 전에 내용을 읽습니다",
     "대조할 항목과 원본 위치를 사무소 문의 초안에 모았습니다. 실제 전송은 하지 않았습니다.", "발송 0건", "격리된 시연 자료함"),
    ("confirm-1366", "개별 확인", "세무대리인 · PC", "확인한 한 명에게 근거를 남깁니다",
     "원본과 지급·공제 범위를 대조한 다음 근거를 남깁니다. 쪽마다 항목 위치가 다를 수 있어 전체 확인을 허용하지 않습니다.", "1명", "개별 확인 처리"),
    ("remaining-390", "남은 직원", "소상공인 · 모바일 웹", "남은 아홉 명이 보입니다",
     "같은 자료함을 다시 열면 확인을 마친 정여름 씨만 목록에서 빠집니다. 다음 순서인 3쪽은 계속 검토를 기다립니다.", "10명 → 9명", "확인이 필요한 인원"),
]
for ext, kind, label in [("hwp", "nested", "HWP"), ("hwpx", "pipe", "HWPX"), ("docx", "nested", "DOCX")]:
    text = "표 뒤에 세로줄로 구분한 문단이 이어집니다." if kind == "pipe" else "한 칸짜리 바깥 틀 안에 두 번째 표가 들어 있습니다."
    STEPS.append((f"{ext}-{kind}-review-1366", label, "다른 양식 · "+label, "마지막 직원도 원본과 대조합니다",
                  text+" 뒤쪽의 김라윤 씨를 열어 식대가 담긴 원본 칸과 비교했습니다.", "200,000원", "김라윤 씨 식대"))


EMPLOYERS = [
    ("docx-employer-review-1366", "두 사업장", "세무대리인 · Word", "뒷표에서 회사가 바뀌었습니다",
     "앞의 세 명은 가상카페, 뒤의 일곱 명은 가상제과 소속입니다. 두 번째 표에서는 열 순서까지 달라졌습니다. 왕예진 씨의 소속과 지급일을 제목에서 확인합니다.", "3명과 7명", "한 파일의 두 사업장"),
    ("docx-employer-remaining-390", "소속 확인", "소상공인 · 모바일 웹", "우리 회사 직원만 남습니다",
     "가상제과의 검토 대상자 중 왕예진 씨 한 명을 확인했습니다. 가상카페 세 명은 이 회사의 명단에 보이지 않으며 검토 상태도 그대로입니다.", "7명 → 6명", "가상제과 검토 대상"),
]
SCANS = [
    ("scan200-review-1366", "스캔 대조", "세무대리인 · 스캔 PDF", "식대에서 0 하나가 빠졌습니다",
     "OCR이 김라윤 씨의 식대를 2만 원으로 읽었습니다. 지급 항목을 더하니 총액보다 18만 원 적습니다. 위치를 누르면 스캔에서 20만 원을 확인할 수 있습니다.", "180,000원", "지급 합계 차이"),
    ("scan200-corrected-1366", "금액 수정", "세무대리인 · 검토 이력", "계산이 맞아도 확인이 남습니다",
     "담당자가 원본을 대조하고 수정 근거를 남겼습니다. 세 가지 검산을 통과해도 직원의 이름과 다른 금액까지 대조할 때까지 보류합니다.", "200,000원", "근거를 남긴 수정값"),
    ("scan200-updated-390", "수정 이력", "소상공인 · 모바일 웹", "어느 값이 바뀌었는지 보입니다",
     "처음 읽은 식대와 스캔 조각, 수정한 금액을 한 화면에서 대조합니다. 이 직원의 검토를 끝낸 뒤에도 나머지 여덟 명은 보류 상태였습니다.", "1명씩 확인", "스캔본 일괄 확정 차단"),
]


def build(pdf, documents, target, employers=None, scans=None):
    slides = []
    sources = [(pdf if index < 8 else documents, step) for index, step in enumerate(STEPS)]
    if employers:
        sources.extend((employers, step) for step in EMPLOYERS)
    if scans:
        sources.extend((scans, step) for step in SCANS)
    for index, (folder, (slug, label, role, title, body, metric, meaning)) in enumerate(sources):
        path = folder / (f"pdf-cards-{slug}.png" if index < 8 else f"{slug}.png")
        data = path.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(path.name)
        slides.append(dict(label=label, role=role, title=title, body=body, metric=metric, meaning=meaning,
                           mobile=slug.endswith("-390"), src="data:image/png;base64,"+b64encode(data).decode("ascii")))
    template = Path(__file__).with_name("brief_complex.html").read_text("utf8")
    with target.open("x", encoding="utf8") as f:
        f.write(template.replace("[/*CAPTURES*/]", json.dumps(slides, ensure_ascii=False)))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--pdf", type=Path, required=True, help="PDF 명세서 화면 폴더")
    cli.add_argument("--documents", type=Path, required=True, help="한글·워드 혼합형 화면 폴더")
    cli.add_argument("--employers", type=Path, help="서로 다른 두 사업장의 검토 화면")
    cli.add_argument("--scans", type=Path, help="나눔고딕 식대 20만 원의 오독과 수정 화면")
    cli.add_argument("target", type=Path)
    args = cli.parse_args()
    build(args.pdf, args.documents, args.target, args.employers, args.scans)
