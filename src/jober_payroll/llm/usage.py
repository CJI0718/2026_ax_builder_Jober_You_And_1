"""실험용 OpenAI 표준 단가 추산. 청구서·크레딧·세금과 별개이며 단위는 10억분의 1 달러.

2026-12-15, 기본 30분 쓰기. 단가 출처
https://developers.openai.com/api/docs/pricing
https://developers.openai.com/api/docs/guides/decisions
https://developers.openai.com/api/docs/guides/prompt-caching
"""
from __future__ import annotations

from dataclasses import dataclass

# 토큰 1개당 nanodollar. 예를 들어 $2 / 100만 = 2,000 / 10억.
# 일반 입력, 캐시 읽기, 기본 캐시 쓰기, 출력
RATES = {("decisions", "gpt-6-luna"): (100, 10, 125, 0),
         ("responses", "gpt-6.2-sol"): (2000, 100, 2500, 10000)}


def _count(row, key, default=None):
    n = row.get(key, default)
    if type(n) is not int or n < 0:
        raise ValueError(f"사용량 누락 또는 형식 오류 ({key})")
    return n


@dataclass(frozen=True)
class Usage:
    tokens_in: int
    cached: int
    written: int
    tokens_out: int
    reasoning: int

    @property
    def ordinary(self):
        return self.tokens_in - self.cached - self.written

    @classmethod
    def parse(cls, raw, endpoint):
        if not isinstance(raw, dict):
            raise ValueError("API 사용량 누락")
        details = raw.get("input_tokens_details", {})
        output = raw.get("output_tokens_details", {})
        if not isinstance(details, dict) or not isinstance(output, dict):
            raise ValueError("API 사용량 세부 내역 형식 오류")
        u = cls(_count(raw, "input_tokens"), _count(details, "cached_tokens", 0),
                _count(details, "cache_write_tokens", 0),
                _count(raw, "output_tokens", 0 if endpoint == "decisions" else None),
                _count(output, "reasoning_tokens", 0))
        if u.ordinary < 0 or u.reasoning > u.tokens_out:
            raise ValueError("세부 토큰 수가 전체보다 큼")
        return u

    def nanodollars(self, endpoint, model):
        if (endpoint, model) not in RATES or self.tokens_in > 272000:
            raise ValueError("단가 미등록 혹은 긴 문맥")
        i, c, w, o = RATES[endpoint, model]
        return self.ordinary*i + self.cached*c + self.written*w + self.tokens_out*o
