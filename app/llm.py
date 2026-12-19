"""DeepSeek（OpenAI 兼容）语义选片：分块打分 + 合并去重。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

import httpx

def system_prompt(profile: dict | None = None) -> str:
    if not profile:
        return ("你是直播切片编导。给你一段直播的逐句转写（带时间码），"
                "你要挑出最适合剪成 15-90 秒短视频的片段。"
                "判断维度：内容完整 > 情绪峰值 > 金句 > 弹幕。宁可长一点，也不要掐头去尾。"
                "只输出 JSON，不要解释。")
    kinds = "、".join(profile.get("types", {}).keys())
    lo, hi = profile.get("preferred_seconds", [20, 150])
    hooks = "、".join(profile.get("hook_keywords", [])[:8])
    avoid = "、".join(profile.get("avoid", [])[:8])
    gold = "；".join([g for g in (profile.get("gold_examples") or []) if g][:5])
    gold_line = f"用户亲口加星认可的高质量片段（可参考风格）：{gold}\n" if gold else ""
    return (
        f"你是直播切片编导，服务的是「{profile.get('name')}」这个账号。\n"
        f"账号内容类型：{kinds}。偏好时长：{lo}-{hi} 秒。\n"
        f"账号的爆款往往是「说出口的那一句话」，不是画面操作。\n"
        f"判断维度：金句强度 > 情绪峰值 > 弹幕密度 > 类型匹配 > 时长合适。\n"
        f"有钩子的词：{hooks}；要避开的片段特征：{avoid}。\n"
        + gold_line +
        "quote 必须从原文里原样截取（可以只取半句），不要改写。只输出 JSON。"
    )

USER_TMPL = """时段：{start_ts} - {end_ts}（整场视频的时间码）

转写：
{lines}

要求：
1. 选出 0-3 个片段，score 1-10，低于 6 分的不要给；片段长度 20-240 秒都可以，完整优先。
2. start/end 必须落在 {start_s} - {end_s} 之间，并且必须对齐到整句：开头是这句的第一个字，结尾是这句说完之后。宁可多带一句铺垫，也不要从半句切入或半句切断。
3. title 不超过 14 个字；reason 一句话说明为什么值得切。
4. quote 必须是台词里原样出现的一句话（最适合当标题的那句），不要改写。
5. hook_type 从这些里选一个：{types}
6. hook_score 1-10，衡量这句话单独拎出来的冲击力。
7. 宁可少给，不要凑数。没有合适的就返回空数组。

