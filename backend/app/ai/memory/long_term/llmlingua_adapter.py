"""用微软的 LLMLingua-2 多语言分类器抽取可核对的会话原文。"""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from time import perf_counter

from app.ai.llm.providers import dashscope as model
from app.ai.memory.short_term.history import HistoryMessage, count_history, summary_label, summary_text
from app.core.exceptions.errors import BusinessError
from app.core.logging import get_logger

model_id = "microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank"
revision = "5f0c82792b7ea14c6484e015b6a072009496b7f2"
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llmlingua2")
_batch_size = 4
_logger = get_logger("ai")


@dataclass(frozen=True)
class CompressionResult:
    text: str
    items: list[dict]
    metrics: dict
    model: str = model_id
    revision: str = revision


@dataclass(frozen=True)
class Word:
    message_index: int
    word_index: int
    start: int
    end: int
    score: float


@lru_cache(maxsize=1)
def _runtime():
    try:
        import torch
        from transformers import AutoModelForTokenClassification, AutoTokenizer
    except (ImportError, OSError) as exc:
        raise BusinessError(503, "请先安装 LLMLingua-2 的可选 CPU 依赖") from exc

    options = {"revision": revision, "local_files_only": True, "trust_remote_code": False}
    try:
        torch.set_num_threads(min(os.cpu_count() or 1, 4))
        tokenizer = AutoTokenizer.from_pretrained(model_id, use_fast=True, **options)
        classifier = AutoModelForTokenClassification.from_pretrained(model_id, use_safetensors=True, **options)
    except Exception as exc:
        _logger.warning("LLMLingua-2 checkpoint 加载失败 type={}", type(exc).__name__)
        raise BusinessError(503, "无法加载本地 LLMLingua-2 官方权重或 tokenizer，请检查下载和可选依赖") from exc
    if not tokenizer.is_fast or classifier.config.num_labels != 2:
        raise BusinessError(503, "LLMLingua-2 权重或 tokenizer 与预期不符")
    return torch, tokenizer, classifier.eval()


def _score_words(messages: tuple[HistoryMessage, ...]) -> tuple[list[Word], int, float, float]:
    load_started = perf_counter()
    torch, tokenizer, classifier = _runtime()
    load_ms = (perf_counter() - load_started) * 1000
    started = perf_counter()
    encoded = tokenizer(
        [message.content for message in messages],
        truncation=True,
        max_length=classifier.config.max_position_embeddings,
        return_offsets_mapping=True,
        return_overflowing_tokens=True,
        return_special_tokens_mask=True,
    )
    all_ids = encoded["input_ids"]
    owners = encoded["overflow_to_sample_mapping"]
    groups: dict[tuple[int, int], list[tuple[int, int, float]]] = {}
    with torch.inference_mode():
        for start in range(0, len(all_ids), _batch_size):
            stop = min(start + _batch_size, len(all_ids))
            batch = tokenizer.pad({"input_ids": all_ids[start:stop]}, return_tensors="pt")
            # 微软 v0.2.2 实现用类别 1 的概率衡量 token 是否应保留。
            scores = classifier(**batch).logits.softmax(dim=-1)[..., 1].tolist()
            for index, row in enumerate(scores, start=start):
                for position, (offset, special, word) in enumerate(zip(
                    encoded["offset_mapping"][index], encoded["special_tokens_mask"][index], encoded.word_ids(index),
                )):
                    left, right = offset
                    if not special and word is not None and left < right:
                        groups.setdefault((owners[index], word), []).append((left, right, row[position]))
    words = [
        Word(owner, word, parts[0][0], parts[-1][1], sum(item[2] for item in parts) / len(parts))
        for (owner, word), parts in groups.items()
    ]
    return words, sum(len(ids) for ids in all_ids), load_ms, (perf_counter() - started) * 1000


def _extract(messages: tuple[HistoryMessage, ...], words: list[Word]) -> list[dict]:
    if not words:
        return []
    ordered = sorted(words, key=lambda word: (word.message_index, word.word_index))
    spans = []
    head = previous = ordered[0]
    for word in ordered[1:]:
        if word.message_index != previous.message_index or word.word_index != previous.word_index + 1:
            spans.append((head.message_index, head.start, previous.end))
            head = word
        previous = word
    spans.append((head.message_index, head.start, previous.end))
    return [
        {"text": messages[index].content[left:right], "source_message_ids": [messages[index].id],
         "source_start": left, "source_end": right}
        for index, left, right in spans
    ]


def _fit(messages: tuple[HistoryMessage, ...], words: list[Word], budget: int) -> tuple[list[dict], int]:
    ranked = sorted(words, key=lambda word: word.score, reverse=True)
    low, high = 1, len(ranked)
    kept, used = [], 0
    while low <= high:
        middle = (low + high) // 2
        items = _extract(messages, ranked[:middle])
        tokens = count_history((), summary_text(items))
        if tokens <= budget:
            kept, used = items, tokens
            low = middle + 1
        else:
            high = middle - 1
    return kept, used


def _compress(messages: tuple[HistoryMessage, ...], budget: int) -> CompressionResult:
    started = perf_counter()
    input_tokens = count_history(messages, "")
    items, used = [], 0
    classifier_tokens, load_ms, inference_ms = 0, 0.0, 0.0
    called = bool(input_tokens and budget > model.token_count(summary_label))
    if called:
        try:
            words, classifier_tokens, load_ms, inference_ms = _score_words(messages)
            items, used = _fit(messages, words, budget)
        except BusinessError:
            raise
        except Exception as exc:
            _logger.warning("LLMLingua-2 历史压缩失败 type={}", type(exc).__name__)
            raise BusinessError(503, "LLMLingua-2 本地分类器暂不可用") from exc
    return CompressionResult(summary_text(items), items, {
        "called_model": called,
        "input_tokens": input_tokens,
        "output_tokens": used,
        "classifier_input_tokens": classifier_tokens,
        "retained_spans": len(items),
        "load_ms": round(load_ms, 2),
        "inference_ms": round(inference_ms, 2),
        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
    })


async def compress_history(messages: tuple[HistoryMessage, ...], budget: int) -> CompressionResult:
    """在本地执行分类，附带每段原话的同会话消息 ID 与字符范围。"""
    return await asyncio.get_running_loop().run_in_executor(_worker, _compress, messages, budget)
