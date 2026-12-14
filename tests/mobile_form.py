"""모바일 발송 대상 화면에서 실제로 표시한 단추와 확인 값을 사용한다."""
import html
import re


def revision(text):
    return re.search(r'name="revision" value="([^"]+)"', text)[1]


def alert_data(text, action="alerts_ok"):
    for form in re.findall(r"<form\b[^>]*>(.*?)</form>", text, re.S):
        if f'name="action" value="{action}"' in form:
            return {"action": action, "args": html.unescape(re.search(r"""name="args" value='([^']+)'""", form)[1])}
    raise AssertionError(f"표시된 알림 단추 없음 {action}")


def confirm_data(c, period, action):
    path = "/m/confirm/" + period
    page = c.get(path)
    assert page.status_code == 200
    for form in re.findall(r"<form\b[^>]*>(.*?)</form>", page.text, re.S):
        fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form))
        if fields.get("do") == action:
            assert fields["batch"]
            return fields
    raise AssertionError(f"표시된 단추 없음 {period} {action}")


def press_confirm(c, period, action):
    return c.post("/m/confirm/" + period, data=confirm_data(c, period, action))
