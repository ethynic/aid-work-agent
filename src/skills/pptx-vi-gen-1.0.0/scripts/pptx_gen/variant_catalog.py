# -*- coding: utf-8 -*-
"""Q153/Q163 版式目录：每个 role.variant 的 label / desc / 标签 / 段数区间。

作用有两个：
1. 让大模型**按内容挑版式**——读 desc 就知道该不该选，而不是盲选；
2. 让大模型**按标签快速匹配**——`find_variants(n=5, tags=["图标","并列"])`
   直接返回最合适的几个版式，配合"段数 2–7"的组合需求做自动装配。

契约
----
- VARIANT_CATALOG 的 (role, variant) 键集与 native.ROLE_VARIANTS 完全相等
  （tests/test_q153_pptx_page_layouts.py 强制校验；新增 variant 必须同步补条目）。
- 每个条目字段：id / label / desc / content_hint / n_seg / tags。
  * `n_seg` = (最少段数, 最多段数)，None 表示"不是按段数组织的页"；
  * `tags` 取自 TAG_DIMENSIONS 里的词，跨维度组合，用于检索。
- desc 40–70 字，写成"适合…；不适合…"的判断句。
- catalog_prompt_lines() 输出 prompt 片段（每行 `role.variant：label——desc`）。
"""
from __future__ import annotations

from .native import ROLE_VARIANTS

# 标签维度：每个维度内的词互斥，跨维度可叠加。写进 prompt 时按此顺序展示，
# 大模型读到"段数/元素/结构/密度/用途"就知道该从哪个角度描述内容。
TAG_DIMENSIONS = {
    "段数": ("2段", "3段", "4段", "5段", "6段", "7段"),
    "元素": ("图标", "图片", "数字", "序号", "箭头", "表格", "勾叉"),
    "结构": ("并列", "递进", "层级", "对照", "序列", "循环", "转化"),
    "密度": ("轻量", "中密", "高密"),
    "用途": ("能力清单", "方案模块", "问题对策", "数据总览", "阶段规划",
             "流程步骤", "风险提示", "客户分层", "案例集", "结论宣告"),
}

