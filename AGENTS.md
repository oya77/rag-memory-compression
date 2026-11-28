# 后端测试与临时验证

- 优先运行现有测试，使用 `backend/.venv` 中的 Python，并加 `-B` 避免写入字节码缓存。
- 手动验证优先使用内存 SQLite 和内存 Qdrant。需要验证落盘或重启时，在系统临时目录下创建本次验证专用目录，通过进程环境变量指定绝对路径，例如 `RAG_DATA_DIR`、`DATABASE_URL` 和 `TIKTOKEN_CACHE_DIR`。
- `backend/data` 供应用运行使用，虚拟环境统一放在 `backend/.venv`。运行 `uv` 安装或启动命令前，核对工作目录和最终解释器路径。
- 后端源码按 `app/core`、`app/modules`、`app/ai` 分层。评测入口放在 `backend/scripts/evals/`，固定评测数据放在 `backend/data/datasets/`。
- 常规服务日志写入 `backend/logs/`。临时验收通过 `LOG_DIR` 将日志写入该次验证的系统临时目录。历史验证产物集中放在 `backend/data/datasets/archive/`。

## README 维护

- 更新项目说明、运行命令、配置、评测结果或优化方向时，同步更新根目录的 [中文 README](./README.md) 和 [英文 README](./README.en.md)。两份文档共用架构图、截图与样例。修改后检查语言切换和章节链接。
