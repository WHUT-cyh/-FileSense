# FileSense · 本地智能管家

> 《数智编程技术基础及应用》个人标志性成果

一个用 DeepSeek AI 读懂你本地文件的桌面应用：扫描目录 → AI 自动分类打标签 → 自然语言搜索 → 找出重复文件 → 一键归档。

---

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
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
| 扫描索引 | 选择文件夹（支持拖拽）、递归扫描，提取元数据 + 正文摘要（含 PDF/Word）+ MD5；增量扫描只处理新增与修改过的文件，并清理已删除记录 |
| AI 分类 | 调用 DeepSeek 批量分类（8 个文件一次请求），归入 10 个类别、打标签、生成建议文件名 |
| 自然语言搜索 | 解析「上周」「近 7 天」「PDF」「照片」「重复」等意图，支持关键词 + 类型 + 时间范围组合检索 |
| 重复检测 | 按 MD5 哈希找出完全相同的文件，显示可释放空间 |
| 智能重命名 | 把 AI 建议文件名一键应用到磁盘（单文件可改后应用，也可批量） |
| 归档执行 | 按 AI 分类自动把文件移动到对应文件夹，支持逐条撤销 |
| 空间报告 | 各类别文件占比、总容量、重复文件可释放空间 |
| 操作历史 | 扫描 / 分类 / 重命名 / 删除 / 归档全记录，归档可撤销 |
| 定时扫描 | 按 1 小时～每周的间隔自动增量扫描指定目录 |
| 系统托盘 | 关闭窗口后收进托盘继续运行定时任务，托盘菜单可恢复窗口或退出 |

---

## 技术栈

- **框架**：PyWebview（Python 桌面应用）
- **AI**：DeepSeek-chat（批量分类）
- **数据库**：SQLite（5 张表，本地持久化）
- **前端**：HTML + Tailwind CSS（本地打包，离线可用；暖杏橙浅色界面）

---

## 项目结构

```
FileSense/
├── app.py                  ← 主入口
├── core/
│   ├── db.py               ← SQLite 5 张表
│   ├── scanner.py           ← 文件扫描器（支持增量）
│   ├── deepseek_client.py   ← DeepSeek API 客户端
│   ├── query_parser.py      ← 自然语言搜索意图解析
│   └── archiver.py         ← 归档执行器
├── static/
│   ├── index.html          ← 界面
│   ├── tailwind.js         ← 本地 Tailwind（离线可用）
│   └── brand-icon-warm.jpg ← 图标
├── screenshots/            ← 界面截图
├── 作品说明文档.md
└── 打包说明.md
```

---

## 数据存储位置

首次运行后，数据库自动创建在：
`C:\Users\<你>\.filesense\filesense.db`，API Key 保存在同目录的 `config.json`