VARIANT_CATALOG = {
    "bullets": [
        {"id": "bullets.stack", "label": "纵向要点列表",
         "desc": "适合按主次顺序陈述的要点，每条有标题加一句说明、强调推进逻辑；不适合多条并列无序或需要视觉冲击的内容。",
         "content_hint": "并列要点/优先级陈述",
         "n_seg": (2, 6),
         "tags": ["3段", "4段", "序号", "并列", "中密", "能力清单"]},
        {"id": "bullets.cards", "label": "卡片网格",
         "desc": "适合 2~4 个地位平等的模块并行展开，如方案模块、能力清单、原因归纳；不适合有先后顺序的步骤或单一主线叙述。",
         "content_hint": "并列模块/能力清单",
         "n_seg": (2, 4),
         "tags": ["2段", "3段", "4段", "序号", "并列", "中密", "方案模块"]},
        {"id": "bullets.image_text", "label": "单图加要点",
         "desc": "适合用一个示意画面承载抽象概念（如平台全景、场景缩影），旁列要点解释；不适合纯文字罗列或数据密集内容。",
         "content_hint": "概念示意/场景配图",
         "n_seg": (1, 4),
         "tags": ["图片", "并列", "中密", "方案模块"]},
        {"id": "bullets.image_grid", "label": "多图网格",
         "desc": "适合多场景、多产品、多案例并列展示且各配一句说明；不适合单主题深讲或步骤依赖强的内容。",
         "content_hint": "多案例/多场景并列",
         "n_seg": (2, 4),
         "tags": ["图片", "并列", "中密", "案例集"]},
        {"id": "bullets.icon_grid", "label": "图标网格",
         "desc": "适合以编号图标位突显每条要点的能力项或特征点，视觉轻量、逐格阅读；不适合长段落论述或数据对比内容。",
         "content_hint": "特征点/能力项逐格",
         "n_seg": (2, 4),
         "tags": ["2段", "3段", "4段", "图标", "序号", "并列", "轻量", "能力清单"]},
        {"id": "bullets.pyramid", "label": "金字塔层级",
         "desc": "适合按重要性从宽到窄递进的要点，如战略分层、优先级排序、由总到分展开；不适合并列平权或多维对比内容。",
         "content_hint": "重要性分层/由总到分",
         "n_seg": (2, 4),
         "tags": ["递进", "层级", "中密", "阶段规划"]},
        {"id": "bullets.icon_rows", "label": "图标横条行",
         "desc": "适合 2~7 条能力或客户类型逐行展开，左侧圆形图标定调、标题与说明同排，读起来像目录清单；不适合需要视觉冲击的少条目页。",
         "content_hint": "能力清单/客户分层",
         "n_seg": (2, 7),
         "tags": ["2段", "3段", "4段", "5段", "6段", "7段", "图标", "并列",
                  "中密", "能力清单", "客户分层"]},
        {"id": "bullets.icon_cols", "label": "图标纵列",
         "desc": "适合 3~5 个并列角色或模块，图标在上、标题与说明居中在下，版面透气；不适合说明很长或条目多于五个的内容。",
         "content_hint": "并列角色/模块纵列",
         "n_seg": (3, 5),
         "tags": ["3段", "4段", "5段", "图标", "并列", "轻量", "能力清单"]},
        {"id": "bullets.icon_tiles", "label": "图标方格",
         "desc": "适合 2~7 个地位平等的模块配图标并列，列数随段数自动取 2/3/4 列，网格均匀；不适合有先后顺序或需要强对比的内容。",
         "content_hint": "并列模块/能力清单",
         "n_seg": (2, 7),
         "tags": ["2段", "3段", "4段", "5段", "6段", "7段", "图标", "并列",
                  "中密", "方案模块", "能力清单"]},
        {"id": "bullets.tiles", "label": "编号方格",
         "desc": "适合 2~7 条短要点按编号铺成方格，无卡片边框、靠序号与细分隔线分栏，密度可控；不适合需要图标语义或长段落的内容。",
         "content_hint": "编号要点/步骤清单",
         "n_seg": (2, 7),
         "tags": ["2段", "3段", "4段", "5段", "6段", "7段", "序号", "并列",
                  "轻量", "流程步骤", "问题对策"]},
        {"id": "bullets.ladder", "label": "阶梯递进",
         "desc": "适合 3~5 级逐级抬升的能力成熟度或阶段目标，柱高递增、柱顶配图标；不适合平权并列或没有递进语义的内容。",
         "content_hint": "能力成熟度/阶段递进",
         "n_seg": (3, 5),
         "tags": ["3段", "4段", "5段", "图标", "递进", "中密", "阶段规划"]},
        {"id": "bullets.hex6", "label": "蜂窝六格",
         "desc": "适合恰好 6 个能力域或模块的等权并列，六边形蜂窝排布、图标加短标题；不适合 5 个以下或说明很长的内容。",
         "content_hint": "六大能力域/六模块",
         "n_seg": (6, 6),
         "tags": ["6段", "图标", "并列", "中密", "能力清单"]},
    ],
    "stats": [
        {"id": "stats.cards", "label": "指标卡网格",
         "desc": "适合 3~4 个并列关键指标各配说明，视觉均衡、便于逐项解读；不适合单一核心指标或指标间有强弱主次的内容。",
         "content_hint": "并列指标/评估维度",
         "n_seg": (2, 4),
         "tags": ["3段", "4段", "数字", "并列", "中密", "数据总览"]},
        {"id": "stats.compare", "label": "横向对比条",
         "desc": "适合指标间强弱对比或达标差异，条形长度直观传达高低；不适合无对比语义的独立数值罗列。",
         "content_hint": "指标强弱对比/差距",
         "n_seg": (2, 6),
         "tags": ["数字", "对照", "轻量", "数据总览"]},
        {"id": "stats.hero_number", "label": "大数字高亮",
         "desc": "适合一个核心数字主导整页（如总收益、覆盖率），其余指标弱化为副行佐证；不适合多指标平权罗列的内容。",
         "content_hint": "单一核心指标/成果宣告",
         "n_seg": (1, 4),
         "tags": ["数字", "高密", "结论宣告"]},
        {"id": "stats.dashboard", "label": "KPI 仪表盘",
         "desc": "适合 2×2 运营看板式多指标总览，每格含迷你趋势条、传达持续监测感；不适合叙事型或单一指标内容。",
         "content_hint": "多指标总览/运营看板",
         "n_seg": (3, 4),
         "tags": ["4段", "数字", "并列", "中密", "数据总览"]},
        {"id": "stats.icon_cards", "label": "图标指标卡",
         "desc": "适合 3~4 个核心指标各配图标与一句解读，图标先行、数字主导；不适合指标数超过四个或需要趋势线的内容。",
         "content_hint": "核心指标/经营成果",
         "n_seg": (2, 4),
         "tags": ["3段", "4段", "图标", "数字", "并列", "中密", "数据总览"]},
        {"id": "stats.strip", "label": "指标横带",
         "desc": "适合 4~6 个同口径指标并排比较，一条横向面板内以竖线分格、数字主导；不适合需要逐条长解读的指标。",
         "content_hint": "同口径多指标对比",
         "n_seg": (3, 6),
         "tags": ["4段", "5段", "6段", "数字", "并列", "轻量", "数据总览"]},
    ],
    "twocol": [
        {"id": "twocol.cards", "label": "双栏对照卡",
         "desc": "适合两组对称内容的逐项对照，如现状与目标、甲方与乙方、问题与对策；不适合单方面陈述或三方以上内容。",
         "content_hint": "两方对照/现状目标",
         "n_seg": (2, 2),
         "tags": ["2段", "对照", "中密", "问题对策"]},
        {"id": "twocol.stack", "label": "上下横带分栏",
         "desc": "适合把两组对照内容横向铺开成上下两条整宽带，条目多且每条较短时阅读效率高；不适合长句论述内容。",
         "content_hint": "两组对照/短条目铺开",
         "n_seg": (2, 2),
         "tags": ["2段", "对照", "轻量", "问题对策"]},
        {"id": "twocol.versus", "label": "VS 对峙",
         "desc": "适合立场鲜明的两方对决式表达，如新旧方案、竞品与己方、两种路线优劣，中缝 VS 徽标强化冲突感；不适合中性并列内容。",
         "content_hint": "新旧对比/竞品对决",
         "n_seg": (2, 2),
         "tags": ["2段", "对照", "中密", "问题对策"]},
    ],
    "image_text": [
        {"id": "image_text.side", "label": "图文左右分栏",
         "desc": "适合一图一主题配要点解读的标准图文页，图占约一半、文图均衡；不适合多图并列或图仅为背景装饰的内容。",
         "content_hint": "单图配解读/标准图文",
         "n_seg": (1, 4),
         "tags": ["图片", "并列", "中密", "方案模块"]},
        {"id": "image_text.overlay", "label": "覆盖式图文",
         "desc": "适合大图承担情绪与氛围、右侧面板承载精炼观点的叙事页；不适合信息密集或需要精确数据的内容。",
         "content_hint": "氛围大图/精炼观点",
         "n_seg": (1, 4),
         "tags": ["图片", "并列", "中密", "结论宣告"]},
        {"id": "image_text.split_2_1", "label": "杂志式不对称分栏",
         "desc": "适合图片为绝对主角（约三分之二版面）、文字做旁注解读的杂志排版页；不适合文为主图为辅的内容。",
         "content_hint": "图片主导/旁注解读",
         "n_seg": (1, 3),
         "tags": ["图片", "轻量", "案例集"]},
    ],
    "image_grid": [
        {"id": "image_grid.grid", "label": "等分图集网格",
         "desc": "适合 2~4 张地位平等的图片整齐排列、各配短说明，如产品系列、成果集锦；不适合有主次之分的图片组合。",
         "content_hint": "多图并列/成果集锦",
         "n_seg": (2, 4),
         "tags": ["图片", "并列", "中密", "案例集"]},
        {"id": "image_grid.mosaic", "label": "大小图马赛克",
         "desc": "适合一张主图突出重点、其余小图补充细节的图片组合，主次分明；不适合完全平权的多图内容。",
         "content_hint": "主图带辅图/主次分明",
         "n_seg": (3, 3),
         "tags": ["3段", "图片", "并列", "中密", "案例集"]},
        {"id": "image_grid.film_strip", "label": "胶带条三联图",
         "desc": "适合横向三格连排的叙事序列（时间推进、流程掠影、场景横览），胶带压边带轻艺术感；不适合超过三图或强数据内容。",
         "content_hint": "三格连排/场景序列",
         "n_seg": (3, 3),
         "tags": ["3段", "图片", "序列", "轻量", "案例集"]},
    ],
    "timeline": [
        {"id": "timeline.axis", "label": "横向时间轴",
         "desc": "适合按时间顺序推进的里程碑，节点等距、强调先后顺序与周期感；不适合无时间语义的阶段并行内容。",
         "content_hint": "时间顺序/里程碑推进",
         "n_seg": (3, 5),
         "tags": ["序列", "中密", "阶段规划"]},
        {"id": "timeline.cards", "label": "阶段卡片",
         "desc": "适合各阶段信息量大、需要独立卡片承载描述的规划页，弱化轴线、强化阶段内容；不适合强调时间流速的内容。",
         "content_hint": "阶段详述/规划拆解",
         "n_seg": (3, 4),
         "tags": ["序列", "中密", "阶段规划"]},
        {"id": "timeline.roadmap", "label": "四象限路线图",
         "desc": "适合 NOW/NEXT/LATER/VISION 式由近及远的路线规划，四象限表达近期到远期的投入节奏；不适合纯回溯性时间线。",
         "content_hint": "近远期路线/节奏规划",
         "n_seg": (4, 4),
         "tags": ["4段", "序列", "中密", "阶段规划"]},
        {"id": "timeline.dense", "label": "密集里程碑",
         "desc": "适合 5~7 个等距节点的紧凑时间轴，时间在上、标题与说明在下、节点向下引细轨；不适合每段要长文展开的内容。",
         "content_hint": "多节点/紧凑里程碑",
         "n_seg": (4, 7),
         "tags": ["5段", "6段", "7段", "序列", "轻量", "阶段规划"]},
    ],
    "process": [
        {"id": "process.cards", "label": "步骤卡加箭头",
         "desc": "适合 3~4 步线性流程，每步独立卡片加箭头衔接、强调单向推进；不适合有分支回环或并行节点的流程。",
         "content_hint": "线性步骤/单向推进",
         "n_seg": (2, 4),
         "tags": ["3段", "4段", "箭头", "序列", "中密", "流程步骤"]},
        {"id": "process.rail", "label": "纵向轨道",
         "desc": "适合步骤说明较长、需要整宽横向空间逐条展开的流程页，左侧轨道承序号；不适合步骤数多于五步的流程。",
         "content_hint": "长描述步骤/纵向展开",
         "n_seg": (3, 5),
         "tags": ["3段", "4段", "5段", "序号", "序列", "中密", "流程步骤"]},
        {"id": "process.funnel", "label": "漏斗转化",
         "desc": "适合层层转化、逐级收窄的流程，每步有数量递减含义并标注转化率位；不适合并列关系或无递减语义的内容。",
         "content_hint": "层层转化/数量递减",
         "n_seg": (3, 5),
         "tags": ["转化", "中密", "数据总览"]},
        {"id": "process.loop", "label": "环形循环",
         "desc": "适合闭环迭代类流程，如复盘改进环、运营飞轮、持续优化回路，中心枢纽强调循环驱动；不适合有明确起止的单向流程。",
         "content_hint": "闭环迭代/循环回路",
         "n_seg": (3, 6),
         "tags": ["循环", "中密", "流程步骤"]},
        {"id": "process.chevron", "label": "箭头链",
         "desc": "适合 3~6 段阶段推进，箭头首尾咬合成一条链、说明落在链下，推进感最强；不适合回环流程或每段要长文解释的内容。",
         "content_hint": "阶段推进/链路咬合",
         "n_seg": (3, 6),
         "tags": ["3段", "4段", "5段", "6段", "箭头", "序列", "中密", "流程步骤"]},
        {"id": "process.grid", "label": "步骤网格",
         "desc": "适合 4~6 步可并行推进的步骤，3 列网格加卡间箭头、编号清晰；不适合必须严格串行或有分支判断的流程。",
         "content_hint": "并行步骤/多步拆解",
         "n_seg": (4, 6),
         "tags": ["4段", "5段", "6段", "箭头", "序号", "并列", "中密", "流程步骤"]},
    ],
    "quote": [
        {"id": "quote.callout", "label": "引言加侧标注",
         "desc": "适合金句配右侧注释面板的页式，引言传达主张、标注补充解读与出处语境；不适合纯口号或无解读价值的内容。",
         "content_hint": "主张金句/补充解读",
         "n_seg": (1, 1),
         "tags": ["轻量", "结论宣告"]},
        {"id": "quote.banner", "label": "满版横幅大字",
         "desc": "适合一句宣言式口号整版强调，超大居中文字制造仪式感与冲击力；不适合长句引言或需要补充信息的内容。",
         "content_hint": "宣言口号/整版强调",
         "n_seg": (1, 1),
         "tags": ["高密", "结论宣告"]},
        {"id": "quote.sidebar", "label": "侧栏引言",
         "desc": "适合左侧竖色栏定调、右侧正文铺陈引言与背景的编辑部风格页；不适合强数据或流程类内容。",
         "content_hint": "编辑部风格/引言铺陈",
         "n_seg": (1, 1),
         "tags": ["轻量", "结论宣告"]},
    ],
    "table": [
        {"id": "table.zebra", "label": "斑马纹数据表",
         "desc": "适合行列规整的数据明细，整行交替底色便于逐行扫读、首列加重突出主体；不适合需要勾叉判定的特征对照。",
         "content_hint": "数据明细/逐行扫读",
         "n_seg": None,
         "tags": ["表格", "高密", "数据总览"]},
        {"id": "table.matrix", "label": "勾叉特征矩阵",
         "desc": "适合方案能力特征对照，单元格以勾叉徽标传达有/无，一眼看清差异；不适合数值型数据或长文本说明。",
         "content_hint": "特征有无对照/方案差异",
         "n_seg": None,
         "tags": ["表格", "勾叉", "对照", "中密", "方案模块"]},
        {"id": "table.ledger", "label": "台账行式清单",
         "desc": "适合逐条登记式的台账、责任清单，行序徽标强调条目独立性、弱化列头；不适合多维数值对比内容。",
         "content_hint": "台账清单/逐条登记",
         "n_seg": None,
         "tags": ["表格", "序号", "并列", "高密", "风险提示"]},
    ],
}

