# 被测系统（SUT）运行说明

本目录的 `course-qa-source.zip` 是**脱敏、精简后的后端源码**，只保留运行被测系统所需的代码与资源。原项目的《需求分析说明书》《系统设计说明书》等文档已按精简要求剔除；测试仓库中的条款编号仍按这些原始文档引用。

## 1. 脱敏做了什么

已从源码包中移除以下内容（源码功能未改动）：

| 移除项 | 原因 |
| --- | --- |
| `backend/.env` | 含真实 `EMBEDDING_API_KEY` / `LLM_API_KEY` |
| `.pgdata/`、`.postgres/` | 平台相关二进制与数据目录，体积大 |
| `backend/target/` | 编译产物，可由 Maven 重建 |
| `backend/uploads/` | 运行期上传文件，演示文件由 `DataInitializer` 从 `resources/demo-files/` 自动恢复 |
| `frontend/` | 测试方向只调用后端 API，前端非运行必需 |
| 根目录项目文档（需求/设计/里程碑/立项/骨架/技术方案） | 非运行必需，且避免公开课程材料 |
| `start-all.ps1`、`stop-all.ps1`、`backend/start-backend.ps1` | 由本目录的 `start.ps1` / `start.sh` 取代 |
| `backend-run.log`、`frontend-run.log` | 运行日志 |
| `.trae/` | 与本系统运行无关的课程技能包配置 |

包内新增 `backend/.env.example`，所有密钥均为空占位；`backend/src/test/` 下的原 JUnit 用例保留，便于对照已有契约测试（运行它们需要 `mvn test`）。

## 2. 环境要求

- JDK 17、Maven 3.9+
- PostgreSQL 16（本交付包**不再自带便携版**，需自行安装；推荐安装后把 `bin` 加入 PATH）

## 3. 三步启动

```text
① 解压 course-qa-source.zip 到本目录下的 runtime/
② 创建数据库与账号（与 backend/src/main/resources/application-dev.yml 一致）
③ 复制 backend/.env.example 为 backend/.env，填入 EMBEDDING_API_KEY，然后启动
```

### ① 解压

Windows PowerShell：

```powershell
Expand-Archive .\course-qa-source.zip -DestinationPath .\runtime -Force
```

Linux / macOS：

```bash
unzip course-qa-source.zip -d runtime
```

### ② 创建数据库

```sql
CREATE USER courseqa WITH PASSWORD 'courseqa123';
CREATE DATABASE course_qa OWNER courseqa;
```

```bash
psql -U postgres -c "CREATE USER courseqa WITH PASSWORD 'courseqa123';"
psql -U postgres -c "CREATE DATABASE course_qa OWNER courseqa;"
```

表结构与演示数据由 Flyway 在首次启动时自动执行 `V1~V4`（3 账号、3 课程、8 资料、22 分段）。

### ③ 配置并启动

```powershell
Copy-Item .\runtime\backend\.env.example .\runtime\backend\.env
notepad .\runtime\backend\.env      # 至少填写 EMBEDDING_API_KEY
.\start.ps1                          # Windows；Linux/macOS 用 ./start.sh
```

健康检查：

```bash
curl http://127.0.0.1:8080/api/health
# {"code":0,"data":{"status":"ok"},"message":"ok"}
```

演示账号（密码 `123456`）：`student01`（学生）、`teacher01`（教师）、`admin01`（管理员）。

## 4. 重要限制（请务必先读）

1. **`LLM_MODE=mock` 不等于完全离线。** mock 只关闭生成层的大模型调用；问题检索仍调用 `EMBEDDING_BASE_URL` 的向量化服务（`BAAI/bge-m3`）。
   - 没有可用的 `EMBEDDING_API_KEY` 时：`/api/ask` 会在向量化阶段抛异常并返回 500，资料上传会标记为“解析失败”。
   - 这是被测系统的真实行为，已记录在本仓库 `results/fault_injection_results.md` 的 embedding 场景。
2. 启动后内存向量库会在约 5~10 秒内重建 22 条 chunk 索引；健康检查在索引重建前就可能返回 200，探测前建议等待 10 秒或先调用一次 `/api/ask`。
3. 本包未附带 `Dockerfile` / `docker-compose.yml`：原项目未做容器化。Windows/Linux 均按本地 Java + PostgreSQL 方式启动；若需要容器化，需自行补 Dockerfile。
4. `application-dev.yml` 中的数据库口令 `courseqa123` 是本地开发默认值，不是生产密钥；`JWT_SECRET` 已在 `.env.example` 中给出可运行的示例值。

## 5. 供故障注入使用的环境变量

故障注入用例需要能重启后端并注入环境变量。在本仓库根目录运行测试前，请先停止外部启动的后端，然后设置：

```powershell
$env:SUT_ROOT = ".\sut\runtime"     # 解压后的源码根目录
$env:SUT_JAVA = "D:\Java\jdk-17\bin\java.exe"   # 可选，默认 java
```

测试框架会用 `sut/runtime/backend/.env` 作为基线，启动并持有后端进程，逐个场景注入后重启，测试结束恢复基线。若使用自定义启动方式，可设置 `SUT_RESTART_CMD`。
