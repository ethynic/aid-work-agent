# Word 文档处理工具设计文档

> 版本: v2.0 | 创建日期: 2026-05-07 | 最后更新: 2026-05-07 | 状态: 已完成（v2 全量交付）

---

## 1. 背景与动机

### 1.1 现状（v1 已完成）

Word 文档处理功能已从 Skill 迁移为 Tool，当前架构：

```
Agent LLM → 解析用户意图 → 指定 task 参数 → word_process 工具执行
```

Agent LLM 同时负责：理解用户意图 **和** 决定调用哪个 word 操作。这导致：
- Agent 需要理解 word 工具的 9 种操作类型及参数格式，消耗大量 context
- Agent 经常不调用工具，而是自己编造文件内容
- 操作细节暴露给 Agent，增加了 prompt 复杂度

### 1.2 v2 目标

引入 **Word 工具内部 LLM 路由**：

```
Agent LLM → 只传上下文（用户需求 + 相关内容 + 附件）→ word_process 工具
                                                        ↓
                                              内部 LLM 决定操作 + 参数
                                                        ↓
                                              执行 pipeline → 返回结果
```

Agent 只需要知道："用户要 Word → 调 word_process，把相关信息传过去"。

### 1.3 设计原则

1. **Agent 侧极简**：Agent 只传 `context`（用户需求描述 + 相关附件 + 对话内容），不指定操作类型
2. **内部 LLM 路由**：Word 工具内部调用 LLM，根据 context 判断需要执行哪些操作及参数
3. **上下文完整性**：Agent 传过来的 context 必须包含足够信息——附件路径、对话中的 Markdown 内容等
4. **内部过程不暴露**：Word 工具内部的 LLM 调用、pipeline 执行过程对 Agent 透明

---

## 2. 架构设计

### 2.1 整体流程

```
用户: "帮我把刚才的行程安排生成一份Word文档"
          │
          ▼
Agent LLM 看到 word_process 工具描述:
  "所有 Word 文档相关操作都通过本工具处理，把用户需求和相关信息传过来"
          │
          ▼
Agent 调用 word_process:
  context = "用户要求将之前对话中的行程安排生成Word文档。
            行程内容如下：
            # 贵州研学行程安排
            | 天数 | 主题 | ...
            ..."
          │
          ▼
Word 工具内部 LLM:
  分析 context → 判断操作: md_to_word
  提取参数: template=default, title="贵州研学行程安排", output_name="贵州研学行程安排.docx"
          │
          ▼
执行 pipeline: md_to_word(context中的Markdown)
          │
          ▼
返回: { success: true, download_url: "/api/files/xxx/download" }
```

### 2.2 模块结构

```
src/tools/word/
├── __init__.py                 # 导出 WordProcessTool
├── word_process_tool.py        # Agent 入口 + 内部 LLM 路由
├── word_router.py              # [新增] 内部 LLM 路由器
├── word_lib.py                 # 核心库（文件操作、样式管理、跨 run 替换）
├── word_reader.py              # Word 读取
├── word_to_md.py               # Word → Markdown
├── md_to_word.py               # Markdown → Word（含富文本表格渲染）
├── word_modifier.py            # 内容修改操作
├── word_formatter.py           # 格式化操作
├── word_differ.py              # 文档对比
├── template_manager.py         # 模板管理
└── assets/
    └── templates/              # 模板 JSON 文件
```

### 2.3 分层架构

```
┌─────────────────────────────────────────────────────────┐
│                    Agent（主智能体）                      │
│  只看到简短的工具描述，调用时传 context + file_paths       │
└───────────────────────┬─────────────────────────────────┘
                        │ word_process(context=..., file_paths=...)
                        ▼
┌─────────────────────────────────────────────────────────┐
│                 WordProcessTool（入口）                    │
│  1. 接收 Agent 传来的 context 和 file_paths              │
│  2. 调用内部 LLM 路由，决定操作类型和参数                  │
│  3. 路由失败则返回错误提示                                 │
└───────────────────────┬─────────────────────────────────┘
                        │
                        ▼
              ┌─────────────────────┐
              │  WordRouter（内部LLM）│
              │  分析 context →       │
              │  输出: task + params  │
              └─────────┬───────────┘
                        │
                        ▼
              ┌─────────────────────┐
              │  Pipeline 执行引擎   │
              │  按序执行各操作      │
              │  自动注册下载文件    │
              └──────────┬──────────┘
                         ▼
              返回结果给 Agent
              (download_url / 内容 / 错误信息)
```

---

## 3. Agent 侧接口设计

### 3.1 工具描述（Agent 看到的）

```
Word文档处理工具。所有与Word文档(.docx)相关的操作都通过本工具处理。

⚠️ 触发规则 — 遇到以下场景必须调用本工具：
- 用户要求生成、导出、创建Word文档
- 用户要求读取、分析、修改、格式化、对比Word文件
- 用户上传了.docx文件并要求处理
不要自己生成文件内容，一律交给本工具。

调用方式：
- 将用户的原始需求描述和相关内容放在 context 中
- 如果需要将对话内容转为Word，context 中必须包含完整的 Markdown 文本
- 用户上传的附件路径放在 file_paths 中
工具会自动判断并执行合适的操作。
```

