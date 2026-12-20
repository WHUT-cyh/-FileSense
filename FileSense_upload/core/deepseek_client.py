"""
FileSense · DeepSeek API 客户端
负责调用 DeepSeek 对文件内容进行智能分类
"""
import json
import time
import urllib.request
import urllib.error

DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"

# 分类提示词
SYSTEM_PROMPT = """你是一个文件分类助手。根据用户提供的文件内容摘要，判断这个文件属于什么类别，并给出建议的规范文件名。

只输出 JSON，不要输出其他内容：
{
  "category": "类别（从以下选一个：课程笔记/合同协议/参考图片/代码脚本/办公文档/安装程序/压缩包/视频/音频/其他）",
  "tags": ["标签1", "标签2", "标签3"],
  "suggested_name": "建议的规范文件名（不含扩展名）",
  "confidence": 0.0到1.0之间的数字
}"""

USER_PROMPT_TEMPLATE = """文件名：{name}
扩展名：{ext}
大小：{size_kb} KB
内容摘要：{excerpt}

请分析这个文件属于什么类别，打什么标签，建议叫什么名字。"""


def call_deepseek(api_key: str, content: str, max_retries=2):
    """
    调用 DeepSeek API，带重试
    返回 (result_dict, error_msg)
    """
    prompt = USER_PROMPT_TEMPLATE.format(**content)

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.3,
        "max_tokens": 500,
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
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode('utf-8'))
                content_text = result['choices'][0]['message']['content'].strip()

                # 尝试解析 JSON
                # 有些模型会用 ```json 包裹
                if content_text.startswith('```'):
                    content_text = content_text.split('```')[1]
                    if content_text.startswith('json'):
                        content_text = content_text[4:]
                    content_text = content_text.strip()

                parsed = json.loads(content_text)
                return parsed, None

        except urllib.error.HTTPError as e:
            if e.code == 401:
                return None, "API Key 无效，请检查设置"
            if e.code == 429:
                if attempt < max_retries:
                    wait = 2 ** attempt
                    time.sleep(wait)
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


def classify_file(api_key: str, file_info: dict):
    """
    对单个文件进行 AI 分类
    返回 (category, tags, suggested_name, confidence, status, error)
    """
    size_kb = round(file_info.get('size', 0) / 1024, 1)
    content = {
        'name': file_info['name'],
        'ext': file_info.get('extension', ''),
        'size_kb': size_kb,
        'excerpt': file_info.get('excerpt', '')[:500] or '(无文本内容，仅根据文件名和类型判断)',
    }

    result, error = call_deepseek(api_key, content)

    if error:
        # 降级：用扩展名粗分类
        fallback = file_info.get('fallback_category', '其他')
        return fallback, [], file_info['name'], 0.0, "failed", error

    category = result.get('category', '其他')
    tags = result.get('tags', [])
    suggested_name = result.get('suggested_name', file_info['name'])
    confidence = result.get('confidence', 0.5)

    return category, tags, suggested_name, confidence, "success", None
