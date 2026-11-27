"""核对固定回放采用的近期原文窗口。"""

from app.ai.memory.short_term.history import HistoryMessage, MemoryState, PreparedHistory
from app.modules.conversation.schemas import AskParams
from scripts.evals.replay import _comparison_window, _with_recent


def test_recent_baseline_never_inherits_uncompressed_full_window():
    messages = tuple(HistoryMessage(index, "user" if index % 2 else "assistant", str(index)) for index in range(1, 13))
    rows = [{"role": item.role, "content": item.content} for item in messages]
    usage = {"input_tokens": 0, "output_tokens": 0}
    uncompressed = PreparedHistory(rows, MemoryState(),
                                   {"status": "unchanged", "retained_message_ids": list(range(1, 13))}, usage)
    recent = _comparison_window(uncompressed, messages, AskParams())
    assert [row["content"] for row in recent] == ["5", "6", "7", "8", "9", "10", "11", "12"]


def test_compared_methods_receive_identical_raw_window_with_own_summary():
    messages = (HistoryMessage(5, "user", "问题"), HistoryMessage(6, "assistant", "回答"))
    rows = [{"role": "user", "content": "问题"}, {"role": "assistant", "content": "回答"}]
    summary = {"role": "system", "content": "蓝杉 180 元"}
    prepared = PreparedHistory([summary, *rows], MemoryState(compressions=1),
                               {"status": "compressed", "retained_message_ids": [5, 6]}, {})
    window = _comparison_window(prepared, messages, AskParams())
    assert window == rows
    assert _with_recent(prepared, window) == [summary, *rows]
