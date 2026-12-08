# -*- coding: utf-8 -*-
"""场景：LLM 响应超时。

依据：系统设计说明书 3.2 失败路径 —— 模型超时/异常→降级为关键词检索，不抛 500。
注入：LLM_MODE=deepseek，LLM_BASE_URL 指向本地慢速 mock（固定 sleep 30 秒后返回正常 OpenAI 响应）。
预期：HTTP 200，answer_type=keyword，端到端耗时 < 10 秒，不返回 500。
"""

import pytest

pytestmark = pytest.mark.xfail(
    strict=True,
    reason="已知缺陷：未配置 LLM 客户端超时，慢模型响应被原样等待并作为 ai 回答返回（实测约 30 秒）",
)

TIMEOUT_THRESHOLD_MS = 10_000


def test_llm_timeout_degrades_within_threshold(fault_env, backend, api, record, slow_llm_server):
    fault_env("LLM_MODE", "deepseek")
    fault_env("LLM_BASE_URL", slow_llm_server)
    fault_env("LLM_API_KEY", "dummy-key-for-fault-injection")
    backend.restart()

    token = api.login("student01")
    resp = api.ask(token, "SQL 注入怎么防？", timeout=120)
    status = resp["status"]
    data = resp["data"]
    answer_type = data.get("answer_type")
    answer = data.get("answer")

    record(
        name="LLM 超时",
        inject="LLM_MODE=deepseek；LLM_BASE_URL=%s（sleep 30s 的本地慢速 mock）" % slow_llm_server,
        basis="系统设计说明书 3.2 失败路径 / AC-QA-03",
        expected="HTTP 200 且 answer_type=keyword，端到端耗时 < %dms" % TIMEOUT_THRESHOLD_MS,
        actual="HTTP %s；answer_type=%s；answer=%r；耗时 %dms"
               % (status, answer_type, (answer or "")[:80], resp["elapsed_ms"]),
        verdict="偏差",
        localization=("实测等待约 30 秒后返回 ai（慢响应的 content 被直接采纳），"
                      "说明 ChatClient 未设置读超时、也没有“超时即降级”的分支；"
                      "需为 LLM 客户端配置 connect/read timeout，并把 TimeoutException 统一转为 GeneratorException。"),
    )

    assert status == 200
    assert answer_type == "keyword", "模型超时应降级为关键词检索"
    assert resp["elapsed_ms"] < TIMEOUT_THRESHOLD_MS, "端到端耗时超过超时阈值"
