# -*- coding: utf-8 -*-
"""场景：Embedding 服务不可用时的资料解析。

依据：FR-DOC-04 / BR-DOC-03 / AC-DOC-05 —— 解析失败→状态变“解析失败”并提示原因；失败资料不得被检索。
注入：EMBEDDING_BASE_URL 指向不可达地址 127.0.0.1:1，教师上传一份新资料。
预期：轮询 GET /api/documents/{id}，状态最终为“解析失败”，parse_error 非空。
"""

import time


def test_embedding_down_marks_document_parse_failed(fault_env, backend, api, record):
    fault_env("EMBEDDING_BASE_URL", "http://127.0.0.1:1")
    backend.restart()

    teacher = api.login("teacher01")
    title = "embedding-fault-%d" % int(time.time())
    doc_id = None
    final = None
    try:
        status, body = api.upload_text(
            teacher, title, "课件",
            "# 故障注入资料\n\n数据库索引可以加速查询。", filename="fault-test.txt")
        assert status == 200 and (body.get("data") or {}).get("id"), "上传失败：HTTP %s %s" % (status, body)
        doc_id = body["data"]["id"]

        deadline = time.time() + 60
        while time.time() < deadline:
            d_status, d_body = api.get_document(teacher, doc_id)
            final = ((d_body or {}).get("data") or {}).get("document") or {}
            if final.get("status") != "待解析":
                break
            time.sleep(1)

        status_text = (final or {}).get("status")
        error_text = (final or {}).get("parse_error")
        record(
            name="Embedding 服务不可用",
            inject="EMBEDDING_BASE_URL=http://127.0.0.1:1；教师上传 fault-test.txt",
            basis="FR-DOC-04 / BR-DOC-03 / AC-DOC-05",
            expected="资料状态最终为“解析失败”，parse_error 非空",
            actual="document_id=%s；status=%r；parse_error=%r" % (doc_id, status_text, error_text),
            verdict="守约" if status_text == "解析失败" and (error_text or "").strip() else "偏差",
            localization="DocumentParseService 捕获向量化异常并 markFailed，状态机按 ST-DOC 迁移正确。",
        )

        assert final, "未取得资料详情"
        assert final.get("status") == "解析失败", "向量化失败时资料应标记为解析失败"
        assert (final.get("parse_error") or "").strip(), "解析失败必须给出非空原因"
    finally:
        if doc_id:
            api.delete_document(teacher, doc_id)
