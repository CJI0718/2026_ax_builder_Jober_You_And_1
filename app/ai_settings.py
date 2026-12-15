"""같은 자료함을 사용하는 PC·모바일의 판독 설정. 키는 저장하지 않는다."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import tempfile

from flask import abort, redirect, render_template, request, url_for

from jober_payroll.llm import config, gateway

_FORM_TOKEN = secrets.token_urlsafe(32)


def _read(path, default):
    try:
        value = path.read_text(encoding="utf-8").strip()
        return value if value in config.PROVIDERS else "off"
    except FileNotFoundError:
        return default
    except (OSError, UnicodeError):
        return "off"


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="ascii", delete=False) as tmp:
        tmp.write(value)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def locked(app):
    return bool(app.app.config.get("PT_MODE") or config._env("JOBER_LLM") not in (None, "1"))


def current(app):
    if locked(app):
        return "off"
    default = config.default_provider() if config.enabled() else "off"
    return _read(Path(app.OUT) / "ai" / "provider", default)


def key_present(name):
    try:
        if name == "openai":
            config._key()
        elif name in config.GATEWAY_MODELS:
            gateway.api_key()
        return True
    except (RuntimeError, OSError, UnicodeError):
        return False


def _pin_path(app, source):
    # 이름·내용 중 하나라도 바뀌면 새 자료. 파일명이나 직원 데이터는 설정에 기록하지 않는다.
    with open(source, "rb") as f:
        digest = hashlib.file_digest(f, "sha256")
    digest.update(os.fsencode(os.path.normcase(os.path.basename(source))))
    return Path(app.OUT) / "ai" / "files" / digest.hexdigest()


def remove_upload(app, source):
    """명시적으로 삭제한 원본을 나중에 다시 올리면 새 자료로 처리한다."""
    dest = _pin_path(app, source)
    os.remove(source)
    try:
        dest.unlink(missing_ok=True)
    except OSError:
        pass  # 이전 제한이 남아도 다른 모델로 보내지는 않는다.


def _pin(app, source, choice):
    dest = _pin_path(app, source)
    previous = _read(dest, None)
    if previous is not None:
        return previous
    _write(dest, choice)
    return choice


def read_file(app, path):
    """이전 파일은 설정을 바꿔도 기존 캐시만 사용하며 다른 제공자로 재전송하지 않는다."""
    choice = current(app)
    if locked(app):
        return app.process_file(path, app.STORE, ai_provider="off")
    try:
        pinned = _pin(app, path, choice)
    except OSError:
        result = app.process_file(path, app.STORE, ai_provider="off")
        result.skipped.append("판독 설정을 저장할 수 없어 규칙으로만 읽었어요.")
        return result
    return app.process_file(path, app.STORE, ai_provider=pinned, cache_only=pinned != choice)


def register(app):
    web = app.app
    web.jinja_env.globals["ai_choice"] = lambda: current(app)
    web.jinja_env.globals["ai_names"] = config.PROVIDERS

    @web.before_request
    def check_upload():
        if request.method == "POST" and request.endpoint in ("upload", "file_replace", "mobile.upload"):
            if "ai_at_open" in request.form and request.form["ai_at_open"] != current(app):
                return render_template("message.html", title="판독 설정이 바뀌었어요",
                                       body="아직 파일을 저장하거나 전송하지 않았어요. 화면을 새로 열고 판독 방식을 확인해 주세요."), 409

    @web.route("/preferences/ai", methods=["GET", "POST"])
    def ai_preferences():
        via = request.args.get("via")
        destinations = {"mobile": "mobile.settings", "setup": "mobile.home", "start": "home_root"}
        active = current(app)
        blocked = locked(app)
        available = {k: k == "off" or (not blocked and key_present(k)) for k in config.PROVIDERS}
        error, status = None, 200
        if request.method == "POST":
            if blocked or not secrets.compare_digest(request.form.get("token", "").encode(), _FORM_TOKEN.encode()):
                abort(403)
            choice = request.form.get("provider")
            if request.form.get("previous") != active:
                error, status = "다른 화면에서 설정을 바꿨어요. 현재 선택을 다시 확인해 주세요.", 409
            elif not available.get(choice):
                error, status = "사용할 수 없는 모델이에요. 전용 키 설정을 확인해 주세요.", 400
            else:
                try:
                    # 이전 버전에서 올린 파일이 아직 한 번도 열리지 않은 경우도 보호한다.
                    for file in Path(app.UPLOADS).glob("*"):
                        if file.is_file() and file.name.lower().endswith(app.SUPPORTED):
                            _pin(app, file, active)
                    _write(Path(app.OUT) / "ai" / "provider", choice)
                except OSError:
                    error, status = "저장하지 못했어요. 자료함의 저장 권한을 확인해 주세요.", 503
                else:
                    return redirect(url_for("ai_preferences", via=via if via in destinations else None, saved=choice), 303)
        back = url_for(destinations.get(via, "dashboard"))
        return render_template("ai_preferences.html", active=active, available=available, token=_FORM_TOKEN,
                               error=error, blocked=blocked, back=back, saved=request.args.get("saved") == active), status
