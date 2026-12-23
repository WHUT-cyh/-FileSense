"""
FileSense · DeepSeek API 客户端
负责调用 DeepSeek 对文件内容进行智能分类（批量，单次请求处理多个文件）
"""
import json
import time
import urllib.request
import urllib.error

DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"
BATCH_SIZE = 8

CATEGORY_LIST = "课程笔记/合同协议/参考图片/代码脚本/办公文档/安装程序/压缩包/视频/音频/其他"

SYSTEM_PROMPT = f"""你是一个文件分类助手。用户会给出多个文件的名称、扩展名、大小和内容摘要。
请为每个文件判断类别、标签和规范文件名。

category 只能从以下列表中选一个：{CATEGORY_LIST}
suggested_name 是不含扩展名的规范文件名，例如「2025秋-数智编程-第3章课件」。
confidence 是 0 到 1 之间的小数。

只输出 JSON 数组，不要输出任何其他内容，顺序与输入文件一致：
[{{"index": 1, "category": "课程笔记", "tags": ["标签1", "标签2"], "suggested_name": "规范文件名", "confidence": 0.9}}]"""

USER_PROMPT_TEMPLATE = """共 {count} 个文件：

{items}"""


def _parse_json(text: str):
    text = text.strip()
    if text.startswith('```'):
        text = text.split('```')[1]
        if text.startswith('json'):
            text = text[4:]
        text = text.strip()
    return json.loads(text)


def call_deepseek(api_key: str, prompt: str, max_tokens=1200, max_retries=2):
    """
    调用 DeepSeek API，带重试
    返回 (parsed_json, error_msg)
    """
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(
                DEEPSEEK_API_URL,
                data=json.dumps(payload).encode('utf-8'),
                headers=headers,
                method='POST'
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode('utf-8'))
            content_text = result['choices'][0]['message']['content']
            return _parse_json(content_text), None

        except urllib.error.HTTPError as e:
            if e.code == 401:
                return None, "API Key 无效，请检查设置"
            if e.code == 429:
                if attempt < max_retries:
                    time.sleep(2 ** attempt)
                    continue
                return None, "请求过于频繁，请稍后重试"
            return None, f"HTTP 错误 {e.code}"

        except urllib.error.URLError:
            if attempt < max_retries:
                time.sleep(2 ** attempt)
                continue
            return None, "网络连接失败，请检查网络"

        except (json.JSONDecodeError, KeyError, IndexError) as e:
            return None, f"AI 返回格式错误: {str(e)[:100]}"

        except Exception as e:
            return None, f"未知错误: {str(e)[:100]}"

    return None, "重试次数已用完"


def _item_line(index: int, f: dict) -> str:
    size_kb = round(f.get('size', 0) / 1024, 1)
    excerpt = (f.get('excerpt') or '').strip()[:400] or '(无文本内容，仅根据文件名和类型判断)'
    return (f"{index}) 文件名：{f['name']} | 类型：{f.get('extension') or '无'} | 大小：{size_kb} KB\n"
            f"   摘要：{excerpt}")


def _failed(f: dict, error: str):
    """API 不可用时的降级结果：按扩展名粗分类"""
    return (f.get('fallback_category') or '其他', [], f['name'], 0.0, "failed", error)


def classify_files(api_key: str, files: list):
    """
    批量分类，返回与 files 等长的列表：
    [(category, tags, suggested_name, confidence, status, error)]
    """
    if not files:
        return []

    items = "\n".join(_item_line(i, f) for i, f in enumerate(files, start=1))
    prompt = USER_PROMPT_TEMPLATE.format(count=len(files), items=items)
    parsed, error = call_deepseek(api_key, prompt, max_tokens=200 + 220 * len(files))

    if error or not isinstance(parsed, list):
        msg = error or "AI 返回格式错误"
        return [_failed(f, msg) for f in files]

    by_index = {}
    for obj in parsed:
        if isinstance(obj, dict) and isinstance(obj.get('index'), int):
            by_index[obj['index']] = obj

    results = []
    for i, f in enumerate(files, start=1):
        obj = by_index.get(i)
        if not obj:
            results.append(_failed(f, "AI 未返回该文件的结果"))
            continue
        results.append((
            obj.get('category') or f.get('fallback_category') or '其他',
            obj.get('tags') or [],
            obj.get('suggested_name') or f['name'],
            float(obj.get('confidence') or 0.5),
            "success",
            None,
        ))
    return results
