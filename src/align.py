# -*- coding: utf-8 -*-
"""
align.py — 时间戳对齐
====================
把各种形态的发稿时间统一解析为带时区的 datetime，并输出：
  - iso_local：带时区（缺省按北京时间 +08:00）的 ISO 字符串
  - iso_utc  ：UTC ISO 字符串（用于跨源严格排序）
  - sort_key ：单调递增的浮点（UTC epoch 秒），供时间轴排序

支持形态：
  - ISO 8601：2026-11-11T14:30:00+08:00 / 2026-11-11 14:30:00
  - Unix 时间戳：1731306600 或 "1731306600"
  - 中文：2026年11月11日 14:30 / 2026年11月11日 / 2026/11/11 14:30
  - 相对：刚刚 / 3分钟前 / 2小时前 / 5天前 / 昨天14:30 / 前天09:00 / 今天10:00
  - 行尾时区名：2026-11-13 15:53 EST / 15:53 美东时间 / 2026-11-13 15:53 PT

无论输入带何种时区，iso_local 一律换算为北京时间（UTC+8）；原始时区的时间另存 iso_src 供溯源。
全部为纯函数，不调用模型。
"""

import re
from datetime import datetime, timezone, timedelta

from schema import DEFAULT_TZ, now_iso

_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# ============================ 参数配置区 ============================
# 对外输出时区：所有 iso_local 一律换算到该时区（北京时间 UTC+8）。
OUTPUT_TZ = DEFAULT_TZ

# 时区缩写 → 固定 UTC 偏移（小时）。已显式区分夏令时的缩写直接查表。
_TZ_FIXED = {
    "UTC": 0, "GMT": 0, "UT": 0,
    "EST": -5, "EDT": -4,
    "CST": -6, "CDT": -5,      # 注：CST 亦指中国标准时间(+8)，中文来源请用「北京时间」或 +08:00
    "MST": -7, "MDT": -6,
    "PST": -8, "PDT": -7,
    "BST": 1, "CET": 1, "CEST": 2, "EET": 2, "EEST": 3,
    "SGT": 8, "HKT": 8,
    "JST": 9, "KST": 9,
    "AEST": 10, "AEDT": 11, "NZST": 12, "NZDT": 13,
}

# 未区分夏令时的别名 → 该地区标准时偏移（小时）。命中后按美国夏令时规则判断是否 +1。
_TZ_DST_BASE = {"ET": -5, "CT": -6, "MT": -7, "PT": -8}

# 中文时区名 → 英文缩写
_TZ_CN_ALIAS = {
    "北京时间": "SGT", "中国标准时间": "SGT",
    "美东时间": "ET", "美国东部时间": "ET", "东部时间": "ET",
    "美西时间": "PT", "美国西部时间": "PT", "太平洋时间": "PT",
    "美中时间": "CT", "美国中部时间": "CT", "中部时间": "CT",
    "格林尼治时间": "GMT", "格林威治时间": "GMT", "世界时": "UTC",
}

# 行尾时区名（英文缩写或中文时区名）。中文部分的候选由 _TZ_CN_ALIAS 自动派生，
# 保证「能识别」与「能换算」始终是同一份清单，不会出现匹配到却不认识的漏网情况。
_TZ_TAIL_RE = re.compile(
    r"[ \t]*([A-Za-z]{2,5}|"
    + "|".join(sorted(_TZ_CN_ALIAS, key=len, reverse=True))
    + r")[ \t]*$"
)
# ==================================================================


def _cn_to_int(s):
    """把中文数字（十/二十三等）转 int，失败返回 None。"""
    if s is None:
        return None
    s = s.strip()
    if s.isdigit():
        return int(s)
    if s in _CN_NUM:
        return _CN_NUM[s]
    # 处理 十一~十九、二十~九十九
    m = re.match(r"^([二三四五六七八九])?十([一二三四五六七八九])?$", s)
    if m:
        tens = _CN_NUM.get(m.group(1), 1)
        ones = _CN_NUM.get(m.group(2), 0)
        return tens * 10 + ones
    try:
        return int(s)
    except ValueError:
        return None


