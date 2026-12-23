"""
FileSense · 自然语言搜索意图解析
把「上周的数智编程课件」「重复的照片」「近7天的PDF报告」拆成结构化查询条件
"""
import re
from datetime import datetime, timedelta

# 类型词 -> 扩展名
EXT_ALIASES = [
    (('ppt', '幻灯片', '演示'), ['.ppt', '.pptx'], 'PPT'),
    (('word', '文档'), ['.doc', '.docx'], 'Word'),
    (('excel', '表格'), ['.xls', '.xlsx'], 'Excel'),
    (('pdf',), ['.pdf'], 'PDF'),
    (('图片', '照片', '截图'), ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'], '图片'),
    (('视频', '录像'), ['.mp4', '.avi', '.mkv', '.mov'], '视频'),
    (('音频', '录音'), ['.mp3', '.wav', '.flac', '.aac'], '音频'),
    (('压缩包', 'zip'), ['.zip', '.rar', '.7z', '.tar', '.gz'], '压缩包'),
    (('代码', '脚本'), ['.py', '.js', '.html', '.css', '.java', '.c', '.cpp'], '代码'),
]

# 不参与关键词匹配的口语词
STOPWORDS = {'的', '了', '找', '帮我', '一下', '所有', '那些', '我', '看看', '文件', '文档', '关于',
             'the', 'a', 'an', 'of', 'for', 'find', 'all'}


def _day_start(d: datetime):
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def _time_rules(now: datetime):
    """返回 [(正则, 处理函数)]，处理函数接收 match 与 now，返回 (since, until, 描述)"""
    today = _day_start(now)
    monday = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    year_start = today.replace(month=1, day=1)

    def days_ago(n):
        return today - timedelta(days=n)

    return [
        (r'今天|当日', lambda m: (today, now, '今天')),
        (r'昨天', lambda m: (days_ago(1), today, '昨天')),
        (r'前天', lambda m: (days_ago(2), days_ago(1), '前天')),
        (r'本周|这周|这个星期', lambda m: (monday, now, '本周')),
        (r'上周|上个星期', lambda m: (monday - timedelta(days=7), monday, '上周')),
        (r'本月|这个月', lambda m: (month_start, now, '本月')),
        (r'上个月|上月', lambda m: (
            (month_start - timedelta(days=1)).replace(day=1), month_start, '上个月')),
        (r'今年|本年', lambda m: (year_start, now, '今年')),
        (r'近\s*(\d+)\s*天|最近\s*(\d+)\s*天',
         lambda m: (days_ago(int(m.group(1) or m.group(2))), now,
                    f'近 {m.group(1) or m.group(2)} 天')),
        (r'近\s*(\d+)\s*个月|最近\s*(\d+)\s*个月',
         lambda m: (days_ago(30 * int(m.group(1) or m.group(2))), now,
                    f'近 {m.group(1) or m.group(2)} 个月')),
    ]


def parse(query: str):
    """
    解析自然语言查询，返回：
    {tokens, exts, since, until, duplicates_only, labels, keyword}
    """
    now = datetime.now()
    text = (query or '').strip()
    labels = []
    since = until = None
    exts = []
    duplicates_only = False

    for pattern, handler in _time_rules(now):
        m = re.search(pattern, text)
        if m:
            since_dt, until_dt, label = handler(m)
            since, until = since_dt.isoformat(), until_dt.isoformat()
            labels.append(f'时间：{label}')
            text = text.replace(m.group(0), ' ')
            break

    if re.search(r'重复|重样|一样的', text):
        duplicates_only = True
        labels.append('仅重复文件')
        text = re.sub(r'重复的?|重样|一样的', ' ', text)

    for words, ext_list, label in EXT_ALIASES:
        hit = next((w for w in words if w.lower() in text.lower()), None)
        if not hit:
            continue
        m = re.search(re.escape(hit), text, re.IGNORECASE)
        if m:
            text = text[:m.start()] + ' ' + text[m.end():]
            exts = ext_list
            labels.append(f'类型：{label}')
            break

    text = re.sub(r'^(帮我|请|麻烦|找一下|查找|找|查一下|查|看看|看一下|给我|我要|所有|那些)\s*', '', text)
    text = re.sub(r'[的了]', ' ', text)
    chunks = [c.strip() for c in re.split(r'[\s,，、;；/]+', text) if c.strip()]
    tokens = [c for c in chunks if c.lower() not in STOPWORDS]
    if not tokens and not exts and not since and not duplicates_only:
        tokens = [query.strip()] if query.strip() else []

    for t in tokens:
        labels.append(f'关键词：{t}')

    return {
        'keyword': query.strip(),
        'tokens': tokens,
        'exts': exts,
        'since': since,
        'until': until,
        'duplicates_only': duplicates_only,
        'labels': labels,
    }
