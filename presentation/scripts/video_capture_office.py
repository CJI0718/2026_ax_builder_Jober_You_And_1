import re, sys, urllib.parse, requests
sys.path.insert(0, ".")
from capture3_shot import shot, B
c = "/c/말랑솔분식/2026-11/"
shot(c + "files", "30_files_origin", 1100)
shot(c + "settings", "31_settings_suggest", 2600)
requests.post(B + urllib.parse.quote(c) + "offices", data={"op": "add", "name": "세무법인 새온결", "kind": "세무사",
              "roles": ["급여 계산", "원천세 신고", "4대보험 신고", "기장·세무"], "contact": "", "source": "급여대장 작성처"})
shot(c + "settings", "32_settings_office", 2600)
st = requests.get(B + urllib.parse.quote(c) + "settings").text
inq = re.findall(r'href="(/inquiry/[^"]+)"', st)
print(inq)
shot(c + "check", "33_prime", 400)
shot(inq[0], "34_inquiry_to", 1700)