### 3.2 输入参数

```python
class WordProcessInput(BaseModel):
    instruction: Optional[str] = Field(
        None,
        description="用户目的描述，如生成Word、读取、修改、格式化、对比文档。"
                    "生成Word时建议只放目的，不要混入正文。"
    )
    content: Optional[str] = Field(
        None,
        description="待处理正文内容。生成Word时优先使用此字段传完整 Markdown 文本，"
                    "不要把'生成一份Word'等工具指令写入正文。"
    )
    content_type: Optional[str] = Field(
        None,
        description="content 的格式类型，可选：markdown、text、auto。默认自动识别。"
    )
    output_name: Optional[str] = Field(
        None,
        description="输出文件名，可选。生成Word时可传入业务文件名。"
    )
    context: Optional[str] = Field(
        None,
        description="兼容旧调用：用户的原始需求描述和相关内容。"
                    "如果要把对话中的内容转为Word，这里必须包含完整的 Markdown 文本；"
                    "新调用建议改用 instruction + content。"
    )
    file_paths: Optional[List[str]] = Field(
        None,
        description="附件文件路径列表（用户上传的 .docx/.md 文件等）"
    )
```

**字段职责**：

| 字段 | 用途 |
|------|------|
| `instruction` | 用户目的描述（生成/读取/修改/格式化/对比），建议不混入正文 |
| `content` | 待处理正文内容（完整 Markdown），生成 Word 场景优先使用 |
| `content_type` | content 格式：`markdown` / `text` / `auto`，默认自动识别 |
| `output_name` | 输出文件名（业务文件名），不传时从 Markdown 标题推断 |
| `context` | **兼容旧调用**：用户原始需求描述和相关内容；新调用建议改用 `instruction + content`。仅传 context 时由 `_normalize_input` 做兼容拆分（识别其中 Markdown 正文作为 content、前缀作为 instruction） |
| `file_paths` | 附件文件路径列表（用户上传的 .docx/.md 文件等） |

Agent **不传** `task` 和 `params`，操作类型和参数完全由内部 LLM 决定。

### 3.3 Agent 调用示例

#### 场景 1：把对话中的内容生成 Word

```
Agent 调用:
  word_process(
    context = "用户要求将之前对话中讨论的行程安排生成Word文档。
              以下是行程安排的完整内容：
              # 贵州研学行程安排
              ## 5天4晚行程表
              | 天数 | 主题 | 核心安排 | 教育亮点 |
              |------|------|---------|---------|
              | Day 1 | 启程 | ... | ... |
              ..."
  )

工具内部 LLM 判断: md_to_word
工具执行: 将 context 中的 Markdown 转为 Word
返回: { success: true, download_url: "/api/files/xxx/download" }
```

#### 场景 2：用户上传了 Word 文件要求修改

```
Agent 调用:
  word_process(
    context = "用户要求将合同中的'XX公司'替换为'YY科技有限公司'，日期改为2026年",
    file_paths = ["/storage/uploads/tenant1/user1/file_abc123.docx"]
  )

工具内部 LLM 判断: modify, operations=[{replace_text, ...}]
工具执行: 读取文件 → 替换文本 → 保存副本
返回: { success: true, download_url: "/api/files/xxx/download" }
```

#### 场景 3：读取 Word 文件内容

```
Agent 调用:
  word_process(
    context = "用户想了解这个文档的内容",
    file_paths = ["/storage/uploads/tenant1/user1/file_abc123.docx"]
  )

工具内部 LLM 判断: read (或 word_to_md)
工具执行: 读取文档内容
返回: { success: true, content: "文档文本内容...", tables: [...] }
```

#### 场景 4：对比两份文档

```
Agent 调用:
  word_process(
    context = "用户要求对比这两个合同版本的差异",
    file_paths = ["/path/to/v1.docx", "/path/to/v2.docx"]
  )

工具内部 LLM 判断: diff
工具执行: 对比两份文档
返回: { success: true, diff_text: "...", change_count: 5 }
```

---

## 4. 内部 LLM 路由设计

### 4.1 路由器职责

`WordRouter` 是 Word 工具内部的 LLM 调用模块，负责：

1. 接收 Agent 传来的 `context` + `file_paths`
2. 调用 LLM 分析用户意图，输出结构化的执行计划
3. 返回 `{ task: "md_to_word", params: {...} }` 或 `{ task: "read,modify", params: {...} }`

### 4.2 路由 Prompt

