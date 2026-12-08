# 故障注入结果

- 执行时间：2026-12-08 19:29:43
- 被测地址：http://127.0.0.1:18080
- 执行方式：`pytest fault_injection/ -v`
- 结论概览：**4 个场景中 2 个守约，2 个偏差**

> 偏差场景的用例用 `xfail(strict=True)` 标记为“已知缺陷预期失败”，以便其余场景保持绿色；
> 删除该标记即可在缺陷修复后转为常规回归断言。

## 1. 场景：演示开关关闭

- 注入方式：DEMO_SWITCH_ENABLED=false；请求体带 demo=not_found
- 依据：系统设计说明书 6.3 / API-07 演示参数约定
- 预期：带 demo 的请求返回 400；不带 demo 的正常提问仍返回 200
- 实际：带 demo：HTTP 400 message='演示开关已关闭，无法使用演示模式'；不带 demo：HTTP 200 answer_type='ai'
- 结论：**守约**
- 定位：QaService 在参数校验阶段检查 demoEnabled，关闭时抛 BizException(400)，未静默忽略。

## 2. 场景：Embedding 服务不可用

- 注入方式：EMBEDDING_BASE_URL=http://127.0.0.1:1；教师上传 fault-test.txt
- 依据：FR-DOC-04 / BR-DOC-03 / AC-DOC-05
- 预期：资料状态最终为“解析失败”，parse_error 非空
- 实际：document_id=10；status='解析失败'；parse_error='建立知识库索引失败：I/O error on POST request for "http://127.0.0.1:1/v1/embeddings": Connection refused: connect'
- 结论：**守约**
- 定位：DocumentParseService 捕获向量化异常并 markFailed，状态机按 ST-DOC 迁移正确。

## 3. 场景：LLM 超时

- 注入方式：LLM_MODE=deepseek；LLM_BASE_URL=http://127.0.0.1:62421（sleep 30s 的本地慢速 mock）
- 依据：系统设计说明书 3.2 失败路径 / AC-QA-03
- 预期：HTTP 200 且 answer_type=keyword，端到端耗时 < 10000ms
- 实际：HTTP 200；answer_type=ai；answer='慢响应'；耗时 30472ms
- 结论：**偏差**
- 定位：实测等待约 30 秒后返回 ai（慢响应的 content 被直接采纳），说明 ChatClient 未设置读超时、也没有“超时即降级”的分支；需为 LLM 客户端配置 connect/read timeout，并把 TimeoutException 统一转为 GeneratorException。

## 4. 场景：LLM 不可用

- 注入方式：LLM_MODE=deepseek；LLM_BASE_URL=http://127.0.0.1:1；LLM_API_KEY=dummy
- 依据：BR-QA-03 / AC-QA-03（FR-QA-04）
- 预期：HTTP 200 且 answer_type=keyword、answer 为空、不返回 500
- 实际：HTTP 500；answer_type=None；answer=None；sources=[]；耗时 403ms；响应 message='服务异常，请稍后重试'
- 结论：**偏差**
- 定位：后端日志显示 ResourceAccessException: Connection refused （POST http://127.0.0.1:1/v1/chat/completions）被 GlobalExceptionHandler 兜底为 500；QaService.resolve 只捕获 GeneratorException，AnswerGenerator.deepseek 未把 Spring AI 异常包装为 GeneratorException。