# 反向索引：标签 → 版式 id 列表（检索与 prompt 提示都用它）
TAG_INDEX = {}
for _role, _entries in VARIANT_CATALOG.items():
    for _e in _entries:
        for _t in _e["tags"]:
            TAG_INDEX.setdefault(_t, []).append(_e["id"])

# 同义词归一：调用方常用词与目录标签并不逐字一致（"编号" vs "序号"、
# "阶梯" vs "递进"），不做归一会直接检索打空。键为口语词，值为目录标签。
TAG_ALIASES = {
    "编号": "序号", "标号": "序号", "编号方格": "序号", "数字序号": "序号",
    "图标式": "图标", "配图标": "图标", "带图标": "图标",
    "平铺": "并列", "网格": "并列", "栅格": "并列", "横排": "并列",
    "纵列": "并列", "并排": "并列", "等分": "并列",
    "阶梯": "递进", "递增": "递进", "上升": "递进", "升级": "递进",
    "层次": "层级", "金字塔": "层级", "漏斗": "转化",
    "对比": "对照", "比较": "对照", "差异": "对照",
    "时间线": "序列", "时间轴": "序列", "先后": "序列", "路线": "序列",
    "闭环": "循环", "环形": "循环", "轮转": "循环",
    "稀疏": "轻量", "简洁": "轻量", "留白": "轻量",
    "密集": "中密", "紧凑": "中密", "高密度": "高密", "信息量大": "高密",
    "步骤": "流程步骤", "流程": "流程步骤", "链路": "流程步骤",
    "里程碑": "阶段规划", "阶段": "阶段规划", "规划": "阶段规划",
    "能力": "能力清单", "清单": "能力清单", "服务项": "能力清单",
    "模块": "方案模块", "方案": "方案模块",
    "问题": "问题对策", "对策": "问题对策", "痛点": "问题对策",
    "数据": "数据总览", "指标": "数据总览", "kpi": "数据总览",
    "kpi 仪表盘": "数据总览",
    "风险": "风险提示", "警示": "风险提示", "注意": "风险提示",
    "分层": "客户分层", "客群": "客户分层", "人群": "客户分层",
    "案例": "案例集", "样例": "案例集",
    "结论": "结论宣告", "金句": "结论宣告", "主张": "结论宣告",
    "箭头链": "箭头", "箭头块": "箭头",
    "勾选": "勾叉", "对错": "勾叉", "yes/no": "勾叉",
}