def _nth_weekday(year, month, weekday, n):
    """当月第 n 个 weekday（weekday：周一=0）。"""
    first = datetime(year, month, 1)
    shift = (weekday - first.weekday()) % 7
    return first + timedelta(days=shift + 7 * (n - 1))


def _in_us_dst(naive):
    """朴素时间是否落在美国夏令时区间（3月第二个周日 02:00 — 11月第一个周日 02:00）。"""
    try:
        start = _nth_weekday(naive.year, 3, 6, 2).replace(hour=2)
        end = _nth_weekday(naive.year, 11, 6, 1).replace(hour=2)
    except ValueError:
        return False
    return start <= naive < end


def _alias_offset(alias, text):
    """时区别名 → UTC 偏移小时数；无法识别返回 None。"""
    up = alias.upper()
    if up in _TZ_FIXED:
        return _TZ_FIXED[up]
    base = _TZ_DST_BASE.get(up)
    if base is None:
        return None
    m = re.search(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?[ T]*(\d{1,2})?", text)
    if m:
        try:
            naive = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                             int(m.group(4) or 0))
            return base + (1 if _in_us_dst(naive) else 0)
        except ValueError:
            pass
    return base


def _parse_naive_simple(s):
    """解析不带时区的日期时间（仅供时区别名分支使用）。"""
    t = s.replace("/", "-").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日[ \t]*(\d{1,2})?:?(\d{1,2})?", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                            int(m.group(4) or 0), int(m.group(5) or 0))
        except ValueError:
            pass
    return None


def _apply_tz_alias(s):
    """把行尾时区名折算成带偏移的 datetime，供统一换算为北京时间。

    '2026-11-13 15:53 EST' / '2026年11月13日 15:53 美东时间' → datetime(-05:00)
    无可识别的时区名或主体无法解析时返回 None（交回原有解析链路，行为不变）。
    """
    m = _TZ_TAIL_RE.search(s)
    if not m:
        return None
    alias = _TZ_CN_ALIAS.get(m.group(1), m.group(1))
    rest = s[:m.start()].strip()
    if not rest:
        return None
    offset = _alias_offset(alias, rest)
    if offset is None:
        return None
    naive = _parse_naive_simple(rest)
    if naive is None:
        return None
    return naive.replace(tzinfo=timezone(timedelta(hours=offset)))


