# -*- coding: utf-8 -*-
"""场景：演示开关关闭后仍传 demo 参数。

依据：系统设计说明书 6.3 —— demo 仅在 DEMO_SWITCH_ENABLED=true 时可用，非法值/开关关闭返回 400。
注入：DEMO_SWITCH_ENABLED=false。
预期：/api/ask 带 demo=not_found 返回 400；不带 demo 的正常提问仍返回 200。
"""


def test_demo_switch_off_rejects_demo_param(fault_env, backend, api, record):
    fault_env("DEMO_SWITCH_ENABLED", "false")
    backend.restart()

    token = api.login("student01")
    demo_resp = api.ask(token, "Git Flow 有哪几种分支？", demo="not_found")
    normal_resp = api.ask(token, "Git Flow 有哪几种分支？")

    demo_status = demo_resp["status"]
    demo_message = (demo_resp["body"] or {}).get("message")
    normal_status = normal_resp["status"]

    record(
        name="演示开关关闭",
        inject="DEMO_SWITCH_ENABLED=false；请求体带 demo=not_found",
        basis="系统设计说明书 6.3 / API-07 演示参数约定",
        expected="带 demo 的请求返回 400；不带 demo 的正常提问仍返回 200",
        actual="带 demo：HTTP %s message=%r；不带 demo：HTTP %s answer_type=%r"
               % (demo_status, demo_message, normal_status, normal_resp["data"].get("answer_type")),
        verdict="守约" if demo_status == 400 and normal_status == 200 else "偏差",
        localization="QaService 在参数校验阶段检查 demoEnabled，关闭时抛 BizException(400)，未静默忽略。",
    )

    assert demo_status == 400, "演示开关关闭时 demo 参数必须被拒绝"
    assert demo_message and "演示开关" in demo_message
    assert normal_status == 200, "关闭演示开关不应影响正常提问"
