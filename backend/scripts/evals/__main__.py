"""从后端目录执行固定评测与结果导出。"""

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import gettempdir
from uuid import uuid4

from .dataset import expand, load_golden
from .report import aggregate, markdown

conversation_strategies = ("full", "recent", "rolling", "mem0")
strategies = (*conversation_strategies, "llmlingua")


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="会话记忆策略评测")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="离线校验固定金标")
    run = commands.add_parser("run", help="运行真实模型评测")
    run.add_argument("--mode", choices=("replay", "e2e"), required=True)
    run.add_argument("--strategy", choices=strategies, nargs="+", default=list(conversation_strategies))
    run.add_argument("--case", nargs="+", help="限制会话用例 ID")
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument("--jobs", type=int, default=4)
    run.add_argument("--output", type=Path, help="保存记录的新目录，默认使用系统临时目录")
    return parser


def main() -> int:
    parser = _parser()
    args = parser.parse_args()
    golden, digest = load_golden()
    if args.command == "validate":
        print(json.dumps({**golden.stats(), "sha256": digest}, ensure_ascii=False))
        return 0

    if args.repeats < 1 or args.jobs < 1:
        parser.error("--repeats 和 --jobs 必须为正整数")
    if "llmlingua" in args.strategy and args.mode != "replay":
        parser.error("LLMLingua-2 在压缩实验和固定回放中运行，请使用 --mode replay")
    from app.core import config
    from app.modules.conversation.schemas import AskParams

    run_id = uuid4().hex
    output = (args.output or Path(gettempdir()) / "githubpro-evals" / run_id).resolve()
    if any(output.is_relative_to(path) for path in ((config.root / "data").resolve(), config.data_dir())):
        parser.error("评测输出目录不能位于应用数据目录中")
    if not config.provider_key():
        parser.error("缺少百炼 API Key，真实评测无法运行")
    cases = [case for case in golden.cases if not args.case or case.id in args.case]
    if args.case and set(args.case) != {case.id for case in cases}:
        parser.error("存在无法识别的用例 ID")
    names = list(dict.fromkeys(args.strategy))
    extractor = {}
    if "llmlingua" in names:
        from app.ai.memory.long_term.llmlingua_adapter import model_id, revision

        extractor = {"llmlingua": {"model": model_id, "revision": revision}}
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error("输出目录已存在，请指定新目录")
    _dump(output / "manifest.json", {
        "id": run_id, "started_at": datetime.now(timezone.utc).isoformat(), "golden_sha256": digest,
        "golden_version": golden.version, "mode": args.mode, "strategies": names, "repeats": args.repeats,
        "cases": [case.id for case in cases], "chat_model": config.chat_model(), "auxiliary_model": config.auxiliary_model(),
        "embedding_model": config.embedding_model(), "tokenizer": config.tokenizer_name(),
        "ask_params": AskParams().model_dump(),
        "document_versions": {key: {"file": doc.file, "version": doc.version} for key, doc in golden.documents.items()},
        **extractor,
    })
    records = []
    expected_turns = {
        case.id: [turn.check.id if turn.check else None for turn in expand(case.turns, golden.padding_text)]
        for case in cases
    }
    expected_controls = {
        case.id: [turn.check.id if turn.check else None for turn in expand(case.other_session, golden.padding_text)]
        for case in cases if case.other_session
    }
    try:
        with (output / "turns.jsonl").open("w", encoding="utf-8") as stream:
            def emit(record: dict) -> None:
                stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                stream.flush()
                records.append(record)

            if args.mode == "replay":
                from .replay import run_replay

                data = os.environ.get("RAG_DATA_DIR")
                os.environ["RAG_DATA_DIR"] = str(output / "stores" / "replay")
                try:
                    asyncio.run(run_replay(golden, cases, names, args.repeats, args.jobs, run_id, emit))
                finally:
                    if data is None:
                        os.environ.pop("RAG_DATA_DIR", None)
                    else:
                        os.environ["RAG_DATA_DIR"] = data
            else:
                from .e2e import run_e2e

                asyncio.run(run_e2e(golden, cases, names, args.repeats, args.jobs, output, emit))
    finally:
        summary = aggregate(
            records, names, {case.id: case.min_compressions for case in cases}, args.mode,
            expected_turns=expected_turns, expected_controls=expected_controls,
            repeats=args.repeats, full_suite=len(cases) == len(golden.cases),
        )
        _dump(output / "report.json", summary)
        (output / "评测报告.md").write_text(markdown(summary), encoding="utf-8")
    print(json.dumps({"output": str(output), "checks": sum(bool(record.get("check")) for record in records)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