```
你是 Word 文档处理工具的内部路由器。根据用户的请求和上下文，决定应该执行哪些操作。

## 可用操作

1. read - 读取Word文档的文本内容和表格
2. analyze - 分析Word文档的结构（段落样式、字体、表格布局、页面设置）
3. word_to_md - 将Word文档转换为Markdown文本
4. md_to_word - 将Markdown文本转换为Word文档
5. modify - 修改Word文档内容（替换文本、增删段落/表格等）
6. format - 格式化Word文档（字体、段落格式、页面设置、页眉页脚）
7. fill_template - 填充Word模板中的变量占位符（支持多语法：{{x}}/{x}/【x】/[x]/%x%；variables 值可为字符串，也可为数组按表格行循环填充）
8. list_templates - 列出可用的文档模板
9. diff - 对比两个Word文档的差异
10. scan_placeholders - 扫描Word模板中的占位符变量

## 判断规则

- context 中包含 Markdown 格式内容且要求生成/导出 Word → md_to_word
- context 要求读取/查看/了解 Word 文件内容 → read（如果有文件）
- context 要求修改/编辑/替换 Word 文件 → modify
- context 要求格式化/排版 Word 文件 → format
- context 要求填充模板/替换变量 → fill_template
- context 要求查看/列出模板里有哪些占位符/变量/待填项 → scan_placeholders（可与 fill_template 组合：先扫描再填充）
- context 要求对比/比较两个文件 → diff
- context 要求查看模板 → list_templates
- 有文件且只要求转为 Markdown → word_to_md
- 操作可组合，如 "先读取再修改" → read,modify

## 输出格式

严格输出 JSON，不要输出其他内容：
{
  "task": "md_to_word",
  "params": {
    "template": "default",
    "title": "从内容中提取的标题",
    "output_name": "从内容推断的文件名.docx"
  },
  "reason": "用户要求将行程安排生成Word，context中包含完整的Markdown表格内容"
}

如果是 modify 操作，params 中应包含 operations 列表：
{
  "task": "modify",
  "params": {
    "operations": [
      {"type": "replace_text", "target": "XX公司", "replacement": "YY科技有限公司"}
    ],
    "output_name": "修改后的文件名.docx"
  },
  "reason": "用户要求替换合同中的公司名称"
}

## 用户上下文
{context}

## 附件文件
{file_paths}
```

### 4.3 路由器实现

```python
# src/tools/word/word_router.py

class WordRouter:
    """Word 工具内部 LLM 路由器"""

    def __init__(self):
        from src.llm.gateway import LLMGateway
        self.gateway = LLMGateway()

    async def route(self, context: str, file_paths: list = None) -> dict:
        """
        根据上下文决定操作类型和参数。

        Returns:
            {"task": "md_to_word", "params": {...}} 或
            {"task": "read,modify", "params": {...}}
        """
        prompt = self._build_prompt(context, file_paths)
        response = await self.gateway.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
        return self._parse_response(response)

    def _build_prompt(self, context, file_paths):
        # 组装路由 prompt（见 4.2）
        ...

    def _parse_response(self, response):
        # 解析 LLM 输出为结构化 JSON
        ...
```

### 4.4 LLM 调用开销

- 内部路由使用与主智能体相同的 LLM 提供者，temperature=0，max_tokens=512
- 只输出一个 JSON，token 消耗极少（~200 token）
- 路由失败时直接返回错误提示，不使用关键词 fallback

---

## 5. 内部操作详情（Agent 不可见）

以下内容供工具内部使用，Agent 不会看到。

### 5.1 操作类型与参数

| 操作 | 输入 | 输出 |
|------|------|------|
| read | file_paths | 文本内容、表格数据、文档元信息 |
| analyze | file_paths | 段落结构、表格详情、页面设置 |
| word_to_md | file_paths | Markdown 文本 |
| md_to_word | Markdown 正文或正文附件、可选标题与输出名 | file_path、file_name |
| modify | file_paths + params.operations | file_path、file_name |
| format | file_paths + params.format_operations | file_path、file_name |
| fill_template | file_paths + params.variables（值可为字符串或数组） | file_path、file_name、替换反馈 |
| scan_placeholders | file_paths | 占位符列表（name/syntax/count）+ 变量名列表 |
| list_templates | 无 | 模板列表 |
| diff | file_paths(2个) + params.output_format | 差异报告 |

### 5.2 Pipeline 机制

支持逗号分隔的多操作组合，按序执行，前一步输出自动传递给后一步：

```
read,modify        → 先读取内容，再执行修改
md_to_word,format  → 先转Word，再格式化
read,fill_template,format → 读取→填充变量→调整格式
```

### 5.3 下载注册

Agent 从工具取得成品路径和展示名后调用 `cp`，由 `cp` 登记下载并展示下载卡片。HTTP 写接口在响应前直接登记下载。

### 5.4 文件存储

新成品写入配置存储根下的 `tenants/{tenant}/conversation/`。工具可以为同名成品分配独立子目录，HTTP 使用唯一文件 ID 作为物理文件名。历史上传目录继续用于解析已有附件。

---

## 6. Agent 传上下文的关键要求

这是整个设计的核心——Agent 传过来的 `context` 质量直接决定工具能否正确执行。

### 6.1 必须传的内容

| 场景 | context 中必须包含 | 原因 |
|------|-------------------|------|
| 生成 Word | 在 `content` 提供完整 Markdown 正文，或在 `file_paths` 提供 Markdown 正文附件 | `instruction` 描述转换要求，正文独立传递；兼容在旧 `context` 内传入正文 |
| 修改文件 | 具体的修改指令（替换什么、替换为什么） | 内部 LLM 需要构造 operations 列表 |
| 填充模板 | 变量名和值的映射 | fill_template 需要 variables 字典 |
| 读取文件 | 无特殊要求 | 只需 file_paths |

