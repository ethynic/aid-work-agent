# PPT 操作参数示例

将示例中的附件路径替换成当前执行中的实际路径。每个示例中的 JSON 都可作为 `ppt_process` 的参数对象。

## 从零制作或沿用品牌

```json
{
  "operation": "generate_vi",
  "output_name": "季度回款复盘",
  "slides": [
    {"role": "cover", "title": "季度回款复盘", "subtitle": "财务与渠道负责人"},
    {
      "role": "stats",
      "title": "到账金额达到预算",
      "lead": "以月末到账台账为准",
      "stats": [{"num": "102%", "label": "回款达成率", "desc": "实际到账 510 万元，预算 500 万元"}]
    },
    {
      "role": "table",
      "title": "核对两条追踪记录",
      "head": ["事项", "负责人", "截止时间"],
      "rows": [["核对应收差异", "财务", "周三"], ["复查异常回款", "渠道经理", "周五"]]
    }
  ]
}
```

如需沿用品牌，在同一请求加 `"template": "当前工作区提供的模板路径.pptx"`。图文页示例为 `{"role":"image_text","title":"华南渠道回款趋稳","image":"当前工作区提供的图.png","lead":"本季度到账趋势，以回款台账为准","points":[{"h":"账期核对","d":"请财务按月末到账口径复核"}]}`。

## 复用模板原页

先提交 `{"operation":"analyze_template","template":"当前工作区提供的模板路径.pptx"}`。分析中的来源页和版式索引从 0 开始。以实际分析结果确认来源页、原文字和占位符。

```json
{
  "operation": "fill_template",
  "template": "当前工作区提供的模板路径.pptx",
  "output_name": "经营复盘",
  "deck_spec": {
    "slides": [
      {"mode": "copy", "template_slide_index": 0, "replacements": {"原有标题": "新标题"}},
      {"mode": "placeholder", "layout_index": 1, "fields": {"0": "行动安排", "1": ["周三复核", "周五交付"]}}
    ]
  }
}
```

需要同时保留原模板页时传 `keep_template_slides: true`。

## 修改已有稿

```json
{
  "operation": "edit",
  "source": "当前工作区提供的原稿路径.pptx",
  "output_name": "复盘修订稿",
  "ops": [
    {"op":"replace_text","find":"周三复核","replace":"周四复核","scope":2},
    {"op":"add_slide","after":2,"page":{
      "role":"bullets","title":"下轮安排","items":[{"h":"确认差异","d":"财务依据台账逐项复核"}]
    }}
  ]
}
```

`replace_text` 使用 `find`、`replace`，`scope` 可为 1 基页码或 `"deck"`。其他操作为 `set_text`、`replace_slide`、`delete_slide`、`move_slide`、`recolor`。先核对 `applied`、`operations`、`partial`，再复制登记成功生成的副本。
