---
name: excel-template-workflow
description: >
  使用一个现成 .xlsx 工作簿和本次资料生成新版，沿用模板的工作表、版式和公式。
  也可按数字员工已发布的 Excel 用途生成。适用于固定字段、明细增减和跨工作表公式。
metadata:
  version: "1.0.0"
  author: aid-work-agent
requires_tools:
  - excel_process
  - cp
---

# 按 Excel 模板填充

此流程适用于一个 `.xlsx` 原件或一个已发布模板用途。工作簿读取、填写和校验均使用 `excel_process`。无需运行命令或脚本。

## 选定模板和数据

- 数字员工已配置且与请求匹配的用途，传 `template_key` 和 `data`。字段按已发布的业务契约填写。
- 临时模板选定用户授权的一个原件。当前轮有工作区附件时，把会话给出的工作区 `Full path` 放在 `file_paths` 唯一一项中。跨轮继续时优先用会话文件清单中的 `file_id` 作为 `template_file_id`。调用 `inspect_template=true` 获取指纹、工作表、锚点、公式和明细候选。必要时用 `excel_process` 读取原始区域确认定位。
- 同一模板的填充和检查使用同一附件。用途和附件之间有歧义时，把需要用户决定的候选列在同一次补问中。

## 漏项与映射

- 待填值以本次资料和用户明确确认的约定为准。样例值用于定位。必填值缺失时一次问齐，收到答案后沿用本次原件、坐标和已经收集的值。用户明确允许留白的字段可传 `null`。
- 临时模板把检查返回的 `template_sha256` 放进 `mapping`，并按原件的工作表名及 A1 坐标建立绑定。固定字段使用 `mapping.fields` 与 `data.fields`。在 `field_anchors` 找业务标签最匹配的 `label`，用该条记录的 `anchor`。示例文本也可能出现在候选标签中，例如标签格 A1 指向样例值 B1，B1 的样例值又可能指向旁边的空格 C1。填写或清空原来这项业务值仍应选 B1。业务编号用文本保留前导零，日期传 ISO 日期并选已有日期显示格式的格。合并单元格使用左上角锚点。
- 每块明细各用一个键，填写 `mapping.tables` 和 `data.tables`。区域只包含原件连续样例行。需增减时传 `resize="whole_rows"` 及原坐标的连续 `sample_rows`，表头、合计和备注留在区域外。列绑定为「数据键 → Excel 列字母」，例如 `columns={"item":"A","count":"B","price":"C"}`。未绑定列用 `column_actions={"D":"keep_formula"}`；每列需绑定数据或声明 `keep_formula`、`keep_fixed`、`clear`。数据行示例为 `data.tables.items=[{"item":"示例","count":2,"price":100}]`。简单映射可以省略独立的 `field_contract`。允许零条时传空列表，按业务需求选择 `empty_rows="remove"` 或 `"keep_blank"`。
- 模板里的计算格保留原公式。汇总或备注位移由工具处理。按 `missing_fields` 补齐数据，按明确的坐标诊断修正绑定再试。出现服务无法处理的布局时，指出工作表、坐标和受影响内容。

## 核对和交付

- 确认工具成功生成文件，并核对返回的明细行数。已通过生成校验的文件可直接交付。若显示公式待重算，告知用户打开 Excel 后重算。收到可靠的重算结果后才报告计算值。
- 临时模板成品使用 `cp(source_file_path=返回的成品路径)` 注册下载。已发布用途的成品直接使用工具返回的私有下载卡片，无需再复制。交付成品文件，原件仅用于读取。
