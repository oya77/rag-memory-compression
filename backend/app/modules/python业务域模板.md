# Python 业务域模板

**新增业务域时，先明确数据模型和接口边界，再按实际需要建包。** 目录名使用小写英文和下划线，将下例的 `domain` 替换为具体业务名。可以参考现有的 [知识库业务域](./knowledge) 和 [会话业务域](./conversation)。

## 业务说明

| 项目 | 填写内容 |
| --- | --- |
| 业务范围 | 谁使用这个业务域，需要完成哪些操作 |
| 数据模型 | 表、关键字段、关联、唯一性和状态规则 |
| 接口 | 请求方法、路径、输入、成功返回和主要错误 |
| 边界 | 所需权限、写入事务、状态变更和失败行为 |
| 验收 | 至少覆盖一条正常流程，以及最容易出错的边界 |

## 推荐结构

```text
app/modules/domain/
├── __init__.py
├── models.py
├── schemas.py
├── repository.py
├── service.py
└── router.py
```

| 文件 | 职责 |
| --- | --- |
| `models.py` | 使用项目的 SQLAlchemy `Base` 定义持久化模型和约束 |
| `schemas.py` | 定义请求、响应和输入校验 |
| `repository.py` | 有业务专属查询时封装数据访问，通用操作可复用 `RecordRepository` |
| `service.py` | 编排业务规则，用 `UnitOfWork` 或 `transactional` 管理写入事务 |
| `router.py` | 声明 FastAPI 路由，从 `get_db` 获取会话，调用服务并返回统一响应 |

## 接入检查

1. 在 [model_registry.py](../model_registry.py) 中导入新域的模型，让启动流程注册数据库表。
2. 在 [router_registry.py](../router_registry.py) 中挂载新域的路由。该文件统一添加 `/api/v1` 前缀。
3. 路由通过服务访问数据。需要修改已有数据库结构时，在 `migrations/` 补充兼容升级，并验证已有记录仍可读取。
4. 业务测试放在 `tests/modules/`，跨接口或数据库的测试放在 `tests/integration/`。使用测试配置隔离数据库和日志。