def parse_timestamp(raw, ref=None):
    """解析单条时间字符串。

    raw : 原始时间文本（可能来自文章 published_at 字段）
    ref : 参考“现在”（datetime, 带时区），默认当前北京时间
    返回: {"raw","iso_local","iso_utc","sort_key","ok"}；解析失败 ok=False。
    """
    result = {"raw": raw, "iso_local": None, "iso_utc": None, "sort_key": None, "ok": False}
    if raw is None:
        return result
    s = str(raw).strip()
    if not s:
        return result
    if ref is None:
        ref = datetime.now(DEFAULT_TZ)

    dt = None

    # 1) Unix 时间戳
    if re.fullmatch(r"\d{9,13}", s):
        ts = int(s)
        if len(s) >= 13:  # 毫秒
            ts = ts / 1000.0
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        return _pack(dt)

    # 2) 相对时间
    rel = _parse_relative(s, ref)
    if rel is not None:
        return _pack(rel)

    # 2.5) 行尾带时区名（EST / 美东时间 / PT …）→ 按别名折算为带偏移时间
    dt_alias = _apply_tz_alias(s)
    if dt_alias is not None:
        return _pack(dt_alias)

    # 3) ISO 8601（含空格分隔）
    iso_candidate = s.replace("Z", "+00:00").replace("/", "-")
    # 尝试常见 ISO
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M",
                "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            dt = datetime.strptime(iso_candidate if "T" not in fmt else s.replace(" ", "T"), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=DEFAULT_TZ)
            return _pack(dt)
        except ValueError:
            continue

    # 4) 中文：2026年11月11日 14:30
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日[ \t]*(\d{1,2})?:?(\d{1,2})?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 0
        mm = int(m.group(5)) if m.group(5) else 0
        try:
            dt = datetime(y, mo, d, hh, mm, tzinfo=DEFAULT_TZ)
            return _pack(dt)
        except ValueError:
            pass

    # 5) 中文无年份：11月11日 14:30
    m = re.search(r"(\d{1,2})月(\d{1,2})日[ \t]*(\d{1,2})?:?(\d{1,2})?", s)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        hh = int(m.group(3)) if m.group(3) else 0
        mm = int(m.group(4)) if m.group(4) else 0
        try:
            dt = datetime(ref.year, mo, d, hh, mm, tzinfo=DEFAULT_TZ)
            return _pack(dt)
        except ValueError:
            pass

    # 6) 兜底：Python 3.11+ fromisoformat 可解析带小数秒的 ISO 8601（如 2026-11-11T15:18:00.123456+08:00）
    #    仅在前述格式全部失败时尝试，不改变既有已成功解析的结果。
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=DEFAULT_TZ)
        return _pack(dt)
    except ValueError:
        pass

    return result


def _parse_relative(s, ref):
    if s in ("刚刚", "刚才", "现在"):
        return ref
    m = re.match(r"^(\d+)\s*分钟前$", s)
    if m:
        return ref - timedelta(minutes=int(m.group(1)))
    m = re.match(r"^(\d+)\s*小时前$", s)
    if m:
        return ref - timedelta(hours=int(m.group(1)))
    m = re.match(r"^(\d+)\s*天前$", s)
    if m:
        return ref - timedelta(days=int(m.group(1)))
    if s.startswith("昨天"):
        base = (ref - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        hh, mm = _extract_hm(s)
        return base.replace(hour=hh, minute=mm)
    if s.startswith("前天"):
        base = (ref - timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        hh, mm = _extract_hm(s)
        return base.replace(hour=hh, minute=mm)
    if s.startswith("今天"):
        base = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        hh, mm = _extract_hm(s)
        return base.replace(hour=hh, minute=mm)
    return None


def _extract_hm(s):
    m = re.search(r"(\d{1,2})[:：](\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d{1,2})点(\d{1,2})?", s)
    if m:
        return int(m.group(1)), int(m.group(2) or 0)
    return 0, 0


def _pack(dt):
    """把 datetime 封装成返回结构：iso_local 一律换算到 OUTPUT_TZ（北京时间）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=DEFAULT_TZ)
    local = dt.astimezone(OUTPUT_TZ)
    utc = dt.astimezone(timezone.utc)
    return {
        "raw": None,  # 调用方回填
        "iso_local": local.isoformat(),
        "iso_src": dt.isoformat(),  # 原始时区时间，仅供溯源
        "iso_utc": utc.isoformat(),
        "sort_key": utc.timestamp(),
        "ok": True,
    }


def align_articles(articles, ref=None):
    """就地给 article 列表补充 parsed_time 字段；解析失败标记 ok=False。"""
    if ref is None:
        ref = datetime.now(DEFAULT_TZ)
    for a in articles:
        raw = a.get("published_at") or a.get("time") or a.get("date")
        p = parse_timestamp(raw, ref)
        p["raw"] = raw
        a["parsed_time"] = p
    return articles


if __name__ == "__main__":
    samples = ["2026-11-11T14:30:00+08:00", "2026年11月11日 14:30", "3小时前",
               "昨天 09:15", "1731306600", "今天 8点", "2026/11/11 14:30"]
    for s in samples:
        print(s, "->", parse_timestamp(s))
