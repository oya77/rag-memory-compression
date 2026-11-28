"""给既有 SQLite 库补上会话压缩字段。"""

from sqlalchemy import inspect

from app.core.database.session import get_engine


async def upgrade_conversation_storage() -> None:
    engine = get_engine()
    if engine.dialect.name != "sqlite":
        return
    additions = {
        "conversations": {
            "compression_method": "VARCHAR(16) NOT NULL DEFAULT 'rolling'",
            "knowledge_base_ids": "JSON",
        },
        "conversation_memory": {"summary_items": "JSON", "mem0_records": "JSON"},
    }
    async with engine.begin() as conn:
        await conn.exec_driver_sql("BEGIN IMMEDIATE")
        for table, fields in additions.items():
            columns = await conn.run_sync(lambda sync: inspect(sync).get_columns(table))
            names = {column["name"] for column in columns}
            for name, definition in fields.items():
                if name not in names:
                    await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