def normalize_tag(t):
    """把口语标签归一为目录标签；无法归一的原样返回。"""
    s = str(t or "").strip()
    return TAG_ALIASES.get(s, TAG_ALIASES.get(s.lower(), s))



def catalog_prompt_lines() -> list[str]:
    """把目录压缩成 prompt 片段：每行 `role.variant：label——desc`。"""
    lines = []
    for role, entries in VARIANT_CATALOG.items():
        for entry in entries:
            lines.append("%s：%s——%s" % (entry["id"], entry["label"],
                                        entry["desc"]))
    return lines


def tags_prompt_lines() -> list[str]:
    """带标签与段数的紧凑目录，一行一个版式：`id｜段数2-7｜标签…｜label`。"""
    lines = []
    for role, entries in VARIANT_CATALOG.items():
        for entry in entries:
            seg = entry.get("n_seg")
            seg_txt = "段数%d-%d" % seg if seg else "非段数页"
            lines.append("%s｜%s｜%s｜%s" % (entry["id"], seg_txt,
                                            "、".join(entry["tags"]),
                                            entry["label"]))
    return lines


def _entry(vid):
    for entries in VARIANT_CATALOG.values():
        for e in entries:
            if e["id"] == vid:
                return e
    return None


def find_variants(n=None, tags=None, role=None, icon=None, limit=None):
    """按"段数 + 标签"检索最合适的版式。

    n     : 该页实际段数（2~7）；命中 n_seg 区间才参与排序（仍可返回区间外
            的版式，只是排在后面，方便极端段数时降级）。
    tags  : 期望标签列表，命中越多越靠前。
    role  : 限定角色（bullets/stats/process/...），None 表示全量。
    icon  : True 只返回带图标的版式，False 排除带图标的版式。
    limit : 返回条数上限。

    返回 list[dict]，每项在目录条目基础上多两个字段：
        score（越大越合适）、reason（命中说明，便于大模型解释选择）。
    """
    want = [normalize_tag(t) for t in (tags or []) if str(t).strip()]
    out = []
    for r, entries in VARIANT_CATALOG.items():
        if role and r != role:
            continue
        for e in entries:
            has_icon = "图标" in e["tags"]
            if icon is True and not has_icon:
                continue
            if icon is False and has_icon:
                continue
            score = 0.0
            reason = []
            hit = [t for t in want if t in e["tags"]]
            if hit:
                # 标签稀有度加权：一个标签被越多版式共享，区分度越低。
                # "序号"出现在 4 个版式里，"流程步骤"只出现在 1 个——按 idf
                # 加权后，专属标签才能把最贴合的版式顶上来（否则同分并列，
                # 只能靠目录顺序，用户按"编号"检索会拿到 cards 而不是 tiles）。
                score += sum(2.0 + 3.0 / max(1, len(TAG_INDEX.get(t, [t])))
                             for t in hit)
                reason.append("命中标签 " + "、".join(hit))
            # 查询词直接出现在版式名称/描述里 → 强信号（"编号"→"编号方格"、
            # "看板"→"运营看板式多指标总览"）。共享标签只能说明"也沾边"，
            # 名称/描述命中才说明"就是这个"。
            _txt = str(e.get("label", "")) + str(e.get("desc", ""))
            _name_hit = [t for t in want if t and t in _txt]
            if _name_hit:
                score += 2.5 * len(_name_hit)
                reason.append("名称/描述含 " + "、".join(_name_hit))
            if want and not hit:
                score -= 2.0
            seg = e.get("n_seg")
            if n is not None and seg:
                lo, hi = seg
                if lo <= n <= hi:
                    score += 4.0
                    reason.append("段数 %d 落在 %d-%d" % (n, lo, hi))
                else:
                    dist = lo - n if n < lo else n - hi
                    score -= 1.5 * dist
                    reason.append("段数 %d 超出 %d-%d" % (n, lo, hi))
            elif n is not None and not seg:
                score -= 1.0
            out.append(dict(e, score=round(score, 2),
                            reason="；".join(reason) or "无标签约束"))
    out.sort(key=lambda x: (-x["score"], x["id"]))
    return out[:limit] if limit else out


def recommend_for(role, n_items=None, tags=None, icon=None, limit=3):
    """给一页内容推荐版式：返回 [(variant 名, label, reason), ...]。"""
    hits = find_variants(n=n_items, tags=tags, role=role, icon=icon,
                         limit=limit)
    res = []
    for h in hits:
        res.append((h["id"].split(".", 1)[1], h["label"], h["reason"]))
    return res
