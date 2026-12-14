"""저장된 Git 커밋에서 로컬 발표용 ZIP을 만들고 실제로 풀어 검사한다."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs" / "final"
BACKUP = "PT_오프라인_시연.html"
SEASON = "PT_2027_오프라인_시연.html"
NAME = "자버_급여_PT"
GUIDE = "docs/28_PT_리허설.md"
FIXED = {"PT.cmd", "PT-2027.cmd", "requirements.txt", GUIDE, "docs/27_최종시연_대본.md",
         "data/demo/README.md", "src/jober_payroll/ocr_win.ps1", "scripts/check_season.py",
         "scripts/pt.py", "scripts/pt_lab.py", "scripts/pt_backup.py",
         "scripts/pt_backup.html", "scripts/check_demo.py", "scripts/check_samples.py"}
TEAM = "data/test_ledgers_20261214/엔진입력_8종/"
REPO = "https://github.com/CJI0718/2026_ax_builder_Jober_You_And_1"


def include(name):
    """발표에 필요한 코드·글꼴·가상 원본만 가져온다. 기존 업로드와 실행 로그는 복사하지 않는다."""
    if any(part.startswith(".") for part in name.split("/")):
        return False
    if name in FIXED:
        return True
    if name in ("app/serve_demo.py", "app/serve_real.py"):
        return False
    if name.startswith("app/static/"):
        return name.endswith((".js", ".css", ".svg", ".woff2", "-LICENSE.txt"))
    if name.startswith(("app/templates/", "src/jober_payroll/templates/")):
        return name.endswith(".html")
    if name.startswith(("src/jober_payroll/", "app/")):
        return name.endswith(".py")
    if name.startswith(("data/demo/", "data/demo2027/")):
        return name.endswith(".csv")
    if name.startswith(("data/raw/", TEAM)):
        return name.endswith((".csv", ".xlsx", ".pdf"))
    return False


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def copy_layouts(root, files, commit):
    """판독 방식 비교에서 쓰는 배치표 8개. 기존 모델 대화와 실행 평가는 제외한다."""
    tree = ast.parse((root / "scripts/pt_lab.py").read_text(encoding="utf8"))
    cases = next(ast.literal_eval(n.value) for n in tree.body
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "CASES")
    names = []
    for code, (_, _, *stamps) in cases.items():
        for stamp in stamps:
            matches = [p for p in files if p.startswith(f"loop/llm/runs/{stamp}_카페소라결_2026-11_{code}_")
                       and p.endswith(".xlsx.json")]
            if len(matches) != 1:
                raise RuntimeError(f"{code}의 배치표를 찾을 수 없어요.")
            path = matches[0]
            item = json.loads(git("show", f"{commit}:{path}"))
            summary = {k: item["summary"][k] for k in ("file", "source", "mode") if k in item["summary"]}
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"summary": summary, "spec": item["spec"]}, ensure_ascii=False),
                              encoding="utf8")
            names.append(path)
    if len(set(names)) != 8:
        raise RuntimeError("비교용 배치표 8개를 확인해 주세요.")
    return names


def start_here(commit):
    return fr"""자버 급여 · 팀 유&일
압축을 먼저 모두 풀어 주세요. 이 자료에는 가상 회사와 가상 직원만 들어 있습니다.

1   설치 없이 Chrome 또는 Edge에서 시연 보기
    {SEASON}   팀 최종 대본 · 1~6월 · 40단계
    {BACKUP}        역할별 3분 요약 · 21단계
    실제 시연을 캡처한 화면입니다. 방향키로 앞뒤 화면을 넘길 수 있습니다.
    새 파일을 판독하려면 아래의 앱 실행 방법을 이용하세요.

2   로컬 앱 직접 실행
    Windows에서 Python 3.11 이상과 패키지가 설치되어 있으면 PT-2027.cmd를 두 번 클릭하세요.
    처음 설치할 때는 압축을 푼 폴더의 터미널에서 다음 순서로 실행하세요.
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .\PT-2027.cmd --check
    .\PT-2027.cmd
    macOS나 Linux에서는 필요한 패키지를 설치한 Python 환경에서 python scripts/pt.py --final 을 실행하세요.
    처음 설치할 때는 인터넷이 필요합니다. 서버 창을 닫으면 시연이 끝납니다.

3   2027년 최종 대본   PT-2027.cmd
    데모카페로 바로 체험하기 → 발송 대상 확인 → 지금 보내기 → 다음 시연 메일 받기
    3월 5천 원 차이, 4월 신입 번호 확인, 5월 윤동우 식대 정정, 6월 테스트 행을 확인합니다.
    월별 순서와 확인할 금액은 docs/27_최종시연_대본.md에 있습니다.

