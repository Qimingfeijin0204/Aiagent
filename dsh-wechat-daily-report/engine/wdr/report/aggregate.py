"""规则化汇总：把群消息整理成可读的中文日报上下文.

本模块不调用任何模型或网络，纯规则实现，产出 ``RenderContext``：

1. 为每个群统计消息数、参与人数、Top 发送者、时间范围、类型分布、链接列表；
2. 生成中文 ``digest``：先按类型归并要点（文本 / 链接 / 文件 / 媒体），
   再用 n-gram 词频提取高频关键词，最后给出「共 N 条消息 / M 人参与 / 活跃时段」概览；
3. 空群或无消息时给出「本时段无消息」，统计字段全部为 0，保证渲染不炸。

该模块被 ``wdr.report.md`` / ``wdr.report.docx_render`` 共用：
``PROBLEM_RE``、``PLAN_RE`` 用于 docx 标题填充时筛选风险消息与计划消息。
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any, Iterable

from wdr.models import MESSAGE_TYPES, GroupBlock, GroupInfo, Message, RenderContext

#: 风险 / 问题类消息识别规则（docx「问题 / 风险」标题填充、摘要统计共用）。
PROBLEM_RE = re.compile(r"问题|风险|阻塞|bug|报错", re.IGNORECASE)

#: 计划 / 待办类消息识别规则（docx「明日计划 / 待办」标题填充共用）。
PLAN_RE = re.compile(r"明天|明日|计划|待办|下一步")

#: 从文本 / extra 中提取链接。
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'）)】\]，。；、]+", re.IGNORECASE)

#: 摘要中各类要点最多保留的条数。
TEXT_POINTS_MAX = 3
LINKS_MAX = 3
FILES_MAX = 2
_KEYWORDS_MAX = 6
_PREVIEW_CHARS = 36

#: 简单停用词表（避免关键词全是「我们 / 今天 / 可以」这类虚词）。
_STOPWORDS = {
    "我们", "你们", "他们", "她们", "它们", "大家", "自己", "咱们", "各位",
    "这个", "那个", "这些", "那些", "这边", "那边", "这里", "那里", "哪个",
    "今天", "明天", "昨天", "现在", "刚才", "之后", "之前", "然后", "而且",
    "但是", "不过", "因为", "所以", "如果", "就是", "还是", "不是", "没有",
    "可以", "需要", "已经", "一下", "一些", "一个", "一种", "这样", "那样",
    "什么", "怎么", "为什么", "东西", "时候", "目前", "应该", "可能", "以及",
    "还有", "并且", "或者", "关于", "由于", "对于", "通过", "的话", "了吧",
    "好的", "收到", "谢谢", "感谢", "麻烦", "辛苦", "请问", "进行", "完成",
    "感觉", "觉得", "知道", "看看", "嗯嗯", "哈哈", "图片", "文件", "消息",
}

#: 含这些字的 n-gram 一律丢弃（虚词粘连产生的碎片）。
_FUNCTION_CHARS = set(
    "的了着过吗呢吧啊呀哦嗯是在有和就都也还又很太把被让给对向从到与及或等"
    "这那哪每个些么我你他她它们咱们您请"
)

#: 英文停用词（关键词提取时忽略）。
_EN_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "you", "are", "was", "were",
    "have", "has", "had", "not", "but", "from", "they", "will", "can", "our",
    "your", "his", "her", "its", "all", "any", "out", "get", "got", "use",
    "ok", "okay", "http", "https", "www", "com", "cn",
}


# ---------------------------------------------------------------------------
# 关键词词表（不依赖 jieba）
# ---------------------------------------------------------------------------
#: 常见业务词表（2-4 字）：
#: * 用于「最长匹配切分」，保证中文按词切开、不在词内跨词滑窗；
#: * 同时也是白名单——出现 1 次也可入选关键词。
_COMMON_WORDS = frozenset(
    {
        # 研发 / 产品 / 协作
        "需求", "评审", "需求评审", "评审会", "评审纪要", "纪要", "会议纪要",
        "站会", "晨会", "例会", "同步会", "进度", "进展", "排期", "里程碑",
        "文档", "需求文档", "接口文档", "技术方案", "方案", "原型", "交互", "视觉",
        "弹窗", "埋点", "复盘", "复盘会", "总结", "计划", "待办", "上线", "上线单",
        "发布", "部署", "灰度", "回滚", "验收", "联调", "接口", "服务端", "客户端",
        "前端", "后端", "登录", "登录页", "注册", "测试", "测试环境", "生产环境",
        "回归", "用例", "缺陷", "修复", "优化", "性能", "稳定性", "体验", "用户",
        "转化", "转化率", "拉新", "留存", "活跃", "数据", "指标", "报表", "看板",
        "活动", "海报", "设计", "设计稿", "文案", "颜色", "主色", "版本", "功能",
        "页面", "流程", "风险", "问题", "开发", "产品", "运营", "销售", "客户",
        "项目", "任务", "目标", "商机", "合同", "预算", "成本", "收入", "增长",
        "曝光", "点击", "社群", "推文", "内容", "渠道", "投放", "素材", "小程序",
        "公众号", "视频号", "私域", "线上", "线下", "数据库", "结构", "解析",
        "微信", "监控", "告警", "日志", "回滚", "代码", "分支", "合并", "需求方",
        "业务方", "负责人", "参会人", "超时", "重试", "记录", "通过率", "完成率",
        "质量", "效率", "自动化", "脚本", "工具", "平台", "系统", "模块", "组件",
        "配置", "环境", "审核", "提审", "兼容", "内存", "磁盘", "网络", "安全",
        "权限", "复现", "定位", "排障", "复购", "客单价", "毛利率", "净收入",
        "招募", "报名", "转化漏斗", "安卓", "苹果",
    }
)

#: 填充词：参与最长匹配切分（吃掉虚词，避免跨词拼接），但不会成为关键词。
_FILLER_WORDS = frozenset(
    {
        # 时间
        "明天", "今天", "昨天", "后天", "上午", "下午", "晚上", "本周", "下周", "上周",
        # 泛动词 / 口语
        "同步", "确认", "反馈", "沟通", "对齐", "推进", "更新", "改成", "换成", "改为",
        "新增", "删除", "调整", "发现", "处理", "开始", "结束", "继续", "跟进", "完成",
        "进行", "放在", "已出", "晚点", "补上", "好了", "整理", "发到", "发一下", "看下",
        "感觉", "觉得", "知道", "看看", "麻烦", "辛苦", "谢谢", "感谢", "收到", "好的",
        "可以", "需要", "应该", "可能", "已经", "没有", "不是", "还是", "就是", "但是",
        "因为", "所以", "如果", "然后", "而且", "不过", "以及", "还有", "并且", "或者",
        "关于", "由于", "对于", "通过", "什么", "怎么", "为什么", "东西", "时候", "大家",
        "我们", "你们", "他们", "她们", "自己", "这个", "那个", "这些", "那些", "一个",
        "一些", "一种", "这样", "那样", "一下", "这边", "那边", "请问", "嗯嗯", "哈哈",
    }
) | frozenset(_STOPWORDS)

#: 切分词典 = 常见词 + 填充词（按最长匹配吃掉填充词，避免「步一下进」这类碎片）。
_SEGMENT_WORDS = _COMMON_WORDS | _FILLER_WORDS

#: 英文常见词（出现 1 次也可入选）。
_EN_COMMON_WORDS = frozenset(
    {"bug", "api", "ui", "ux", "qa", "app", "mvp", "okr", "kpi", "ppt", "sql",
     "crm", "saas", "ios", "android", "pc", "h5", "sdk", "url", "ai", "id"}
)

#: 最长匹配的最大词长（候选关键词限制在 2-4 字）。
_MAX_WORD_LEN = 4

_CJK_ONLY_RE = re.compile(r"[\u4e00-\u9fa5]+")
_SEGMENT_TOKEN_RE = re.compile(r"[\u4e00-\u9fa5]+|[A-Za-z][A-Za-z0-9_+#.-]*")
_SEGMENT_SPLIT_RE = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9_+#.%-]+")


# ---------------------------------------------------------------------------
# 时间工具
# ---------------------------------------------------------------------------
def parse_timestamp(value: str) -> datetime | None:
    """尽量解析 ISO 8601 / 常见本地时间字符串；失败返回 ``None``。"""
    text = str(value or "").strip()
    if not text:
        return None
    probe = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(probe)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def format_hm(value: str) -> str:
    """取时间字符串的 ``HH:MM``；取不到时返回空串。"""
    dt = parse_timestamp(value)
    if dt is not None:
        return dt.strftime("%H:%M")
    matched = re.search(r"(\d{1,2}:\d{2})", str(value or ""))
    return matched.group(1) if matched else ""


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _preview(text: str, limit: int = _PREVIEW_CHARS) -> str:
    """压缩空白并截断到 ``limit`` 字，超出部分用省略号。"""
    merged = " ".join(str(text or "").split())
    if len(merged) <= limit:
        return merged
    return merged[: max(1, limit - 1)].rstrip() + "…"


def _urls_from(message: Message) -> list[str]:
    """从一条消息的 extra / 文本里收集链接。"""
    urls: list[str] = []
    extra = message.extra or {}
    for key in ("url", "link", "href", "source_url"):
        value = extra.get(key)
        if isinstance(value, str):
            urls.extend(URL_RE.findall(value))
    urls.extend(URL_RE.findall(message.text or ""))
    return urls


def _dedupe(items: Iterable[str]) -> list[str]:
    """按原顺序去重。"""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def _file_label(message: Message) -> str:
    """文件类消息的展示名（优先取 extra 中的文件名）。"""
    extra = message.extra or {}
    for key in ("filename", "file_name", "name", "title"):
        value = extra.get(key)
        if value:
            return _preview(str(value))
    return _preview(message.text) or "[文件]"


def _message_label(message: Message) -> str:
    """非文本消息的类型占位标签。"""
    labels = {
        "image": "图片",
        "voice": "语音",
        "video": "视频",
        "file": "文件",
        "link": "链接",
        "quote": "引用",
        "redpacket": "红包/转账",
        "system": "系统消息",
        "other": "消息",
    }
    return labels.get(message.type, "消息")


def format_message_line(message: Message, *, include_group: bool = False) -> str:
    """把单条消息格式化为「时间 发送者：文本」的可读行。"""
    sender = (message.sender or "").strip() or "（未知发送者）"
    body = _preview(message.text)
    if not body:
        body = f"[{_message_label(message)}]"
        if message.type == "file":
            file_label = _file_label(message)
            if file_label and file_label != "[文件]":
                body += f" {file_label}"
    elif message.type == "link":
        urls = _urls_from(message)
        if urls and urls[0] not in (message.text or ""):
            body = f"{body}（{urls[0]}）"
    parts: list[str] = []
    if include_group:
        group = (message.group or "").strip() or "（未命名群）"
        parts.append(group)
    hm = format_hm(message.timestamp)
    if hm:
        parts.append(hm)
    parts.append(f"{sender}：{body}")
    return " ".join(parts) if not include_group else " · ".join([parts[0], " ".join(parts[1:])])


def _sort_messages(messages: list[Message]) -> list[Message]:
    """按时间升序稳定排序；无法解析的时间排在最后，保持原始顺序。"""
    def sort_key(item: tuple[int, Message]) -> tuple[bool, float, int]:
        index, message = item
        dt = parse_timestamp(message.timestamp)
        return (dt is None, dt.timestamp() if dt else float("inf"), index)

    return [message for _, message in sorted(enumerate(messages), key=sort_key)]


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------
def build_group_stats(messages: list[Message]) -> dict[str, Any]:
    """计算一个群的消息统计（空列表时返回全 0 结构）。"""
    messages = list(messages)
    empty_time = {"start": "", "end": "", "text": ""}
    if not messages:
        return {
            "count": 0,
            "senders": 0,
            "top_senders": [],
            "time_range": empty_time,
            "types": {message_type: 0 for message_type in MESSAGE_TYPES},
            "links": [],
            "problem_count": 0,
            "plan_count": 0,
        }

    sender_counter = Counter((message.sender or "").strip() or "（未知发送者）" for message in messages)
    top_senders = [name for name, _ in sender_counter.most_common(3)]

    type_counter = Counter((message.type or "other") for message in messages)
    types: dict[str, int] = {message_type: type_counter.get(message_type, 0) for message_type in MESSAGE_TYPES}
    for message_type, count in type_counter.items():
        if message_type not in types:
            types[message_type] = count

    links = _dedupe(url for message in messages for url in _urls_from(message))

    first = messages[0]
    last = messages[-1]
    start_hm = format_hm(first.timestamp)
    end_hm = format_hm(last.timestamp)
    if start_hm and end_hm:
        range_text = start_hm if start_hm == end_hm else f"{start_hm} - {end_hm}"
    else:
        range_text = ""

    return {
        "count": len(messages),
        "senders": len(sender_counter),
        "top_senders": top_senders,
        "time_range": {"start": first.timestamp, "end": last.timestamp, "text": range_text},
        "types": types,
        "links": links,
        "problem_count": sum(1 for message in messages if PROBLEM_RE.search(message.text or "")),
        "plan_count": sum(1 for message in messages if PLAN_RE.search(message.text or "")),
    }


# ---------------------------------------------------------------------------
# 关键词 / digest
# ---------------------------------------------------------------------------
def _split_segments(text: str) -> list[str]:
    """按标点/空白把文本切成互不跨越的段落，再拆出纯中文段与英文 token。"""
    segments: list[str] = []
    for chunk in _SEGMENT_SPLIT_RE.split(text or ""):
        if not chunk:
            continue
        segments.extend(_SEGMENT_TOKEN_RE.findall(chunk))
    return segments


def _tokenize_cjk(segment: str) -> tuple[list[str], list[str]]:
    """用常见词表对中文段做最长匹配切分。

    返回 ``(命中词元列表, 未被词表覆盖的连续片段列表)``；只有后者才允许做 n-gram，
    因此不会在「复盘会 / 改成 / 线上」这类已知词内部产生「盘会改」式的跨词碎片。
    """
    tokens: list[str] = []
    leftovers: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(segment)
    while index < length:
        matched = ""
        for size in range(min(_MAX_WORD_LEN, length - index), 1, -1):
            candidate = segment[index:index + size]
            if candidate in _SEGMENT_WORDS:
                matched = candidate
                break
        if matched:
            if buffer:
                leftovers.append("".join(buffer))
                buffer = []
            tokens.append(matched)
            index += len(matched)
        else:
            buffer.append(segment[index])
            index += 1
    if buffer:
        leftovers.append("".join(buffer))
    return tokens, leftovers


def _add_ngram_candidates(counter: Counter[str], run: str) -> None:
    """对未被词表覆盖的片段做 2-4 字滑窗（片段已被标点/词元边界限定）。"""
    run_length = len(run)
    for size in (2, 3, 4):
        if size > run_length:
            continue
        for start in range(0, run_length - size + 1):
            gram = run[start:start + size]
            if gram in _STOPWORDS or gram in _FILLER_WORDS:
                continue
            if any(char in _FUNCTION_CHARS for char in gram):
                continue
            counter[gram] += 1


def extract_keywords(messages: Iterable[Message], limit: int = _KEYWORDS_MAX) -> list[str]:
    """提取 2-4 字中文关键词 / 英文词（词表最长匹配 + 受限 n-gram，无需 jieba）。

    规则（按 Lead 反馈收紧）：

    1. 先按标点/空白切段，再用常见词表做最长匹配；只有词表未覆盖的片段才做
       2-4 字滑窗，避免「步一下进 / 盘会改成 / 求评审纪」这类跨词碎片；
    2. 候选必须是 2-4 字；
    3. 过滤停用词、填充词、含虚词（的/了/是/在…）的候选；
    4. 中文候选至少出现 2 次，或命中常见词表（英文同理）；
    5. 去掉被更长关键词完全包含的短词（更长词需够分量，避免低频长词挤掉高频短词）。
    """
    counter: Counter[str] = Counter()
    for message in messages:
        # 先剔除 URL，避免把 https/example/com 之类片段当关键词
        text = URL_RE.sub(" ", message.text or "")
        if not text:
            continue
        for segment in _split_segments(text):
            if _CJK_ONLY_RE.fullmatch(segment):
                tokens, leftovers = _tokenize_cjk(segment)
                for token in tokens:
                    if len(token) < 2 or token in _STOPWORDS or token in _FILLER_WORDS:
                        continue
                    if any(char in _FUNCTION_CHARS for char in token):
                        continue
                    counter[token] += 1
                for leftover in leftovers:
                    _add_ngram_candidates(counter, leftover)
            else:
                word = segment.lower()
                if len(word) >= 2 and word not in _EN_STOPWORDS:
                    counter[word] += 1

    scored: list[tuple[float, int, int, str]] = []
    for gram, count in counter.items():
        if not 2 <= len(gram) <= 4:
            continue
        if gram.isascii():
            if gram in _EN_STOPWORDS or not re.search(r"[A-Za-z]", gram):
                continue
            if count < 2 and gram not in _EN_COMMON_WORDS:
                continue
            scored.append((count * (len(gram) + 0.5), count, len(gram), gram))
            continue
        if gram in _STOPWORDS or gram in _FILLER_WORDS:
            continue
        if any(char in _FUNCTION_CHARS for char in gram):
            continue
        is_common = gram in _COMMON_WORDS
        if count < 2 and not is_common:
            continue
        score = count * (len(gram) + 0.5) * (1.35 if is_common else 1.0)
        scored.append((score, count, len(gram), gram))

    # 去掉被更长候选完全包含的短词（低频且只出现 1 次的更长词不足以挤掉高频短词）
    kept: list[tuple[float, int, int, str]] = []
    for item in scored:
        _score, count, length, gram = item
        dominated = any(
            other_length > length
            and gram in other
            and (other_count >= count or other_count >= 2)
            for _other_score, other_count, other_length, other in scored
        )
        if not dominated:
            kept.append(item)

    kept.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    selected = [item[3] for item in kept[:limit]]
    # 展示顺序：高频优先，其次词更长
    selected.sort(key=lambda gram: (counter.get(gram, 0), len(gram)), reverse=True)
    return selected


def _text_points(messages: list[Message]) -> list[str]:
    """文本类要点：发送者 + 截断后的原文，最多 ``TEXT_POINTS_MAX`` 条。"""
    points: list[str] = []
    seen: set[str] = set()
    for message in messages:
        if message.type not in ("text", "quote"):
            continue
        text = (message.text or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        sender = (message.sender or "").strip() or "某人"
        preview = _preview(text).rstrip("。；;！？!?，,")
        points.append(f"{sender}：{preview}")
        if len(points) >= TEXT_POINTS_MAX:
            break
    return points


def _link_points(messages: list[Message]) -> list[str]:
    """链接要点：链接类消息标题 + 正文中的 URL，去重后最多 ``LINKS_MAX`` 条。"""
    points: list[str] = []
    for message in messages:
        urls = _urls_from(message)
        if urls:
            points.extend(urls)
        elif message.type == "link" and (message.text or "").strip():
            points.append(_preview(message.text))
    return _dedupe(points)[:LINKS_MAX]


def _file_points(messages: list[Message]) -> list[str]:
    """文件类要点，最多 ``FILES_MAX`` 条。"""
    return _dedupe(_file_label(message) for message in messages if message.type == "file")[:FILES_MAX]


def _media_line(messages: list[Message]) -> str:
    """图片 / 语音 / 视频的数量概览；没有媒体时返回空串。"""
    counter = Counter(message.type for message in messages)
    parts: list[str] = []
    if counter.get("image"):
        parts.append(f"图片 {counter['image']} 张")
    if counter.get("voice"):
        parts.append(f"语音 {counter['voice']} 条")
    if counter.get("video"):
        parts.append(f"视频 {counter['video']} 条")
    return "、".join(parts)


def _summary_line(stats: dict[str, Any]) -> str:
    """digest 首行：共 N 条消息 / M 人参与 / 活跃时段。"""
    line = f"共 {stats.get('count', 0)} 条消息 / {stats.get('senders', 0)} 人参与"
    time_text = (stats.get("time_range") or {}).get("text") or ""
    if time_text:
        line += f" / 活跃时段 {time_text}"
    return line


def build_digest(messages: list[Message], stats: dict[str, Any] | None = None) -> str:
    """生成中文摘要：类型归并要点 + 高频关键词 + 总量概览。"""
    messages = list(messages)
    stats = stats if stats is not None else build_group_stats(messages)
    if not messages:
        return "本时段无消息"

    lines: list[str] = [_summary_line(stats)]
    text_points = _text_points(messages)
    if text_points:
        lines.append("- 文本要点：" + "；".join(text_points))
    link_points = _link_points(messages)
    if link_points:
        lines.append("- 链接：" + "；".join(link_points))
    file_points = _file_points(messages)
    if file_points:
        lines.append("- 文件：" + "；".join(file_points))
    media = _media_line(messages)
    if media:
        lines.append("- 媒体：" + media)
    keywords = extract_keywords(messages)
    if keywords:
        lines.append("- 关键词：" + "、".join(keywords))
    return "\n".join(lines)


def group_display_name(group: GroupInfo | str) -> str:
    """群显示名：优先群名，其次备注 / 内部 id。"""
    if isinstance(group, GroupInfo):
        name = (group.name or "").strip()
        return name or (group.remark or "").strip() or (group.username or "").strip() or "（未命名群）"
    name = str(group or "").strip()
    return name or "（未命名群）"


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------
def build_context(
    messages: list[Message],
    groups: list[GroupInfo] | None = None,
    date: str = "",
    warnings: list[str] | None = None,
) -> RenderContext:
    """把一组消息汇总成渲染上下文（不调用 LLM）。

    参数:
        messages: 已采集/已按时间窗过滤的消息列表（按群归并，内部会按时间排序）。
        groups: 群列表；其顺序决定报告中群的顺序，空群也会保留一个「本时段无消息」块。
        date: 报告日期，形如 ``2026-11-09``；为空时取今天。
        warnings: 采集阶段产生的告警，渲染进 ``{{warn}}``。

    返回:
        ``RenderContext``，其中每个 ``GroupBlock`` 含 stats / messages / digest。
    """
    message_list = list(messages or [])
    group_list = list(groups or [])
    warning_list = [str(item) for item in (warnings or [])]
    report_date = str(date or "").strip() or datetime.now().astimezone().strftime("%Y-%m-%d")

    order: list[str] = []
    for group in group_list:
        name = group_display_name(group)
        if name not in order:
            order.append(name)

    by_group: dict[str, list[Message]] = {}
    for message in message_list:
        name = (message.group or "").strip() or "（未命名群）"
        by_group.setdefault(name, []).append(message)
    for name in by_group:
        if name not in order:
            order.append(name)

    blocks: list[GroupBlock] = []
    for name in order:
        group_messages = _sort_messages(by_group.get(name, []))
        stats = build_group_stats(group_messages)
        digest = build_digest(group_messages, stats)
        blocks.append(GroupBlock(name=name, stats=stats, messages=group_messages, digest=digest))

    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return RenderContext(
        date=report_date,
        generated_at=generated_at,
        groups=blocks,
        warn=warning_list,
        variables={},
    )
