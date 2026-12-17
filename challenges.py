"""Curated Programming & AI Oral Code Defense challenges with line-anchored probes."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class Challenge:
  id: str
  dtmf_key: str
  title: str
  track: str
  difficulty: str
  language: str
  code: str
  probes: list[str]
  expected_concepts: list[str]
  arabic_hint: str

  def to_dict(self) -> dict[str, Any]:
    return asdict(self)


CHALLENGES: dict[str, Challenge] = {
    "python-bsearch": Challenge(
        id="python-bsearch",
        dtmf_key="1",
        title="Python Binary Search & Edge-Case Bug Hunt",
        track="Programming & Algorithms",
        difficulty="Junior–Mid",
        language="python",
        code=(
            "1:  def find_first_ge(nums: list[int], target: int) -> int:\n"
            "2:      left, right = 0, len(nums)\n"
            "3:      while left < right:\n"
            "4:          mid = (left + right) // 2\n"
            "5:          if nums[mid] < target:\n"
            "6:              left = mid + 1\n"
            "7:          else:\n"
            "8:              right = mid\n"
            "9:      return left if left < len(nums) else -1"
        ),
        probes=[
            "On line 2, right is initialized to len(nums) instead of len(nums) - 1. What breaks if we change line 3 from `left < right` to `left <= right`?",
            "Why does line 8 set `right = mid` instead of `right = mid - 1` when finding the FIRST element >= target?",
            "What is the time and space complexity, and what does the function return if `nums` is empty?",
        ],
        expected_concepts=[
            "infinite loop when left == right == mid",
            "preserving mid as a candidate for duplicates / lower bound",
            "O(log n) time, O(1) space, returns -1 on empty list",
        ],
        arabic_hint=(
            "فكّر فيها كده ببساطة: إحنا بندور على أول عنصر أكبر من أو يساوي الـ target. "
            "لو خلينا الشرط في سطر 3 `left <= right` مع `right = mid`، لما `left` و`right` يتساووا الـ loop هتلف للأبد (infinite loop). "
            "جرب دلوقتي تشرحلي ده بالإنجليزي!"
        ),
    ),
    "ai-rag-pipeline": Challenge(
        id="ai-rag-pipeline",
        dtmf_key="2",
        title="AI / RAG Retrieval & Chunking Bug Defense",
        track="AI Engineering",
        difficulty="Mid",
        language="python",
        code=(
            "1:  def retrieve_top_k(query_emb, doc_embs, docs, k=5):\n"
            "2:      scores = []\n"
            "3:      for i, emb in enumerate(doc_embs):\n"
            "4:          score = sum(a * b for a, b in zip(query_emb, emb))\n"
            "5:          scores.append((score, i))\n"
            "6:      scores.sort(reverse=True)\n"
            "7:      return [docs[i] for _, i in scores[:k]]"
        ),
        probes=[
            "Line 4 computes raw dot product instead of cosine similarity. When does that silently rank the wrong document higher?",
            "Line 6 sorts all documents in O(N log N) Python loops. How would you scale this to 1 million chunks in production?",
            "If two chunks come from different versions of a policy PDF and contradict each other, how would you prevent LLM hallucination?",
        ],
        expected_concepts=[
            "unnormalized vector magnitudes bias longer/larger-norm embeddings",
            "vector index (HNSW/IVF/FAISS) + vectorized numpy/batching + top-k heap",
            "metadata filtering, timestamps/versioning, reranker, citation grounding",
        ],
        arabic_hint=(
            "الفرق المهم في سطر 4 إن الـ dot product بيتأثر بطول الـ vector لو مش معموله normalization، بعكس الـ cosine similarity اللي بيقيس الزاوية بس. "
            "وفي الـ production بنستخدم ANN index زي HNSW أو FAISS بدل ما نرتّب مليون عنصر. يلا اشرحلي الفكرة بالإنجليزي!"
        ),
    ),
    "fastapi-rate-limit": Challenge(
        id="fastapi-rate-limit",
        dtmf_key="3",
        title="Async FastAPI Rate-Limiter Race Condition",
        track="Backend & Systems",
        difficulty="Mid–Senior",
        language="python",
        code=(
            "1:  hits: dict[str, list[float]] = {}\n"
            "2:  async def allow_request(user_id: str, limit: int = 10) -> bool:\n"
            "3:      now = time.time()\n"
            "4:      recent = [t for t in hits.get(user_id, []) if now - t < 60]\n"
            "5:      if len(recent) >= limit:\n"
            "6:          return False\n"
            "7:      recent.append(now)\n"
            "8:      hits[user_id] = recent\n"
            "9:      return True"
        ),
        probes=[
            "This works on a single Uvicorn worker, but what breaks if you deploy 4 FastAPI workers behind a load balancer?",
            "Even on 1 worker, why is the in-memory `hits` dict a memory leak over 24 hours of traffic?",
            "How would you implement an atomic sliding-window rate limiter using Redis?",
        ],
        expected_concepts=[
            "per-process memory not shared across workers -> 4x limit bypass",
            "inactive user_id keys never evicted -> unbounded memory growth",
            "Redis ZSET + Lua script or INCR+EXPIRE atomic pipeline",
        ],
        arabic_hint=(
            "المشكلة الأساسية إن dictionary `hits` موجود في رام كل worker لوحده، فلو عندك 4 workers كل واحد هيسمح بـ 10 requests يعني 40 في الدقيقة! "
            "الحل إننا ننقل العداد لـ Redis بـ atomic Lua script أو ZSET مع TTL. جرب تقولها دلوقتي بالإنجليزي!"
        ),
    ),
}


def get_challenge(challenge_id: str | None) -> Challenge:
  if challenge_id and challenge_id in CHALLENGES:
    return CHALLENGES[challenge_id]
  return CHALLENGES["python-bsearch"]


def get_challenge_by_dtmf(digit: str) -> Challenge | None:
  for ch in CHALLENGES.values():
    if ch.dtmf_key == digit:
      return ch
  return None


def list_challenges() -> list[dict[str, Any]]:
  return [ch.to_dict() for ch in CHALLENGES.values()]