4   역할별 3분 시연   PT.cmd
    사전 점검  .\PT.cmd --check
    소상공인   모바일 급여 비서 → 데모카페로 바로 체험하기 → 5명 발송 대상 확인
    급여 담당  8월 수당 확인 → 원본과 대조 → 연장근로수당으로 저장
    대리인     거래처 한눈에 보기 → 가상 거래처 불러오기 → 사무소 확인
    판독 검산  판독 방식 비교 → 실지급액에 10만 원 더하기 → 오류 셀 보기
    자세한 설명은 {GUIDE} 파일에 있습니다.

메일과 명세서는 모의 발송입니다. 가상 파일만 사용해 주세요.
판독 비교는 현재 규칙과 Cascade 및 ReAct의 과거 배치표로 같은 파일을 다시 읽습니다.
발표 모드에서는 외부 AI와 메일에 연결하지 않습니다. 모바일은 웹 화면입니다.
이 압축 파일은 발표용입니다. 개발 및 검증 기록은 저장소의 해당 커밋에 있습니다.
{REPO}/tree/{commit}
"""


def run(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("JOBER_")
           and k not in {"PYTHONPATH", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"}}
    subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=root, env=env, check=True)


def build(channel="chrome", full=False):
    commit = git("rev-parse", "HEAD").decode().strip()
    print("Git", commit, flush=True)
    files = git("ls-tree", "-r", "--name-only", "-z", commit).decode().split("\0")
    names = sorted(n for n in files if include(n))
    for prefix, count in [("data/raw/", 15), ("data/demo/", 7), ("data/demo2027/", 9), (TEAM, 8)]:
        if sum(n.startswith(prefix) and not n.endswith(".md") for n in names) != count:
            raise RuntimeError(f"{prefix} 가상 원본 수가 달라졌어요. 파일 목록을 다시 검토하세요.")
    if not FIXED.issubset(names):
        raise RuntimeError("발표용 파일이 부족해요. 변경 사항을 먼저 커밋하세요.")
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="시연 확인 ", dir=OUT) as tmp:
        base = Path(tmp)
        source = base / "source.zip"
        root = base / "빌드"
        git("archive", "--format=zip", f"--output={source}", commit, "--", *names)
        with ZipFile(source) as z:
            z.extractall(root)
        names.extend(copy_layouts(root, files, commit))
        guide = root / GUIDE
        text = guide.read_text(encoding="utf8").replace("outputs/final/" + BACKUP, BACKUP)
        text = text.replace("outputs/final/" + SEASON, SEASON)
        text = text.replace("](27_최종시안_검증.md)", f"]({REPO}/blob/{commit}/docs/27_최종시안_검증.md)")
        text = text.replace("README의 설치 방법", "00_시작하기.txt의 설치 방법")
        guide.write_text(text, encoding="utf8")
        (root / "00_시작하기.txt").write_text(start_here(commit), encoding="utf-8-sig")
        names.append("00_시작하기.txt")
        run(root, "scripts/pt.py", "--check")
        run(root, "scripts/pt.py", "--final", "--check")
        run(root, "scripts/check_demo.py", "--backup", "--channel", channel)
        run(root, "scripts/check_season.py", "--backup", "--channel", channel)
        backups = [root / "outputs/final" / f for f in (BACKUP, SEASON)]
        package = base / f"{NAME}.zip"
        with ZipFile(package, "w", ZIP_DEFLATED) as z:
            for path in sorted(names):
                z.write(root / path, NAME + "/" + path)
            for html in backups:
                z.write(html, NAME + "/" + html.name)
        dest = base / "발표 리허설"
        with ZipFile(package) as z:
            if z.testzip() or len(z.namelist()) != len(set(names)) + len(backups):
                raise RuntimeError("압축 파일이 손상되었습니다.")
            z.extractall(dest)
        extracted = dest / NAME
        run(extracted, "scripts/pt.py", "--check")
        run(extracted, "scripts/pt.py", "--final", "--check")
        if full:
            run(extracted, "scripts/check_samples.py")
            run(extracted, "scripts/check_demo.py", "--pt", "--channel", channel)
            run(extracted, "scripts/check_season.py", "--width", "1366", "--channel", channel)
        if any((extracted / html.name).read_bytes() != html.read_bytes() for html in backups):
            raise RuntimeError("오프라인 시연 파일을 확인해 주세요.")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        package.replace(OUT / package.name)
        for html in backups:
            html.replace(OUT / html.name)
        print(f"PASS  {len(names) + len(backups)} files · {OUT / package.name} · SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    parser.add_argument("--full", action="store_true", help="압축 해제 후 전체 시료와 브라우저 PT 경로도 검사")
    args = parser.parse_args()
    build(args.channel, args.full)
