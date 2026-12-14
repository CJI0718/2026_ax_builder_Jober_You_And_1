
# 개인 .env 의 시연 설정(세무사 번호·시연 폴더)이 테스트에 섞이지 않게
import os as _os
_os.environ["JOBER_DEMO_OFFICE_PHONE"] = ""
_os.environ["JOBER_DEMO_DIR"] = ""
