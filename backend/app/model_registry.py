"""启动时汇总业务数据库模型。"""


def register_models() -> None:
    """在创建表前导入全部业务模型。"""
    from app.modules.knowledge import models as knowledge_models  # noqa: F401
    from app.modules.conversation import models as conversation_models  # noqa: F401
    from app.modules.conversation import compression_models  # noqa: F401
