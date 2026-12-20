# FileSense · 本地智能管家

> 《数智编程技术基础及应用》个人标志性成果

一个用 DeepSeek AI 读懂你本地文件的桌面应用：扫描目录 → AI 自动分类打标签 → 自然语言搜索 → 找出重复文件 → 一键归档。

---

## 快速开始

### 1. 安装依赖

```bash
pip install pywebview requests
```

### 2. 运行

```bash
python app.py
```

或双击 `启动.bat`

### 3. 配置 API Key

打开应用 → 左侧「设置」→ 填入 DeepSeek API Key → 保存

没有 Key？前往 [platform.deepseek.com](https://platform.deepseek.com) 获取。

---

## 功能模块

| 模块 | 说明 |
|------|------|
| 扫描索引 | 选择本地文件夹，递归扫描，提取元数据 + 内容摘要 + MD5 |
| AI 分类 | 调用 DeepSeek，把文件归入 10 个类别并打标签、建议文件名 |
| 重复检测 | 按 MD5 哈希找出完全相同的文件 |
| 自然语言搜索 | 跨文件名、内容摘要、标签检索 |
| 归档执行 | 按 AI 分类自动把文件移动到对应文件夹 |

---

## 技术栈

- **框架**：PyWebview（Python 桌面应用）
- **AI**：DeepSeek-chat
- **数据库**：SQLite（5 张表，本地持久化）
- **前端**：HTML + Tailwind CSS（暖杏橙浅色界面）

---

## 项目结构

```
FileSense/
├── app.py                  ← 主入口
├── core/
│   ├── db.py               ← SQLite 5 张表
│   ├── scanner.py           ← 文件扫描器
│   ├── deepseek_client.py   ← DeepSeek API 客户端
│   └── archiver.py         ← 归档执行器
├── static/
│   ├── index.html          ← 界面
│   └── brand-icon-warm.jpg ← 图标
├── screenshots/            ← 界面截图
├── 作品说明文档.md
└── 打包说明.md
```

---

## 数据存储位置

首次运行后，数据库自动创建在：
`C:\Users\<你>\.filesense\filesense.db`
