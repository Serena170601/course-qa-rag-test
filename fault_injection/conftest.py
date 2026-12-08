# -*- coding: utf-8 -*-
"""故障注入测试基座。

核心原则：每个场景独立注入、独立恢复，场景之间不污染。

后端启动方式（二选一）：
1. 本地 Java 模式（默认）：由本文件启动/停止 java -jar，默认在 18080 起一个独立实例，
   不影响你已运行在 8080 的实例。需要设置：
     SUT_ROOT  = 解压后的源码根目录（含 backend/），默认 <repo>/sut/runtime
     SUT_JAVA  = JDK17 的 java 可执行文件，默认 java
   .env 基线读取 <SUT_ROOT>/backend/.env；注入项通过进程环境变量覆盖。
2. 自定义重启命令：设置 SUT_RESTART_CMD，命令需在“当前进程环境变量”下停止旧实例并重启，
   例如 docker compose up -d --force-recreate backend。此时不接管进程。
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BASE_URL = os.environ.get("SUT_BASE_URL", "http://127.0.0.1:18080").rstrip("/")
SUT_ROOT = Path(os.environ.get("SUT_ROOT", str(REPO / "sut" / "runtime")))
SUT_JAVA = os.environ.get("SUT_JAVA", "java")
SUT_JAR = Path(os.environ.get("SUT_JAR", str(SUT_ROOT / "backend" / "target" / "course-qa-backend-0.1.0.jar")))
RESTART_CMD = os.environ.get("SUT_RESTART_CMD", "")
BOOT_TIMEOUT = int(os.environ.get("SUT_BOOT_TIMEOUT", "150"))
RESULTS_DIR = REPO / "results"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SCENARIOS = []


def _safe_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _http(method, url, payload=None, token=None, timeout=60):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, _json_or_text(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, _json_or_text(e.read())
    except Exception as e:
        return None, {"_client_error": "%s: %s" % (type(e).__name__, e)}


def _json_or_text(raw):
    text = raw.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except Exception:
        return {"_raw": text[:1000]}


def _parse_dotenv(path):
    env = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def _wait_health(timeout=BOOT_TIMEOUT):
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        status, body = _http("GET", BASE_URL + "/api/health", timeout=3)
        if status == 200:
            return True
        last_error = "HTTP %s %s" % (status, body)
        time.sleep(1)
    raise RuntimeError("等待后端健康检查超时（%ss）：%s" % (timeout, last_error))


def _wait_down(timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, _ = _http("GET", BASE_URL + "/api/health", timeout=2)
        if status is None:
            return True
        time.sleep(0.5)
    return False


class Api:
    def __init__(self, base_url):
        self.base_url = base_url

    def login(self, username, password="123456"):
        status, body = _http("POST", self.base_url + "/api/auth/login",
                             {"username": username, "password": password}, timeout=30)
        data = (body or {}).get("data") or {}
        token = data.get("access_token")
        assert status == 200 and token, "登录失败：HTTP %s %s" % (status, body)
        return token

    def ask(self, token, question, demo=None, timeout=180):
        payload = {"question": question}
        if demo is not None:
            payload["demo"] = demo
        started = time.time()
        status, body = _http("POST", self.base_url + "/api/ask", payload, token, timeout=timeout)
        return {
            "status": status,
            "body": body,
            "data": (body or {}).get("data") or {},
            "elapsed_ms": int((time.time() - started) * 1000),
        }

    def upload_text(self, token, title, category, content, filename="fault-test.txt", course_id=1):
        boundary = "----courseqa" + os.urandom(8).hex()
        content_bytes = content.encode("utf-8")
        body = b"".join([
            ("--" + boundary + "\r\n").encode(),
            ('Content-Disposition: form-data; name="file"; filename="%s"\r\n' % filename).encode(),
            b"Content-Type: text/plain\r\n\r\n",
            content_bytes, b"\r\n",
            ("--" + boundary + "--\r\n").encode(),
        ])
        query = urllib.parse.urlencode({"course_id": course_id, "title": title, "category": category})
        req = urllib.request.Request(
            self.base_url + "/api/documents?" + query, data=body, method="POST",
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "multipart/form-data; boundary=" + boundary})
        try:
            with _OPENER.open(req, timeout=120) as resp:
                return resp.status, _json_or_text(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, _json_or_text(e.read())

    def get_document(self, token, doc_id):
        return _http("GET", self.base_url + "/api/documents/%s" % doc_id, token=token)

    def delete_document(self, token, doc_id):
        return _http("DELETE", self.base_url + "/api/documents/%s" % doc_id, token=token)


class BackendManager:
    def __init__(self):
        self.proc = None
        self.log_path = SUT_ROOT / "backend" / "fault-backend.log"

    @property
    def local_mode(self):
        return not RESTART_CMD

    def _env(self):
        env = _parse_dotenv(SUT_ROOT / "backend" / ".env")
        env.update(os.environ)
        # 保证独立的故障注入实例端口与 SUT_BASE_URL 一致
        port = urllib.parse.urlsplit(BASE_URL).port
        if port:
            env["SERVER_PORT"] = str(port)
        return env

    def start(self):
        if RESTART_CMD:
            subprocess.run(RESTART_CMD, shell=True, env=self._env(), check=True)
        else:
            if not SUT_JAR.exists():
                pytest.exit("未找到 SUT jar：%s\n请先解压 sut/course-qa-source.zip 到 sut/runtime 并构建，"
                            "或设置 SUT_ROOT/SUT_JAR。" % SUT_JAR)
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            log = open(self.log_path, "a", encoding="utf-8", errors="replace")
            log.write("\n===== start %s =====\n" % datetime.now())
            log.flush()
            self.proc = subprocess.Popen(
                [SUT_JAVA, "-jar", str(SUT_JAR)],
                cwd=str(SUT_ROOT / "backend"), env=self._env(),
                stdout=log, stderr=subprocess.STDOUT)
        try:
            _wait_health()
        except Exception:
            self.stop()
            raise

    def stop(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=10)
            self.proc = None
        if not RESTART_CMD:
            _wait_down()

    def restart(self):
        self.stop()
        self.start()


@pytest.fixture(scope="session", autouse=True)
def _stdout_utf8():
    _safe_stdout()


@pytest.fixture(scope="session")
def backend():
    manager = BackendManager()
    yield manager
    manager.stop()


@pytest.fixture(scope="session")
def api():
    return Api(BASE_URL)


@pytest.fixture
def fault_env(backend):
    """记录原始环境变量，测试后恢复并重启回基线。"""
    originals = {}

    def set_env(key, value):
        originals[key] = os.environ.get(key)
        os.environ[key] = value

    yield set_env

    for key, value in originals.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    backend.restart()


@pytest.fixture
def record():
    def _record(**entry):
        SCENARIOS.append(entry)
    return _record


class _SlowChatHandler(BaseHTTPRequestHandler):
    delay = 30

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        time.sleep(self.delay)
        body = json.dumps({
            "id": "chatcmpl-slow",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "slow-mock",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "慢响应"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def slow_llm_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowChatHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield "http://127.0.0.1:%d" % port
    server.shutdown()


def pytest_sessionfinish(session, exitstatus):
    if not SCENARIOS:
        return
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    compliant = sum(1 for s in SCENARIOS if s.get("verdict") == "守约")
    deviated = len(SCENARIOS) - compliant

    lines = [
        "# 故障注入结果",
        "",
        "- 执行时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "- 被测地址：%s" % BASE_URL,
        "- 执行方式：`pytest fault_injection/ -v`",
        "- 结论概览：**%d 个场景中 %d 个守约，%d 个偏差**" % (len(SCENARIOS), compliant, deviated),
        "",
        "> 偏差场景的用例用 `xfail(strict=True)` 标记为“已知缺陷预期失败”，以便其余场景保持绿色；",
        "> 删除该标记即可在缺陷修复后转为常规回归断言。",
        "",
    ]
    for i, s in enumerate(SCENARIOS, start=1):
        lines.extend([
            "## %d. 场景：%s" % (i, s.get("name", "")),
            "",
            "- 注入方式：%s" % s.get("inject", ""),
            "- 依据：%s" % s.get("basis", ""),
            "- 预期：%s" % s.get("expected", ""),
            "- 实际：%s" % s.get("actual", ""),
            "- 结论：**%s**" % s.get("verdict", ""),
            "- 定位：%s" % s.get("localization", "—"),
            "",
        ])
    (RESULTS_DIR / "fault_injection_results.md").write_text("\n".join(lines), encoding="utf-8")