输出格式：
{{"clips":[{{"start":123.4,"end":180.0,"score":8,"hook_score":8,"hook_type":"整活","quote":"原话","title":"标题","reason":"理由"}}]}}"""

PRICE_INPUT_MISS = 0.30   # USD / 1M（峰时）
PRICE_INPUT_HIT = 0.006
PRICE_OUTPUT = 1.20
USD_CNY = 7.2


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    calls: int = 0
    errors: list[str] = field(default_factory=list)

    def cost_cny(self) -> float:
        miss = max(0, self.prompt_tokens - self.cached_tokens)
        usd = (miss / 1e6) * PRICE_INPUT_MISS + (self.cached_tokens / 1e6) * PRICE_INPUT_HIT \
            + (self.completion_tokens / 1e6) * PRICE_OUTPUT
        return usd * USD_CNY

    def summary(self) -> str:
        return (f"调用 {self.calls} 次，输入 {self.prompt_tokens} / 输出 {self.completion_tokens} tokens，"
                f"约 ¥{self.cost_cny():.3f}")


class LLMError(RuntimeError):
    pass


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError("模型没有返回 JSON")
        return json.loads(m.group(0))


class SelectionClient:
    def __init__(self, base_url: str, api_key: str, model: str,
                 concurrency: int = 4, temperature: float = 0.2, timeout: float = 180.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.concurrency = max(1, int(concurrency))
        self.temperature = temperature
        self.timeout = timeout

    # ---------- 基础 ----------
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def test(self) -> list[str]:
        if not self.api_key:
            raise LLMError("还没有填 API Key")
        with httpx.Client(timeout=30) as client:
            r = client.get(f"{self.base_url}/models", headers=self._headers())
            if r.status_code != 200:
                raise LLMError(f"鉴权失败 HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            return [m.get("id", "") for m in data.get("data", [])]

    def _chat(self, messages: list[dict], usage: Usage) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": 4096,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        with httpx.Client(timeout=self.timeout) as client:
            r = client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=payload)
        if r.status_code != 200:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        u = data.get("usage") or {}
        usage.prompt_tokens += int(u.get("prompt_tokens") or 0)
        usage.completion_tokens += int(u.get("completion_tokens") or 0)
        usage.cached_tokens += int((u.get("prompt_cache_hit_tokens") or u.get("cached_tokens") or 0))
        usage.calls += 1
        return data["choices"][0]["message"]["content"]

    # ---------- 标题 ----------
    def title_for(self, text: str, reason: str = "", usage: Usage | None = None,
                  quote: str = "") -> str:
        u = usage or Usage()
        prompt = TITLE_PROMPT.format(text=(text or "")[:1200], reason=(reason or "")[:120],
                                     quote=(quote or "")[:120])
        raw = self._chat([{"role": "system", "content": TITLE_SYSTEM},
                          {"role": "user", "content": prompt}], u)
        return str(_parse_json(raw).get("title") or "").strip()[:40]

    # ---------- 整场校对 ----------
    def proofread(self, lines: list[dict], glossary: list[str] | None = None,
                  batch_size: int = 100, progress=None) -> tuple[dict[int, str], Usage]:
        """逐批校对字幕文本，只改错字/同音字，返回 {行号: 新文本}。"""
        usage = Usage()
        fixed: dict[int, str] = {}
        terms = "、".join([str(g) for g in (glossary or []) if str(g).strip()][:60])
        total = len(lines)
        for start in range(0, total, batch_size):
            batch = lines[start:start + batch_size]
            payload = [{"i": item["i"], "t": item["text"]} for item in batch]
            prompt = (
                (f"术语表（出现近音写法必须改成这些）：{terms}\n" if terms else "")
                + "逐行校对下面的直播转写，只修正同音字/错别字/明显的误识别：\n"
                + json.dumps(payload, ensure_ascii=False)
                + "\n\n规则：\n"
                  "1. 只改错字，不改意思、不删减、不合并、不拆分，行数必须一一对应。\n"
                  "2. 不要加标点以外的内容，不要加解释，不要改人名以外的专有名词。\n"
                  "3. 每一行都要输出（没改动的原样返回），否则视为漏校对。\n"
                  '4. 输出 JSON：{"lines":[{"i":5,"text":"这一行的最终文本"}]}'
            )
            raw = self._chat([{"role": "system", "content":
                               "你是中文直播字幕校对，只修正错别字，输出 JSON。"},
                              {"role": "user", "content": prompt}], usage)
            data = _parse_json(raw)
            for item in data.get("lines") or []:
                try:
                    idx = int(item.get("i"))
                except (TypeError, ValueError):
                    continue
                text = str(item.get("text") or "").strip()
                if text:
                    fixed[idx] = text
            if progress:
                progress(f"校对 {min(start + batch_size, total)}/{total} 行")
        return fixed, usage

    # ---------- 选片 ----------
    def select(self, segments: list[dict], duration: float, chunk_minutes: int = 10,
               min_score: float = 6.0, progress=None,
               profile: dict | None = None) -> tuple[list[dict], Usage]:
        if not segments:
            raise LLMError("没有转写内容，无法语义选片")
        usage = Usage()
        chunk = max(120, int(chunk_minutes) * 60)
        blocks = []
        for b in range(max(1, int(duration // chunk) + 1)):
            s0, s1 = b * chunk, min(duration, (b + 1) * chunk)
            part = [s for s in segments if s["end"] > s0 and s["start"] < s1]
            if part:
                blocks.append((s0, s1, part))

        def work(block) -> list[dict]:
            s0, s1, part = block
            lines = "\n".join(f"[{_fmt(s['start'])}] {s['text']}" for s in part[:400])
            prompt = USER_TMPL.format(start_ts=_fmt(s0), end_ts=_fmt(s1),
                                      start_s=int(s0), end_s=int(s1), lines=lines,
                                      types="、".join((profile or {}).get("types", {}).keys())
                                      or "整活、对线、事故、吐槽、连麦、唱歌、游戏")
            messages = [{"role": "system", "content": system_prompt(profile)},
                        {"role": "user", "content": prompt}]
            try:
                text = self._chat(messages, usage)
                clips = _parse_json(text).get("clips") or []
            except (LLMError, json.JSONDecodeError):
                # 解析失败多半是输出被截断或格式跑偏，纠正一次
                messages.append({"role": "user", "content": "你上次的输出不是合法 JSON。请只返回 JSON，不要任何多余文字，字段和数量都按之前的格式。"})
                text = self._chat(messages, usage)
                clips = _parse_json(text).get("clips") or []
            out = []
            for c in clips:
                try:
                    st, en = float(c["start"]), float(c["end"])
                    sc = float(c.get("score") or 0)
                except (KeyError, TypeError, ValueError):
                    continue
                st, en = max(s0, min(st, s1)), max(s0, min(en, s1))
                if en - st < 4:
                    continue
                if sc < min_score:
                    continue
                out.append({"start": round(st, 1), "end": round(en, 1), "score": sc,
                            "hook_score": float(c.get("hook_score") or sc),
                            "hook_type": str(c.get("hook_type") or "")[:12],
                            "quote": str(c.get("quote") or "")[:80],
                            "title": str(c.get("title") or "")[:40],
                            "reason": str(c.get("reason") or "")[:120]})
            return out

        results: list[dict] = []
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {pool.submit(work, b): b for b in blocks}
            done = 0
            for fut in as_completed(futures):
                done += 1
                if progress:
                    progress(f"语义选片 {done}/{len(blocks)} 块…")
                try:
                    results.extend(fut.result())
                except Exception as exc:  # noqa: BLE001
                    usage.errors.append(str(exc)[:200])

        results.sort(key=lambda c: (c["start"], -c["score"]))
        merged: list[dict] = []
        for c in results:
            if merged and c["start"] < merged[-1]["end"] - 2:
                if c["score"] > merged[-1]["score"]:
                    merged[-1] = c
                continue
            merged.append(c)
        for i, c in enumerate(merged, 1):
            c["id"] = i
        return merged, usage

    # ---------- 短片段的上下文修正 ----------
    def refine_short(self, clips: list[dict], segments: list[dict],
                     min_seconds: float = 30.0, max_seconds: float = 120.0,
                     window: float = 60.0, progress=None) -> None:
        """短于 min_seconds 的候选，看前后 window 秒，必要时延长以免切断剧情。"""
        short = [c for c in clips if (c.get("end", 0) - c.get("start", 0)) < min_seconds]
        if not short or not segments:
            return
        usage = Usage()
        for i, c in enumerate(short, 1):
            lo, hi = max(0.0, c["start"] - window), c["end"] + window
            part = [s for s in segments if s["end"] > lo and s["start"] < hi]
            if not part:
                continue
            lines = "\n".join(f"[{_fmt(s['start'])}] {s['text']}" for s in part[:120])
            text = " ".join(s["text"] for s in segments
                            if s["end"] > c["start"] and s["start"] < c["end"])[:400]
            prompt = REFINE_TMPL.format(start=_fmt(c["start"]), end=_fmt(c["end"]),
                                        dur=c["end"] - c["start"], text=text, lines=lines)
            try:
                raw = self._chat([{"role": "system", "content": REFINE_SYSTEM},
                                  {"role": "user", "content": prompt}], usage)
                data = _parse_json(raw)
                st = float(data.get("start", c["start"]))
                en = float(data.get("end", c["end"]))
            except Exception:  # noqa: BLE001
                continue
            st, en = max(lo, min(st, hi)), max(lo, min(en, hi))
            if en - st > (c["end"] - c["start"]) + 2 and en - st <= max_seconds:
                c["orig_start"], c["orig_end"] = c["start"], c["end"]
                c["start"], c["end"] = round(st, 1), round(en, 1)
                c["duration"] = round(en - st, 1)
                c["extended"] = True
                note = str(data.get("reason") or "")[:60]
                if note:
                    c["reason"] = f"{c.get('reason', '')}（已延长：{note}）".strip()
            if progress:
                progress(f"补齐短片 {i}/{len(short)}")


REFINE_SYSTEM = (
    "你是切片编导。用户切出来的片段可能太短，把完整的一段话或一个笑点切断了。"
    "给你候选片段的起止时间、以及前后各一分钟的台词，判断这段是否本身完整："
    "如果已经能独立看懂就原样返回；如果前后有必要的铺垫或收尾，"
    "把起止时间延长到把它包住（总长不超过 120 秒）；不要硬凑无关内容。只输出 JSON。"
)

REFINE_TMPL = """候选片段：{start} - {end}（共 {dur:.0f} 秒）
台词：{text}

前后一分钟的上下文（带时间码）：
{lines}

输出：{{"start":123.4,"end":180.0,"changed":true,"reason":"一句话说明"}}"""

TITLE_SYSTEM = (
    "你是 B 站直播切片编辑，负责给切片起标题。"
    "要求：口语化、有钩子、不超过 20 个汉字；不用书名号；不堆砌感叹号；不写“直播切片”这种废话。"
    "只输出 JSON。"
)

TITLE_PROMPT = """片段台词：
{text}

候选金句：{quote}

候选理由：{reason}

优先直接把「候选金句」拿来当标题（可以删语气词、补一个括号语境），
只有在金句不成立时才自己概括。输出：{{"title":"..."}}"""