"""组织传给模型的证据和最终回答引用。"""

import re

from app.shared.utils.json import encode_json

citation_pattern = re.compile(r"\[([1-9][0-9]?)\]")


def answer_input(question: str, query: str, chunks: list[dict]) -> str:
    evidence = [
        {key: chunk[key] for key in ("number", "file_name", "text", "page", "section")}
        for chunk in chunks
    ]
    return encode_json({"question": question, "search_query": query, "evidence": evidence})


def answer_citations(answer: str, chunks: list[dict]) -> list[dict]:
    cited = {int(number) for number in citation_pattern.findall(answer)}
    for chunk in chunks:
        chunk["cited"] = chunk["number"] in cited
    return [
        {
            key: value for key, value in chunk.items()
            if key not in ("cited", "score", "chunk_index", "version_number", "token_count")
        }
        for chunk in chunks if chunk["cited"]
    ]
