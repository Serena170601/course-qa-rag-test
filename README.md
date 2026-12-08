# 课程问答系统：RAG 分类探测与故障注入

## 1. 三句话声明

被测系统是一个「教师上传资料 → 解析建索引 → 学生自然语言提问 → 带来源回答 / 未找到 / 关键词降级」的课程知识库问答系统（Spring Boot 3.3.5 + Vue 3）。
被测系统源码以脱敏可运行包形式放在 `sut/`，本仓库只做两件事：**方向一 RAG 分类探测**（`probe_rag.py`）与**方向二 故障注入守约验证**（`fault_injection/`）。
本项目不重复测确定性接口契约（登录、权限、上传校验等），只测**非确定性分类的边界行为**与**外部依赖故障时的降级承诺**。

## 2. 被测系统身份声明

> 被测系统为本人课程项目，我是实现者也是测试者；本仓库价值不在“发现别人系统的缺陷”，而在“以需求文档为独立基线做文档-实现一致性验证和故障注入”。

需求与设计基线来自原课程项目的《需求分析说明书》（BR-QA-01/03、AC-QA-02/03、FR-DOC-04）与《系统设计说明书》（3.2 请求流程、6.3 演示开关、8.4 质量目标、8.5 风险）。按本次精简要求，这两份原始文档**不再随源码包分发**，仓库中的条款编号仍按原文档引用，用于说明测试依据。

## 3. 与已有测试的边界

原项目已有 **28 个 JUnit + MockMvc 接口测试**，覆盖认证与权限、资料格式校验、用户管理、问答记录权限、反馈覆盖、多课程隔离等**确定性契约**。
本项目不重复这些内容，只覆盖两件 JUnit 难以稳定断言的事：

| 本项目 | 已有 JUnit | 是否重叠 |
| --- | --- | --- |
| `answer_type` 分类是否与“资料是否有依据”一致 | 不涉及（不评测 RAG 语义） | 无 |
| 相似度/关键词双闸的边界误杀与误答 | 不涉及 | 无 |
| 模型不可达/超时是否降级、演示开关是否生效 | 不涉及外部依赖故障 | 无 |

## 4. 仓库结构

```text
course-qa-source/
├── README.md
├── 项目说明与成果.md              # 独立的项目说明与成果归档
├── requirements.txt                 # 仅故障注入需要 pytest；探测只用标准库
├── probe_rag.py                     # 方向一：分类探测
├── questions.csv                    # 29 条问题（5 类，47 次运行）
├── docs/
│   └── test_design.md               # 问题集设计 + 双重闸分析 + 校准数据
├── fault_injection/
│   ├── conftest.py                  # 独立注入/恢复、后端重启、结果落盘
│   ├── pytest.ini
│   ├── test_llm_unavailable.py
│   ├── test_llm_timeout.py
│   ├── test_embedding_down.py
│   └── test_demo_switch.py
├── results/
│   ├── probe_results.csv            # 逐次运行记录（47 行）
│   ├── summary.md                   # 一致率/分组/不一致/不稳定/来源命中
│   ├── boundary_scan.md             # 3 条深度判断链（面试重点）
│   ├── fault_injection_results.md   # 4 个故障场景（pytest 自动生成）
│   └── raw_logs/                    # 每次运行的响应片段（47+1 份）
└── sut/
    ├── README-sut.md                # 三步启动被测系统
    ├── course-qa-source.zip         # 脱敏精简源码：仅后端；无项目文档/前端/旧脚本/.env/构建产物
    ├── .env.example
    ├── start.ps1                    # Windows 一键启动（本地 Java + PostgreSQL 16）
    └── start.sh                     # Linux/macOS 对应脚本
```

## 5. 怎么跑

### 5.1 启动 SUT（三条命令）

```powershell
cd sut
Expand-Archive .\course-qa-source.zip -DestinationPath .\runtime -Force
psql -U postgres -c "CREATE USER courseqa WITH PASSWORD 'courseqa123';"
psql -U postgres -c "CREATE DATABASE course_qa OWNER courseqa;"
Copy-Item .\runtime\backend\.env.example .\runtime\backend\.env   # 填入 EMBEDDING_API_KEY
.\start.ps1
```

健康检查 `curl http://127.0.0.1:8080/api/health` 返回 200 后，等待约 10 秒让内存向量索引完成重建。
详细说明与已知限制见 `sut/README-sut.md`（**重要：`LLM_MODE=mock` 仍需可用的 embedding key**）。

### 5.2 跑探测（一条命令）

```powershell
python probe_rag.py --base-url http://127.0.0.1:8080 `
  --questions questions.csv `
  --out results/probe_results.csv `
  --summary results/summary.md `
  --log-dir results/raw_logs
```

没有现成 JWT 时会用 `student01/123456` 自动登录；也可显式传 `--token`。
`--dry-run` 只校验 CSV 字段，不发请求。

> 注意：重跑 probe 会重新生成 `results/summary.md` 的第 1~5 节；第 6 节“运行期外部依赖异常记录”与不一致清单的“人工判断”列是本次人工补充，重跑后需按 `results/boundary_scan.md` 重新补。

