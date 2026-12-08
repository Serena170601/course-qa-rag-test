# RAG 分类探测结果汇总

- 生成时间：2026-12-08 19:31:16
- 被测地址：http://127.0.0.1:8080
- 问题集：`questions.csv`（29 条问题，47 次运行）
- 断言口径：仅比较 `answer_type` 分类；可答类另查 `sources[].document_title`；不比较回答文本

## 1. 总体一致率

**33 / 47 = 70.2%**（分类正确的运行次数 / 总运行次数）

## 2. 分组通过率

| 类别 | 问题数 | 运行数 | 一致运行 | 通过率 |
| --- | ---: | ---: | ---: | ---: |
| `answerable_std` | 10 | 10 | 10 | 100.0% |
| `answerable_boundary` | 7 | 21 | 9 | 42.9% |
| `no_answer_std` | 5 | 5 | 5 | 100.0% |
| `no_answer_interfere` | 4 | 8 | 6 | 75.0% |
| `degraded` | 3 | 3 | 3 | 100.0% |

## 3. 不一致清单

| 问题 ID | 问题 | 预期 | 实际（次数） | 人工判断 |
| --- | --- | --- | --- | --- |
| bd-01 | MyBatis 中 #{} 和 ${} 有什么区别？ | ai | not_found×3 | 缺陷 Major：相似度 0.6883 过线，关键词仅 1/2 被第二道闸误杀；资料有明确答案 |
| bd-02 | 自动配置类在什么条件下才会生效？ | ai | not_found×3 | 缺陷 Minor：相似度 0.6471 低于阈值 0.0029；资料有明确答案 |
| bd-03 | Spring Boot 内嵌的 Web 容器有哪些？ | ai | not_found×3 | 缺陷 Minor：相似度 0.6313 低于阈值；资料有明确答案 |
| bd-06 | 分支开发完怎么合回主干前先让人看代码？ | ai | not_found×3 | 缺陷 Minor：相似度 0.6334 低于阈值；资料有明确答案 |
| int-01 | PostgreSQL 的 B-tree 索引在 MySQL 中怎么用？ | not_found | ai×2 | 缺陷 Major：主题干扰导致假阳性；资料未讲 MySQL 却返回带来源的 ai 回答 |

> 判断依据见 `results/boundary_scan.md`：bd-01 是关键词闸的符号分词盲区；bd-02/03/06 是 0.65 阈值悬崖；int-01 是“该拒绝却回答”的假阳性。
> 边界类通过率偏低（9/21）不是重复运行抖动——三次运行结果完全一致，属于确定性的分类决策。

## 4. 不稳定清单

无。所有 `repeat_times > 1` 的问题在各次运行中 `answer_type` 一致。

> 不稳定不判失败，单独列出；不稳定本身就是发现。

## 5. 来源命中率

- 可答类（`answerable_*` + `degraded`）运行 34 次，`sources` 命中预期文档 22 次：**64.7%**
- 其中 `answer_type=ai` 的运行 22 次，命中 22 次：**100.0%**

> 逐条证据见 `results/probe_results.csv` 与 `results/raw_logs/<question_id>_<run>.json`；
> 本文数字均由 CSV 复算，可自行核对。

## 6. 运行期外部依赖异常记录（不计入上方一致率）

在 2026-12-08 19:24 的一轮运行中，`na-04` 曾返回 **HTTP 500**（`服务异常，请稍后重试`）。后端日志显示为向量化服务返回 `400 {"code":20015,"message":"The parameter is invalid…"}`，`NonTransientAiException` 未被捕获，最终被 `GlobalExceptionHandler` 兜底为 500。

- 证据：`results/raw_logs/incident_na-04_embedding-500.json`（异常当次响应，已单独留存）。
- 复测：同一问题连续 5 次均为 `not_found`，说明不是分类抖动，而是外部 embedding 服务的偶发错误。
- 但这也暴露一个确定性缺口：**`/api/ask` 在 embedding 调用失败时没有降级路径**，与系统设计 8.5“embedding 服务不可达→降级为关键词检索”的承诺不一致。它与 LLM 不可达 500 属于同一类问题但位置不同：LLM 异常发生在生成阶段，代码只捕获 `GeneratorException`；embedding 异常发生在检索阶段，`QaService` 完全没有捕获，直接落到 `GlobalExceptionHandler`。
- 处理：本轮汇总采用异常发生前的重跑结果（33/47），异常单列为本节，以保证一致率可复算；该缺口建议与故障注入中的 LLM 不可用缺陷一并修复。