### 6.2 附件处理

- 用户上传的 .docx 文件路径通过 `file_paths` 传入
- Agent 在 context 中应说明对附件的操作意图（"读取这个文件"、"修改这个合同"等）
- 文件路径来自对话上下文中的附件信息

### 6.3 对话内容转 Word

这是最常见的场景。Agent 必须：
1. 从对话历史中提取需要转为 Word 的完整内容
2. 将内容以 Markdown 格式放入 `context`
3. 说明用户想要的文档标题、模板偏好等（如果有）

**错误示例**（context 太简短）：
```
context = "用户要求生成行程Word"
```

**正确示例**（包含完整内容）：
```
context = "用户要求将行程安排生成Word文档。
以下是完整的行程内容：

# 贵州研学行程安排
## 5天4晚行程表

| 天数 | 主题 | 核心安排 | 教育亮点 |
|------|------|---------|---------|
| Day 1 | **启程** | 贵阳集合 | 了解背景 |
| Day 2 | **仰望** | 参观天眼 | 科学原理 |
..."
```

---

## 7. HTTP API 接口

所有处理文件的 Word HTTP 接口使用已登录请求的身份解析输入，多个输入逐一解析。生成 DOCX 的接口使用同一套租户目录、唯一物理文件、展示名称和下载登记逻辑，登记成功后返回下载信息。同步的 DOCX 读取、编辑与保存在线程中执行。

工具交付由 `cp` 负责。会话产物使用独立物理文件，展示名可以重复。批量修改或格式化有失败项时返回操作结果，调用方据此修正请求。显式 Markdown 正文优先；仅提供转换指令与 Markdown 附件时，读取附件正文。旧模板填充按源文本匹配并统计次数，新值中的标记作为用户数据保留。

API 层绕过 Agent 和内部 LLM，直接调用子模块。

| 端点 | 功能 |
|------|------|
| `POST /api/word/md-to-docx` | Markdown 转 Word |
| `POST /api/word/docx-to-md` | Word 转 Markdown |
| `POST /api/word/read` | 读取 Word 文档 |
| `POST /api/word/analyze` | 分析文档结构 |
| `POST /api/word/modify` | 修改文档内容 |
| `POST /api/word/format` | 格式化文档 |
| `POST /api/word/fill-template` | 填充模板变量 |
| `POST /api/word/diff` | 对比文档差异 |
| `GET /api/word/templates` | 列出模板 |

`POST /api/word/md-to-docx` 需要登录。它接受 `markdown_content` 和可选的 `filename`、`template`、`title`，模板可以是当前租户可读的 DOCX 路径或 `file_id`。没有登录时返回 401，模板越权时返回 403。生成文件以唯一文件名存入当前租户附件目录，清理后的 `filename` 用于下载显示名。文件登记成功后返回 `success`、`file_path`、`file_size`、`file_id` 和 `download_url`。转换或文件登记失败时返回 `success: false`。

---

## 8. 实施计划

### Phase 1: v1 已完成 ✅

基础工具实现、Pipeline 引擎、HTTP API、单元测试。所有 9 种操作已实现并通过测试。

### Phase 2: 内部 LLM 路由 ✅ 已完成

| 序号 | 任务 | 状态 |
|------|------|------|
| P2-1 | 精简 Agent 侧工具描述，只暴露 context + file_paths | ✅ 已完成 |
| P2-2 | 移除 task/params 输入参数，Agent 不再指定操作类型 | ✅ 已完成 |
| P2-3 | 新增 `word_router.py`，实现内部 LLM 路由 | ✅ 已完成 |
| P2-4 | 路由失败时直接返回错误提示（无 fallback） | ✅ 已完成 |
| P2-5 | Agent 侧上下文传递引导（在工具描述中强调必须传完整内容） | ✅ 已完成 |

---

## 9. 风险与注意事项

1. **内部 LLM 调用延迟**：路由会增加一次 LLM 调用（~500ms），所有 Word 操作都必须经过 LLM 路由
2. **LLM 路由出错**：内部 LLM 可能输出无效 JSON 或错误的操作选择。路由失败时直接返回错误提示给 Agent
3. **Agent 传的 context 质量不稳定**：Agent 可能传简短的描述而非完整内容。工具描述中已强调必须传完整内容，但仍需在工具内部做防御性检查
4. **LLM 调用成本**：每次 word 工具调用多一次 LLM 请求（~200 token），成本可控
5. **Markdown 转 Word 的表格渲染**：已支持 `**bold**`、`<br>` 换行、列宽自动分配，但复杂 Markdown（嵌套表格、合并单元格）仍有限制

---

## 10. 内部参考样式与样版复刻入口

参考 DOCX 样式提取用于内部样式制作和显式转换调用。用户在对话中指定一份 Word 作为模板时，进入第 12 节的样版复刻。生成新文档使用第 13 节的默认内建样式，命名样式目录单独推进。

