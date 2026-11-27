# RAG 会话记忆压缩后端

## 目录

| 位置 | 职责 |
| --- | --- |
| `app/core/` | 配置、数据库、异常、响应、中间件和日志 |
| `app/modules/` | 知识库、文档与会话的接口和持久化 |
| `app/ai/` | 问答 Agent、模型适配、短期和长期记忆、RAG 和提示词 |
| `app/shared/` | 跨模块使用的通用类型与工具 |
| `scripts/evals/` | 评测运行与报告导出 |
| `tests/ai/`、`tests/integration/` | AI 组件和接口集成测试 |
| `migrations/` | 启动时应用的 SQLite 兼容升级 |
| `data/` | SQLite、知识索引、上传材料和固定评测数据 |
| `logs/` | 按通道分目录的本地运行日志 |

`app/modules/` 下的业务包是 `knowledge` 和 `conversation`。新增业务时参考 [业务域模板](./app/modules/python业务域模板.md)。业务与存储约定见 [后端架构与存储](./docs/python后端架构与存储.md)。

## 运行和测试

在后端根目录执行命令。

```powershell
.\.venv\scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
.\.venv\scripts\python.exe -B -m pytest
.\.venv\scripts\python.exe -B -m scripts.evals validate
```

后端默认读取 `data/app.db` 和 `data/qdrant/`。文档原件仍随版本保存在 SQLite 中。`data/uploads/` 为需要独立文件存储的场景预留。

## 日志

**应用日志按通道写入 UTF-8 文本文件 `logs/<通道>/YYYY年MM月DD日.log`。** 每条依次包含北京时间（精确到秒）、日志级别（左对齐，占 8 列）、通道、源文件与行号、消息。

```text
2026-11-27 22:00:00 | INFO     | common | main.py:31 | 服务启动
```

普通通道将 `DEBUG` 到 `WARNING` 写入日文件，将 `ERROR` 及以上追加到同通道的固定文件 `error.log`，有异常堆栈时一并记录。`ai` 通道的 `DEBUG` 及以上均写入日文件。Uvicorn 的服务日志归入 `common`，访问日志归入 `http`。

`LOG_DIR` 可指定绝对路径或相对后端根目录的路径。`LOG_LEVEL` 控制终端输出的最低级别，默认为 `INFO`。

HTTP 日志记录请求编号、方法、路径、响应状态、总耗时和传输字节数等概要。请求编号也写入响应的 `X-Request-ID`。日志中的凭据会脱敏。多个本地服务使用各自的 `LOG_DIR`。

测试与隔离评测的日志跟随各自的临时目录。旧版 JSONL 和进程输出原样归档在 `data/datasets/archive/2026-11-27-log-format/`。
