# -*- coding: utf-8 -*-
"""场景：LLM 服务不可用。

依据：需求 BR-QA-03 / AC-QA-03 —— 模型服务不可用时自动降级，不能抛系统错误。
注入：LLM_MODE=deepseek，LLM_BASE_URL 指向不可达地址 127.0.0.1:1。
预期：/api/ask 返回 200，answer_type=keyword，answer 为空，不是 500。
"""

import pytest

pytestmark = pytest.mark.xfail(
    strict=True,
    reason="已知缺陷：真实模型不可达时返回 500（ResourceAccessException 未被包装为 GeneratorException）",
)


def test_llm_unavailable_degrades_to_keyword(fault_env, backend, api, record):
    fault_env("LLM_MODE", "deepseek")
    fault_env("LLM_BASE_URL", "http://127.0.0.1:1")
    fault_env("LLM_API_KEY", "dummy-key-for-fault-injection")
    backend.restart()

    token = api.login("student01")
    resp = api.ask(token, "Git Flow 有哪几种分支？")
    status = resp["status"]
    data = resp["data"]
    answer_type = data.get("answer_type")
    answer = data.get("answer")
    sources = [s.get("document_title") for s in data.get("sources") or []]

    record(
        name="LLM 不可用",
        inject="LLM_MODE=deepseek；LLM_BASE_URL=http://127.0.0.1:1；LLM_API_KEY=dummy",
        basis="BR-QA-03 / AC-QA-03（FR-QA-04）",
        expected="HTTP 200 且 answer_type=keyword、answer 为空、不返回 500",
        actual="HTTP %s；answer_type=%s；answer=%r；sources=%s；耗时 %sms；响应 message=%r"
               % (status, answer_type, answer, sources, resp["elapsed_ms"],
                  (resp["body"] or {}).get("message")),
        verdict="偏差",
        localization=("后端日志显示 ResourceAccessException: Connection refused "
                      "（POST http://127.0.0.1:1/v1/chat/completions）被 GlobalExceptionHandler 兜底为 500；"
                      "QaService.resolve 只捕获 GeneratorException，AnswerGenerator.deepseek 未把 Spring AI 异常包装为 GeneratorException。"),
    )

    assert status != 500, "模型不可达时不应返回系统错误 500"
    assert status == 200
    assert answer_type == "keyword", "模型不可用时应降级为关键词检索"
    assert not answer, "降级回答的 answer 应为 null 或空"