1. **对话入口**由 `word_process` 检查用户指定的模板。工具的 `template_file` 接收模板路径或 file ID，`file_paths` 也可携带来源附件。仅有一个附件且明确要求复刻时可直接检查，存在多个可选附件时由 Agent 指定模板。
2. **既有显式转换调用**可通过适配器提供授权的 DOCX 样式参考，沿用原路径解析及接口契约。转换器使用参考文件的样式、首节基础页面设置和示例表外观生成新正文。 [原生渲染设计](#13-markdown-转-word-原生渲染)

---

## 11. 占位符多语法与行循环填充

`fill_template` / `scan_placeholders`（`template_manager.py`）的占位符引擎能力（2026-08-15 增强）：

1. **多语法识别**：`{{x}}`（允许内侧空格 `{{ x }}`）、`{x}`、`【x】`、`[x]`、`%x%`，按语法优先级匹配（`{{x}}` 内部的 `{x}` 不重复识别）；按原文实际出现形式逐串替换，正文普通方括号引用 `[1]`、百分数 `100%` 不误伤。`[x]`/`%x%` 按启发式过滤（变量名须为标识符样式：字母/数字/下划线/中文、长度 ≥2 且至少含一个字母/中文/下划线，剔除 `[1]` 纯数字与含标点串）；误报匹配不占用字符区间，`%x%` 逐起点配对，裸百分数（如 `立省10%，折扣：%折扣%`）不会吞掉后面的真占位符。
2. **全文档覆盖**：`word_lib.iter_all_paragraphs` 用 `body.iter(qn('w:p'))` 一把抓正文段落（含嵌套表格、`w:sdt` 内容控件、`w:txbxContent` 文本框）+ 各 section 页眉页脚（含 first_page/even_page）内全部段落；`paragraph_text_runs` 额外覆盖 `w:hyperlink`、`w:ins` 内的 run，修复超链接占位符漏替换。脚注/尾注在独立 part，明确不支持。`word_modifier` 的 `replace_text` 同步复用该迭代器。
3. **占位符扫描**：`scan_placeholders` 返回 `[{name, syntax, count}]`（count 降序）+ 去重变量名列表，供 Agent 填充前先查看模板待填项；`word_process` 路由为 `scan_placeholders` 操作（只读，不产生新文件，无需 cp）。
4. **替换反馈**：`fill_template` 返回 `{total, per_variable, unmatched_variables（提供了但没匹配到）, remaining_placeholders（没提供的仍留在文档）}`，静默漏填可见。
5. **表格行循环**：`{{#列表名}}` ... `{{/列表名}}` 标记行区间，`variables[列表名]` 为 `List[Dict]` 时区间模板行按条数 deepcopy 复制并逐条替换字段（条目字段 > 全局变量兜底），空列表删除区间行；同名循环只处理第一个；同表多个循环按文档序选取、倒序展开（先行展开增删行不使后续区间行号失效）。

### 11.1 能力边界（设计决策，明确不做）

以下能力**永远不会实现**（2026-08-16 产品决策）：条件块（`{{#if}}`）、图片/富文本占位符值、脚注/尾注、vMerge 跨行循环、段落级循环。

旧占位符引擎处理标量和明细行循环。用户指定 Word 样版并要求保留版式时，Agent 使用第 12 节的 `inspect → fill → cp` 流程；使用内置样式生成新文档时，Agent 提供 Markdown 正文。

## 12. DOCX 样版复刻服务

首批实现结构与锚点提取、定位回填、动态表格和结果校验。此节描述原样版复刻。样式参考和显式占位符适用第 10、11 节。 [调研与基线](../../research/word-service-extraction-research.md) · [开发计划](../../plans/plan-word-docx-service.md)

### 12.1 层级与接口

| 层 | 契约 |
| --- | --- |
| `src/services/word/` | 同步 Python 文档能力。接收已授权的本地 DOCX 和确定性数据。以 `python-docx` 和 OOXML 操作实现。 |
| `word_process` | 增加显式样版检查和回填。调用前解析附件权限，确定输出位置，按项目异步规范调度，按原流程用 `cp` 交付。 |
| `doc-layout-clone` | 按原脚本独立运行，保留现有 DOCX/PDF、问答、取数、计算和缓存流程，作为现用流程和并行验收基线。 |

`inspect_layout(template_path)` 返回模板 SHA-256、结构记录、文本转储、可用于生成计划的 anchors 和 tables_schema。沿用 `P/T/H/F` 坐标，支持正文段落、顶层表格和默认页眉页脚。

`fill_layout(template_path, output_path, plan)` 从源文件副本出发。计划为 JSON 可表达的结构，支持用检查返回的 `template_sha256` 绑定样版。

- `fields` 含 `key`、`required`、`value` 和 `locators`。支持 `literal`、`regex`、`after_label`、`cell`、`paragraph` 和既有作用域、段落或表格坐标限制。定位项可覆盖 `value` 以保留调用方已计算的显示值。
- `tables` 指定表索引、样板行、需保留的表尾行、逐行单元格写入列表和表尾写入。用源样板行克隆样式，明细可以为零行。支持横向合并，动态区域存在跨行合并时返回明确诊断。
- `cell_updates` 指定固定表格单元格写入。显式给出的原文字串无法匹配时报告失败。`sample_values` 是调用方确认必须排除的样例文本，检测到残留则报告失败。
- 返回 `ok`、命中或缺失诊断、动态表行数与版式检查结果。写入临时文件并复读校验，只有通过后才替换输出并返回可交付路径。源样版不可覆盖。候选实现可以离线导入和执行。

替换仅影响目标文本。保留未命中的字体和段落属性、单元格布局、图片、链接和域。跨 Run 的新值继承起始位置的格式，同时保留 Run 属性和邻近内容。公式求值、来源规则和会话文件登记由调用方负责。

检查结果的 `structure` 含 `paragraphs`、`tables`、`headers` 和 `footers`。坐标按原件从 0 开始，`compact_dump` 提供逐条文本，`text` 为合并的转储，`anchors` 提供坐标与原文。

动态表的 `tables[]` 使用 `table_index`、`sample_rows`、`footer_rows`、`rows` 和 `total_cells`。每个 `rows[]` 是一行的写入列表，条目含 `col`、`value` 与可选的 `sample`。克隆首条声明的样板行，在原样板区域插入结果。表尾写入按 `footer_index` 指向保留行，或用 `row` 指向输出行。固定 `cell_updates[]` 使用输出的 `table`、`row`、`col`。

文字定位在同一文本片段内跨 Run。`after_label` 可越过既有制表符和软换行，在同一段落内填写标签后的首个值片段。声明的 `stop` 命中时限定整段替换范围，原控制节点保留。域、绘图、分页、分栏和不同链接隔开编辑范围。标签后只有这些边界而无编辑槽位时报告未命中。回填内容的 CRLF、CR、LF 和制表符写为 Word 控制节点，并在复读成品时检查这些节点。相同物理页眉因节链接出现多个坐标时，单个定位只命中一次。字段定位使用源坐标，明细行的数据由动态表写入。报告使用 `fields_total`、`fields_filled`、`missing_required`、`unmatched_locators`、`tables`、`layout`、`sample_residue` 和带稳定代码的 `errors`。

### 12.2 独立评测与入口切换

1. 用包含中英文、重复样例、混合格式、页眉页脚、图片或域、多节与合并表格的固定合成样本直接导入服务。内容检查覆盖目标值、未授权区域、缺失、零值和零行。版式使用独立 OOXML 读取核对节属性、Run 属性、表格列宽、合并、行样式及页眉页脚等，能识别加粗和列宽变化。复杂样本在相同渲染器和字体环境检查。
2. 通过评测与审查后，为 `word_process` 增加显式 `layout_action`，值为 `inspect` 或 `fill`。经可信附件解析取得样版，`fill` 携带 `layout_plan`。缺资料时由 Agent 继续采集。回填在执行前发出既有机制的等待提示。
3. 用相同样版和资料分别走原技能和 `word_process`，比较锚点、已确认字段、动态表格、合计、未编辑区域和实际交付。技能保持原脚本与参数。工具链由 Agent 根据对话或附件整理样版、资料和已求值的计划。PDF 单独评测选页、可编辑性和版式。
4. DOCX 替代验收覆盖代表性真实样版和从用户需求到交付的对话，检查缺资料时的继续采集和资料齐备后的成品。原技能在替代验收及入口切换前继续使用。

### 12.3 DOCX 调用与结果

`word_process` 的 `inspect` 接收一个样版路径或文件 ID，返回 `template_sha256` 与锚点、表结构。超长摘要返回预览与 `layout_content_file`，可用 `read` 分页读取完整 JSON。调用 `fill` 时用同一样版、实际资料和检查返回的摘要编制计划。成功的 `file_path` 和 `file_name` 用于 `cp` 交付。输出由系统在当前租户会话目录分配唯一物理文件名。失败只返回诊断代码和必要的字段、定位索引。

`doc-layout-clone` 继续执行原有 DOCX 与 PDF 流程。Word Service 的 DOCX 样版能力由 `word_process` 调用，工具交付流程使用 `inspect → fill → cp`。工具要求计划中的字段和明细已求值，原技能的问答、计算和来源审计在替代验收时与工具侧完成的用户流程进行对照。

### 12.4 精确定位和结果校验

检查结果的 `coord` 可以限定目标区域。传入该坐标时，其他位置条件须同时满足。未知坐标或冲突条件返回定位诊断，禁止扩大为全文替换。显式零次匹配可用于断言原文已经不存在，回填计数只包括实际命中的字段。工具提交的计划须包含有效写入或动态行操作。未提供可选字段的值可跳过，数字 0 和布尔 false 均为有效值。

普通查找替换在目标缺失时返回零命中诊断，批次按既有失败逻辑处理。空批次及全部未命中的格式调整不发布文件。设置字体时保留超链接和内嵌对象，整段替换清除原链接文字。页面方向与纸张尺寸同步保存。差异报告按第 1 段开始展示，机器读取的段落索引从 0 开始。

Markdown 保留正文中的 Windows 盘符路径、UNC 路径和代码，包括含空格、方括号的目录。兼容已有的转义换行输入，覆盖文件路径后另起一行写说明的情况。路径与换行含义有歧义时，调用方可以用行内代码标出路径，换行传实际换行符。

与现用技能并行期间，已启用的复刻技能按自身流程执行，业务技能继续使用工具生成独立文档。

DOCX 检查与回填共享原件坐标及跨 Run 的可编辑文本边界。`inspect` 提供可引用的坐标、原文和可用的定位条件，涵盖正文、空白单元格、顶层表格和可编辑的页眉页脚。占位符作为精确字面量处理，样例值以坐标或标签限定范围。文档内容在单次回填中按区域组织，已解析位置与文本片段可复用。

既有计划字段继续有效。定位项可声明 `expected_count` 及按坐标整段或整格写入时的 `expected_text`，用来校验预期命中数和目标原文。Agent 的新计划从 `inspect` 取得同一样版的 `template_sha256`，优先引用具体坐标并声明命中预期。完整计划先匹配、核对必填项及写入区间，再局部修改 OOXML。命中多处、原文变化或操作重叠返回字段、位置和可操作的诊断，失败路径不交付文件。

保存后分别核对目标文本、表格行数、明确要求替换的样例和版式结构。报告包含命中位置、动态表格和内容及版式校验摘要。Word 版式验收同时检查原件的非目标区和成品的分页效果，按实际文字长短及动态明细变化核对允许的重排。

用户明确指定 Word 文件作为模板时，Agent 与工具走复刻；有占位符和只有样例的文件用相同入口。有多个附件时，Agent 指定模板文件和资料的各自角色。工具在识别明确复刻意图时优先检查模板，供 Agent 准备计划。文档生成使用内置样式，参考 DOCX 的样式提取作为内部样式制作能力。原技能独立运行，PDF 和内置样式目录分阶段验证。

资料不足时，Agent 先读取授权附件和知识库，使用现有计算能力得出可以确定的值，再把剩余缺项组织成 `ask_user` 问卷，按实际渠道支持的题型和题数分组。收到回答后，Agent 将答案对应到字段并记录来源，资料齐备后调用 `fill`，随后用 `cp` 交付。替代流程以这条问卷链路取代原技能的 Word 采集表。Word Service 的输入为已确认的值和定位计划，负责文档编辑与结果校验。

### 12.5 技能替换目标

最终用纯业务说明的 Skill 替换原有脚本型 `doc-layout-clone`。Skill 描述适用场景、模板与资料的角色、待补字段处理、内容来源和交付标准，并说明 Agent 在各步骤调用哪些现有工具。缺项问卷由 Agent 直接调用自身的 `ask_user`。Word 文档的读取、定位、回填和校验由 `word_process` 调用 Word Service 完成，成品由 Agent 调用 `cp` 交付。候选 Skill 仅提供业务说明，运行依赖平台工具提供的处理能力。

原技能作为现用流程和对照基线保留到替代验收通过。DOCX 用候选 Skill 从真实用户需求走到成品。PDF 按独立评测通过的范围切换。

### 12.6 占位符清单与残留定位

复刻检查返回占位符的变量名、语法、原文、命中数和可直接用于回填的定位。识别复用既有占位符规则，匹配遵守回填的跨 Run 与保护节点边界。同一物理位置被合并单元格或链接页眉引用时只计一次。表格信息补充文档明示的重复表头、合并和行循环标记。循环标记仅描述检查结果，动态行仍通过原有 `tables` 计划执行。

回填继续校验明确要求替换的样例。成品回读发现残留时返回位置及数量，正文、表格和页眉页脚优先使用回填坐标，其他已扫描区域使用文档部件和段落索引。工具按现有上限返回必要的坐标和计数，回填失败的报告沿用原有错误契约。旧占位符入口继续兼容。

### 12.7 回填完整性和疑似样例复核

DOCX 复刻在成品回读时，检查动态行展开后的样版内容中识别到的占位符是否仍留在原位置。沿用 `inspect` 的解析、保护边界和物理位置去重。`{{变量}}` 默认视为必填，未填时返回名称、语法、坐标与次数并阻止发布。改写邻近标签或调整标记空格后仍按同一变量复查。单花括号、括号和百分号语法也返回位置供复核，这些写法在历史文件中可能是普通正文。用户明确允许保留某变量名时，可以用 `layout_plan.preserve_placeholders` 列出准确名称，适用于该名称的全部位置。动态表实际删去的样例行、表格行循环标记和新值引入的占位符样文字无需视为未填项。

对带金额、百分比、人数、数量或工期等单位的业务数值，比较实际写入前与成品中同一段落保留的值。未在 `sample_values` 声明、仍然原样保留的疑似数值按位置和次数提示。新写入的金额和常规年份或章节编号不列为候选；法规、固定条款和碰巧相等的数值可能需要保留，Agent 依据用户要求和资料复核，提示本身允许正常生成。已明确要求替换的 `sample_values` 继续阻止交付。

`word_process` 同时在成功与失败结果中提供适用的诊断，按现有大内容机制落盘并允许 `read` 分页。疑似业务数值的响应和诊断文件只包含位置和数量。候选 Skill 在 `cp` 前复核提示，遇到需要更正的内容则调整计划重新回填。既有模板、样式与 PDF 入口沿用各自的契约。

## 13. Markdown 转 Word 原生渲染

使用 `markdown-it-py` 解析 Markdown，由 Word Service 用 `python-docx` 生成可编辑的 DOCX。此功能按参考文档的样式生成新的正文，原样版定位回填由第 12 节负责。 [开发计划](../../plans/plan-word-markdown-renderer.md)

### 13.1 服务和调用契约

`src/services/word/` 提供同步的 `render_markdown(markdown, *, reference_doc=None, title="", author="", image_paths=None)`，返回 `python-docx` 的文档供调用方保存。参考文件和图片已由调用方授权。图片以 Markdown 源标识到已授权本地路径的映射传入，服务实例无需网络、下载登记、模型或工具上下文。图片解析失败时保留对应 alt。链接生成 Word 超链接。

| Markdown | DOCX |
| --- | --- |
| 标题、段落、强调、行内代码、超链接 | 原生段落样式、Run 和链接。中英文混排保留参考文档的字体设置。 |
| 有序与无序列表、嵌套和起始编号 | Word 编号定义和层级，多个列表各自起算。 |
| 管道表格 | 原生可编辑表格。保留列对齐、表头跨页重复、单元格内的强调、链接、图片和换行。 |
| 图片 | 嵌入已授权本地图片，保持比例并限制在段落或单元格宽度。独占段落的 Markdown 图片在成功嵌入后显示图注，行内图和表格图片保留替代文本属性。 |
| 引用、代码块、软硬换行、分隔线 | 参考样式或内置正文样式。独立分隔线按项目约定生成分页，代码围栏内的横线与转义按原文处理。 |

沿用已有 Markdown 规范化中已验证的输入，如常见缺失表格分隔行和模型返回的字面换行。由 Markdown 解析结果识别围栏、标题和独立分隔线，保留表格中的 `<br>` 换行。生文本 HTML 交给有限的安全渲染规则，未知扩展保留可读内容。首批验收按现有业务输入确定支持范围。

### 13.2 内建样式与可选参考

Word Service 每次用 `python-docx` 新建空白文档，定义正文、标题、列表段落、代码、引用、图注及表格的默认视觉样式，使用同一套缺省页面尺寸和页边距。调用方可省略参考文件。删除仓库的 `default.docx`，原有命名模板参数继续回落到内建样式，已授权的 DOCX 文件路径或引用仍可覆盖样式。

显式参考 DOCX 以只读方式打开。将命名样式及继承链、样式所需的主题和文档字体默认值应用到空白文档。首张示例表可提供表样式、边框、底色及单元格字体，列数匹配时沿用列宽比例。首节的纸张、方向及页边距等基本页面参数可作为独立版式设置传入。正文、页眉页脚、图片、批注、变量、文档元数据、编号实例及源关系图均留在参考文件。新正文和关系由 Markdown 节点、调用参数及已授权图片建立。

每个 Markdown 有序列表分配独立的 Word 编号实例，并在对应层级显式写入起始值，默认从 `1` 开始。段落引用所属列表实例，同组递增，嵌套列表保持层级和自己的起始值。参考样式中的编号绑定不用于生成列表。

### 13.3 独立验收与入口切换

1. 直接调用服务，分开评测内容正确性、参考样式和性能。内容使用合成的中英文报告、嵌套编号、表格、图片及代码，回读 DOCX 和独立检查 XML。样式用参考样本核对字体、样式继承、基础页面参数及表格底色与边框，并验证输出只携带所需的样式数据。参考文件保持原样。
2. 切换前在同一容器对比原生渲染与原 Pandoc 路径的转换和保存性能。预热后记录短文档、8 表和图片的报告、300 行表格的中位数和 p90。以相同功能样本比较，三档中位数均不回退后切入口。
3. `word_process` 和 `POST /api/word/md-to-docx` 继续支持原字段、参考模板和文件交付。适配层只为实际渲染的图片节点查找附件或下载图片，保留代码围栏、行内代码与其他 Markdown 原文。`file_id` 按当前租户存储解析。远程图片走公网地址校验，每次跳转重新校验，下载缓存按租户隔离。REST 由已有共用文件登记服务返回下载引用。同步文档工作在异步入口线程执行。
4. 镜像使用 `requirements.txt` 中的 Python 依赖运行原生转换，两个入口的生成与下载在无 Pandoc 环境中独立验证。Word → Markdown、PDF 与 DOCX 定位回填各有独立入口和验证用例。
5. 用当前工作区的 [AgentRunner 架构设计](../../system/agent-application-architecture-design.md) 分别生成内建样式版和显式参考版，在 Microsoft Word 正常打开并重新分页。核对四组列表均从 `1` 开始、原生表格及跨页表头、标题和正文。DOCX 回读核对标题、正文、表格、代码块和文内链接。
