"""PT 흐름(업로드 → 확인 → 후보 → 규칙 → 명세서 → 발송 → 이력)대로 조작하며 최신 앱 화면 캡처."""
import glob, os, re, subprocess, sys, time, urllib.parse
import requests
sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "shots"); os.makedirs(SHOTS, exist_ok=True)
PROFILE = os.path.join(HERE, "chrome_profile")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
B = "http://127.0.0.1:5057"
WP = urllib.parse.quote("데모카페")


def shot(path, name, h=1000):
    out = os.path.join(SHOTS, name + ".png")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={PROFILE}",
                    "--force-device-scale-factor=1", f"--window-size=1280,{h}", f"--screenshot={out}", B + path],
                   capture_output=True, timeout=60)
    print("shot", name, os.path.exists(out))


def rids(period):
    h = requests.get(f"{B}/c/{WP}/{period}/check").text
    out = {}
    for tr in h.split("<tr")[1:]:
        m = re.search(r"/review/([0-9a-f]+)", tr); n = re.search(r"<b>([^<]+)</b>", tr)
        if m and n:
            out[n.group(1)] = m.group(1)
    return out


def act(r, data):
    resp = requests.post(f"{B}/review/{r}/act", data=data, allow_redirects=False)
    loc = resp.headers.get("Location", "")
    return loc.replace(B, "") if loc else f"/review/{r}"


for _ in range(80):
    try:
        requests.get(B + "/", timeout=2); break
    except Exception:
        time.sleep(0.5)
files = sorted(glob.glob("C:/Users/CJI/dev/2026_ax_builder_Jober_You_And_1/data/demo/*.csv"))
shot("/", "00_empty", 760)
requests.post(B + "/upload", files=[("file", (os.path.basename(f), open(f, "rb"))) for f in files])
shot("/?pick=1", "01_picker", 760)
shot(f"/c/{WP}/2026-08/", "02_home_aug", 1300)
shot(f"/c/{WP}/2026-07/check", "03_jul_check", 900)
shot(f"/c/{WP}/2026-08/check", "04_aug_check", 900)
r8 = rids("2026-08")["하현빈"]
shot(f"/review/{r8}", "05_aug_review", 2600)
loc = act(r8, {"op": "set_item_std", "item": "지급:시간외수당", "std": "연장근로수당", "rule": "on", "reason": "근로계약서"})
shot(loc, "06_aug_after", 900)
shot(f"/c/{WP}/2026-09/check", "07_sep_check", 900)
shot(f"/c/{WP}/2026-11/check", "08_nov_check", 1000)
r12 = rids("2026-12")["하현빈"]
shot(f"/c/{WP}/2026-12/check", "zz_prime12", 400)
shot(f"/review/{r12}", "09_dec_review", 3400)
act(r12, {"op": "set_item_std", "item": "지급:월정급", "std": "기본급", "rule": "on", "reason": "근로계약서"})
act(r12, {"op": "set_item_std", "item": "지급:중식대", "std": "식대", "rule": "on", "reason": "근로계약서"})
shot(f"/c/{WP}/2026-12/check", "10_dec_after", 900)
shot(f"/c/{WP}/2026-08/check", "zz_prime08", 400)
shot(f"/statement/{r8}", "11_statement", 1500)
shot(f"/statement/{r8}?view=review", "11b_statement_review", 2400)
aug = rids("2026-08")
requests.post(B + "/send", data={"rid": list(aug.values()), "channel": "카카오 알림톡",
                                 "next": f"/c/{urllib.parse.unquote(WP)}/2026-08/send"}, allow_redirects=False)
shot(f"/c/{WP}/2026-08/send", "12_send", 1500)
shot(f"/c/{WP}/2026-08/", "13_home_done", 1300)
shot("/rules", "14_rules", 1100)
shot("/log", "15_log", 1100)
# ── 팀원 파트: 사무소 역할·작성처 감지·요청문 받는 곳 (시험 급여대장 15개 추가 업로드)
RAW = sorted(glob.glob("C:/Users/CJI/dev/2026_ax_builder_Jober_You_And_1/data/raw/*"))
requests.post(B + "/upload", files=[("file", (os.path.basename(f), open(f, "rb"))) for f in RAW])
shot("/?pick=1", "20_picker_all", 1300)
pk = requests.get(B + "/?pick=1").text
links = sorted(set(re.findall(r'href="(/c/[^"]+/)"', pk)))
print("companies", [urllib.parse.unquote(l) for l in links])
hs = [l for l in links if "해솔빛" in urllib.parse.unquote(l)][0]
shot(hs + "files", "21_files_origin", 1100)
shot(hs + "settings", "22_settings_suggest", 2400)
wpn, per = urllib.parse.unquote(hs).split("/")[2:4]
requests.post(B + hs + "offices", data={"op": "add", "name": "고른결노무법인", "kind": "노무사",
                                        "roles": ["급여 계산", "4대보험 신고", "노무 자문"], "contact": "",
                                        "source": "급여대장 작성처"})
shot(hs + "settings", "23_settings_office", 2400)
st = requests.get(B + hs + "settings").text
inq = re.findall(r'href="(/inquiry/[^"]+)"', st)
print("inquiry", inq)
if inq:
    shot(inq[0], "24_inquiry_to", 1600)
shot(hs, "25_home_haesol", 1300)
print("done")
