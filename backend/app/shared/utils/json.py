"""用于模型输入和前端事件的紧凑 JSON。"""

import json


def encode_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
