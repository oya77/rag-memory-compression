"""测试使用内存库，避免写到本地 data 目录。"""

import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