### 5.3 跑故障注入（一条命令）

故障注入需要一个**能被测试框架重启**的后端实例。默认在 **18080** 起独立实例，不影响你已运行的 8080：

```powershell
$env:SUT_ROOT = ".\sut\runtime"
$env:SUT_JAVA = "D:\Java\jdk-17\bin\java.exe"   # 可选，默认 java
python -m pytest fault_injection/ -v
```

`fault_injection/conftest.py` 会用 `runtime/backend/.env` 作为基线，逐场景覆盖环境变量、重启、等待 `/api/health`，测试后恢复基线与索引。
若使用 Docker 或自定义脚本，设置 `SUT_RESTART_CMD`（命令需在当前进程环境变量下停止旧实例并按新环境重建）。

## 6. 断言层设计（面试重点）

- **不**比较 `answer` 文本：生成内容非确定性，文本 diff 不是可靠断言。
- **只**比较 `answer_type` 三态枚举：`ai` / `keyword` / `not_found`。
- `answerable_*` 额外断言 `expected_source_doc` 出现在 `sources[].document_title` 中。
- 稳定性：`repeat_times > 1` 的问题多次运行 `answer_type` 必须一致；不一致列入“不稳定清单”，**不判失败但单独列出**——不稳定本身就是发现。
- 预期值以**人工判断资料是否有依据**为准，不以系统实际返回为准；系统返回 not_found 但资料有答案，记为不一致而不是改预期。
- 每次运行写一份 `raw_logs/{question_id}_{run}.json`，截断保存状态码、`answer_type`、`generator`、来源标题/片段、耗时，任意结论可回溯到原始响应。

## 7. 结果与核心发现

- [探测汇总](results/summary.md)：**33 / 47 = 70.2%**。`answerable_std` / `no_answer_std` / `degraded` 均 100%；`answerable_boundary` 42.9%；`no_answer_interfere` 75%。
- [边界深度分析](results/boundary_scan.md)：
  - **Major（假阴性）** bd-01：`MyBatis #{} 和 ${}` 相似度 0.6883 已过线，但符号被分词丢弃，关键词仅 1/2，被第二道闸误杀。
  - **Major（假阳性）** int-01：`PostgreSQL 的 B-tree 索引在 MySQL 中怎么用？` 相似度 0.7495，系统返回带 PostgreSQL 来源的 `ai` 回答——资料从未讲 MySQL，属于“该拒绝却回答”。
  - **Minor（阈值悬崖）** bd-02/03/06：相似度 0.6471/0.6313/0.6334，资料有答案却略低于 0.65。
- [故障注入结果](results/fault_injection_results.md)：**2/4 守约，2/4 偏差**。
  - 守约：Embedding 不可达时上传资料正确标记“解析失败 + parse_error”；演示开关关闭时 `demo` 参数返回 400。
  - 偏差 Major：LLM 不可达返回 **500**（违反 BR-QA-03 / AC-QA-03），根因是 `QaService` 只捕获 `GeneratorException`，Spring AI 的 `ResourceAccessException` 未被包装。
  - 偏差 Major：LLM 慢响应（30 秒）被原样等待并作为 `ai` 返回，**未配置超时、未降级**；端到端实测 30.5 秒，远超设计的降级预期。
- 附加观察：[summary.md 第 6 节](results/summary.md) 记录了一次 embedding 服务偶发 400 被透传为 500；复测 5/5 正常，说明是外部依赖抖动，但暴露 `/api/ask` 对 embedding 故障同样没有降级路径（设计 8.5）。

## 8. 已知限制

- 问题集 29 条是定向测试集，不是统计抽样，不能推断系统整体准确率。
- 探测使用 `LLM_MODE=mock`，目的是隔离生成层波动、只观察分类；真实模型不可用的行为由故障注入单独覆盖。
- LLM 超时用本地慢速 mock（sleep 30 秒）模拟，不是真实网络超时；它验证的是“客户端是否设置超时并降级”，不评估真实 DeepSeek 的 P99。
- 无真实并发/压测；不覆盖前端 UI、鉴权越权等确定性契约（已有 28 个 JUnit）。
- 被测系统的向量库为内存实现，重启后需重建索引；embedding 依赖外部服务，偶发抖动已单独记录。
- 被测系统是课程项目，源码包只保留后端可运行部分；前端、原项目文档与旧启动脚本已剔除，因此不能按原项目 README 做全栈演示，只能按 `sut/README-sut.md` 启动 API。
- 故障注入默认使用 18080 独立实例，与 8080 的日常实例共用同一个数据库；测试会创建并删除一份临时资料，不修改种子数据。
- 每个场景需要重启后端并等待向量索引重建，实测单次约 20~25 秒；4 个场景全量执行约 3.5 分钟（本次 204.73 秒）。这比设计建议的 15 秒长，原因是启动时要重新向量化 22 条 chunk；如需更快，可在故障实例上关闭启动重建或使用本地 embedding 替身，但会降低与真实环境的接近度。
