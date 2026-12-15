# 정일님께 부탁 — 최종본 배포 (2026-12-15)

main = final/merge-20261215 = deploy/render, 커밋 `b1c4564`로 맞춰 놨어요. 평가자가 보려면 아래 3가지가 필요해요.
셋 다 정일님 계정 권한이라 유정이 할 수 없어요.

## 1. 저장소 공개 또는 평가자 초대
- 지금은 비공개라 로그인하지 않은 사람에게는 404가 떠요 (2026-12-15 확인).
- GitHub 저장소 → Settings → General → Danger Zone → Change visibility → Public
  또는 Settings → Collaborators에 평가자 계정 초대
- 공개 전에 `.env`, 실제 회사 급여 파일, 개인 전화번호가 커밋에 없는지 한 번 더 확인해 주세요 (최종 커밋 기준 개인 번호 검색 0건).

## 2. Render 배포
- Render 대시보드 → jober-payroll-demo → **Manual Deploy → Deploy latest commit** (branch `deploy/render`, 자동 배포는 꺼져 있음)
- 지금 링크(https://jober-payroll-demo.onrender.com)는 살아 있지만(/healthz 200) 12-14 버전이에요.
- 배포 후 확인: `/healthz`가 `ok`, `/m`에서 "내 메일 연결"을 누르면 "이 링크에서는 실제 메일함을 연결하지 않아요" 안내가 뜨면 최신이에요.

## 3. 환경변수 확인 + 비밀번호 전달
- Render → Environment
  - `OPENAI_API_KEY`: 들어 있는지 (AI 보조, 하루 30파일)
  - `JOBER_PASSWORD`: 12자 이상 (링크 접속 비밀번호)
  - 나머지(`JOBER_LLM=1`, `JOBER_LLM_MODE=cascade`, `JOBER_LLM_DAILY_FILES=30`)는 render.yaml에 있음
- 비밀번호는 저장소에 적지 말고 유정에게 따로(DM) 알려 주세요. 평가자 안내에 별도로 기재할게요.

## 이번에 바뀐 것 (참고)
- 근로시간 카드 하나로: '세무사에게 묻기 / 그냥 보내기' + 왜 묻는지 + 누가 얼마(원본 위치) (`946ce88`)
- 세무사 참조(CC) 전용 주소 기능 뺌 — 메일 수신 서버가 없어 실제로 못 받음 (`b1c4564`)
- 배포 링크(`app/server.py`, `HOSTED`)에서는 실제 메일함 연결을 막고 시연 메일함·파일 올리기만. 메일 연결은 PC 실사용 모드에서만
- 시험 1,340 통과 (JOBER_LLM=0)
