# -*- coding: utf-8 -*-
"""Q163 矢量图标库：纯图元绘制的线性图标（原生 + 预览双后端）。

设计约束
--------
- 坐标系统一 0–100（左上原点，y 向下），线宽用"网格单位"给出（默认 5.2），
  落到页面上的实际线宽 = weight * size / 100 * 0.5 pt（1920px = 960pt）。
- **只描边/填色，不依赖任何外部字体、图片或网络**：同一份 ops 由
  native（python-pptx）与 preview（Pillow）两个后端分别解释，保证原生
  deck 与 QA 预览的图形逐点一致。
- 颜色一律由调用方传入（跟随四类语义色里的分割线/强调色），图标本身
  不含任何色值字面量。

对外 API
--------
    resolve_icon(name)                -> 规范图标名或 None（支持中文别名）
    pick_icon(text, seed=0)           -> 按关键词确定性选图标（无命中走哈希轮转）
    draw_icon(slide, name, x, y, size, color, alpha=100, weight=5.2)
    icon_badge(slide, name, cx, cy, r, pal, ...)     # 圆形底牌 + 图标
    draw_icon_pil(draw, name, x, y, size, color, alpha=255, weight=5.2)
    icon_badge_pil(canvas, name, cx, cy, r, pal, ...)

ops 语法（全部坐标在 0–100 网格内）
----------------------------------
    ("line",   x1, y1, x2, y2)        直线
    ("pl",     [(x, y), ...])         折线（不闭合，描边）
    ("plc",    [(x, y), ...])         折线（闭合，描边）
    ("poly",   [(x, y), ...])         多边形（实心填充）
    ("rect",   x, y, w, h, r)         圆角矩形（描边，r=0 直角）
    ("frect",  x, y, w, h, r)         圆角矩形（填充）
    ("circle", cx, cy, r)             圆（描边）
    ("fcircle", cx, cy, r)            圆（填充）
    ("ellipse", cx, cy, rx, ry)       椭圆（描边）
    ("arc",    cx, cy, r, a0, a1)     圆弧（描边，角度制，0°=右，顺时针为正）
"""
from __future__ import annotations

import math

# 0–100 网格里的默认线宽
DEFAULT_WEIGHT = 5.2

ICONS = {
    # ---------------------------------------------------------- 数据与洞察
    "chart": [                       # 增长折线
        ("line", 14, 12, 14, 84),
        ("line", 14, 84, 88, 84),
        ("pl", [(24, 66), (42, 48), (58, 60), (84, 26)]),
        ("line", 73, 26, 84, 26),
        ("line", 84, 26, 84, 37),
    ],
    "bars": [                        # 柱状图
        ("line", 12, 86, 88, 86),
        ("frect", 22, 52, 16, 30, 4),
        ("frect", 44, 38, 16, 44, 4),
        ("frect", 66, 24, 16, 58, 4),
    ],
    "pie": [                         # 饼图
        ("circle", 50, 50, 34),
        ("line", 50, 50, 84, 50),
        ("line", 50, 50, 62, 19),
        ("line", 50, 50, 24, 74),
    ],
    "target": [                      # 靶心
        ("circle", 50, 50, 34),
        ("circle", 50, 50, 20),
        ("fcircle", 50, 50, 7),
    ],
    "search": [                      # 检索
        ("circle", 44, 44, 26),
        ("line", 63, 63, 86, 86),
    ],
    "eye": [                         # 洞察/监测
        ("plc", [(10, 50), (30, 26), (70, 26), (90, 50), (70, 74), (30, 74)]),
        ("fcircle", 50, 50, 12),
    ],
    "layers": [                      # 分层/底座
        ("plc", [(50, 10), (88, 30), (50, 50), (12, 30)]),
        ("pl", [(12, 47), (50, 67), (88, 47)]),
        ("pl", [(12, 64), (50, 84), (88, 64)]),
    ],
    "network": [                     # 生态/连接
        ("line", 50, 50, 20, 20),
        ("line", 50, 50, 80, 20),
        ("line", 50, 50, 20, 80),
        ("line", 50, 50, 80, 80),
        ("fcircle", 50, 50, 10),
        ("fcircle", 19, 19, 8),
        ("fcircle", 81, 19, 8),
        ("fcircle", 19, 81, 8),
        ("fcircle", 81, 81, 8),
    ],
    "flow": [                        # 流程/链路
        ("rect", 8, 30, 34, 40, 7),
        ("rect", 58, 30, 34, 40, 7),
        ("line", 43, 50, 57, 50),
        ("line", 50, 43, 57, 50),
        ("line", 50, 57, 57, 50),
    ],
    # ---------------------------------------------------------- 安全与合规
    "shield": [                      # 安全/防护
        ("plc", [(50, 10), (82, 24), (82, 50), (50, 88), (18, 50), (18, 24)]),
        ("pl", [(34, 48), (46, 60), (68, 34)]),
    ],
    "lock": [                        # 加密/私有
        ("rect", 24, 46, 52, 40, 8),
        ("arc", 50, 46, 17, 180, 360),
        ("line", 33, 46, 33, 40),
        ("line", 67, 46, 67, 40),
        ("fcircle", 50, 64, 5),
    ],
    "key": [                         # 关键/准入
        ("circle", 30, 50, 16),
        ("line", 46, 50, 88, 50),
        ("line", 76, 50, 76, 64),
        ("line", 86, 50, 86, 60),
    ],
    "check": [                       # 合规/通过
        ("circle", 50, 50, 34),
        ("pl", [(32, 51), (45, 65), (70, 36)]),
    ],
    "scale": [                       # 平衡/权衡
        ("line", 50, 14, 50, 82),
        ("line", 18, 26, 82, 26),
        ("line", 30, 84, 70, 84),
        ("pl", [(18, 26), (8, 52), (28, 52)]),
        ("pl", [(82, 26), (72, 52), (92, 52)]),
    ],
    "warn": [                        # 风险/预警
        ("plc", [(50, 12), (88, 84), (12, 84)]),
        ("line", 50, 40, 50, 64),
        ("fcircle", 50, 74, 4),
    ],
    # ---------------------------------------------------------- 增长与成就
    "rocket": [                      # 启动/加速
        ("plc", [(50, 6), (68, 32), (68, 62), (32, 62), (32, 32)]),
        ("fcircle", 50, 32, 8),
        ("line", 32, 58, 20, 76),
        ("line", 68, 58, 80, 76),
        ("line", 44, 68, 50, 86),
        ("line", 56, 68, 50, 86),
    ],
    "star": [                        # 亮点/星级
        ("poly", [(50, 12), (60, 39), (89, 41), (66, 60), (73, 88),
                  (50, 72), (27, 88), (34, 60), (11, 41), (40, 39)]),
    ],
    "spark": [                       # 突破/赋能
        ("poly", [(50, 8), (57, 43), (92, 50), (57, 57), (50, 92),
                  (43, 57), (8, 50), (43, 43)]),
    ],
    "award": [                       # 荣誉/资质
        ("circle", 50, 36, 22),
        ("pl", [(37, 56), (30, 90), (50, 79), (70, 90), (63, 56)]),
    ],
    "flag": [                        # 里程碑/达成
        ("line", 26, 12, 26, 88),
        ("plc", [(26, 16), (74, 16), (62, 32), (74, 48), (26, 48)]),
    ],
    "compass": [                     # 方向/战略
        ("circle", 50, 50, 34),
        ("poly", [(50, 18), (58, 50), (50, 82), (42, 50)]),
        ("fcircle", 50, 50, 4),
    ],
    # ---------------------------------------------------------- 人与组织
    "users": [                       # 团队/组织
        ("fcircle", 34, 32, 12),
        ("rect", 14, 52, 40, 32, 16),
        ("fcircle", 68, 36, 10),
        ("rect", 52, 56, 32, 28, 14),
    ],
    "user": [                        # 客户/个人
        ("fcircle", 50, 32, 14),
        ("rect", 22, 54, 56, 34, 17),
    ],
    "briefcase": [                   # 业务/项目
        ("rect", 12, 30, 76, 54, 8),
        ("pl", [(36, 30), (36, 18), (64, 18), (64, 30)]),
        ("line", 12, 50, 88, 50),
    ],
    "headset": [                     # 服务/客服
        ("arc", 50, 48, 30, 180, 360),
        ("rect", 12, 44, 14, 26, 6),
        ("rect", 74, 44, 14, 26, 6),
        ("arc", 50, 70, 18, 0, 90),
    ],
    # ---------------------------------------------------------- 技术底座
    "chip": [                        # 算法/算力
        ("rect", 26, 26, 48, 48, 8),
        ("rect", 40, 40, 20, 20, 4),
        ("line", 38, 26, 38, 14),
        ("line", 50, 26, 50, 14),
        ("line", 62, 26, 62, 14),
        ("line", 38, 74, 38, 86),
        ("line", 50, 74, 50, 86),
        ("line", 62, 74, 62, 86),
        ("line", 26, 38, 14, 38),
        ("line", 26, 50, 14, 50),
        ("line", 26, 62, 14, 62),
        ("line", 74, 38, 86, 38),
        ("line", 74, 50, 86, 50),
        ("line", 74, 62, 86, 62),
    ],
    "code": [                        # 研发/开发
        ("pl", [(36, 30), (16, 50), (36, 70)]),
        ("pl", [(64, 30), (84, 50), (64, 70)]),
        ("line", 56, 24, 44, 76),
    ],
    "server": [                      # 系统/机房
        ("rect", 18, 14, 64, 28, 6),
        ("rect", 18, 58, 64, 28, 6),
        ("fcircle", 32, 28, 4),
        ("fcircle", 32, 72, 4),
        ("line", 46, 28, 70, 28),
        ("line", 46, 72, 70, 72),
    ],
    "database": [                    # 数据/中台
        ("ellipse", 50, 24, 30, 10),
        ("line", 20, 24, 20, 76),
        ("line", 80, 24, 80, 76),
        ("arc", 50, 76, 30, 0, 180),
        ("ellipse", 50, 50, 30, 10),
    ],
    "cloud": [                       # 云/平台
        ("plc", [(22, 74), (22, 58), (30, 50), (44, 48), (52, 34),
                 (68, 30), (80, 40), (86, 54), (84, 74)]),
        ("line", 22, 74, 84, 74),
    ],
    "globe": [                       # 全球/海外
        ("circle", 50, 50, 32),
        ("ellipse", 50, 50, 13, 32),
        ("ellipse", 50, 50, 32, 11),
    ],
    "wifi": [                        # 在线/实时
        ("arc", 50, 74, 40, 200, 340),
        ("arc", 50, 74, 26, 205, 335),
        ("fcircle", 50, 74, 7),
    ],
    "gear": [                        # 运营/机制
        ("circle", 50, 50, 28),
        ("circle", 50, 50, 12),
        ("line", 50, 12, 50, 22),
        ("line", 50, 78, 50, 88),
        ("line", 12, 50, 22, 50),
        ("line", 78, 50, 88, 50),
        ("line", 23, 23, 30, 30),
        ("line", 70, 70, 77, 77),
        ("line", 77, 23, 70, 30),
        ("line", 30, 70, 23, 77),
    ],
    "refresh": [                     # 迭代/复盘（双箭头循环）
        ("pl", [(20, 36), (74, 36)]),
        ("pl", [(66, 27), (75, 36), (66, 45)]),
        ("pl", [(80, 64), (26, 64)]),
        ("pl", [(34, 55), (25, 64), (34, 73)]),
    ],
    "grid": [                        # 矩阵/模块
        ("rect", 14, 14, 32, 32, 4),
        ("rect", 54, 14, 32, 32, 4),
        ("rect", 14, 54, 32, 32, 4),
        ("rect", 54, 54, 32, 32, 4),
    ],
    # ---------------------------------------------------------- 商业与金融
    "wallet": [                      # 成本/预算
        ("rect", 12, 26, 76, 56, 10),
        ("pl", [(12, 46), (88, 46)]),
        ("fcircle", 74, 64, 5),
    ],
    "coin": [                        # 收益/价值
        ("circle", 50, 50, 34),
        ("pl", [(38, 34), (50, 50), (62, 34)]),
        ("line", 50, 50, 50, 72),
        ("line", 39, 56, 61, 56),
        ("line", 39, 65, 61, 65),
    ],
    "bank": [                        # 金融/结算
        ("plc", [(12, 38), (50, 14), (88, 38)]),
        ("line", 12, 38, 88, 38),
        ("line", 26, 46, 26, 78),
        ("line", 50, 46, 50, 78),
        ("line", 74, 46, 74, 78),
        ("line", 12, 86, 88, 86),
    ],
    "cart": [                        # 交易/订单
        ("pl", [(10, 18), (26, 18), (40, 66), (78, 66)]),
        ("line", 30, 40, 76, 40),
        ("fcircle", 44, 82, 6),
        ("fcircle", 74, 82, 6),
    ],
    "tag": [                         # 权益/标签
        ("plc", [(14, 14), (52, 14), (86, 48), (48, 86), (14, 52)]),
        ("fcircle", 34, 34, 6),
    ],
    "truck": [                       # 物流/履约
        ("rect", 10, 30, 42, 34, 4),
        ("plc", [(54, 44), (72, 44), (86, 58), (86, 64), (54, 64)]),
        ("fcircle", 28, 74, 7),
        ("fcircle", 70, 74, 7),
    ],
    "building": [                    # 园区/门店
        ("rect", 20, 18, 34, 68, 4),
        ("rect", 58, 40, 26, 46, 4),
        ("frect", 28, 28, 8, 8, 1),
        ("frect", 42, 28, 8, 8, 1),
        ("frect", 28, 44, 8, 8, 1),
        ("frect", 42, 44, 8, 8, 1),
    ],
    "pin": [                         # 区域/落地
        ("plc", [(50, 88), (28, 54), (26, 40), (34, 25), (50, 19),
                 (66, 25), (74, 40), (72, 54)]),
        ("fcircle", 50, 40, 8),
    ],
    # ---------------------------------------------------------- 内容与服务
    "doc": [                         # 方案/报告
        ("plc", [(26, 10), (62, 10), (78, 26), (78, 88), (26, 88)]),
        ("pl", [(62, 10), (62, 26), (78, 26)]),
        ("line", 38, 44, 66, 44),
        ("line", 38, 58, 66, 58),
        ("line", 38, 72, 56, 72),
    ],
    "book": [                        # 知识/培训
        ("plc", [(14, 20), (44, 26), (44, 84), (14, 78)]),
        ("plc", [(86, 20), (56, 26), (56, 84), (86, 78)]),
        ("line", 50, 26, 50, 84),
    ],
    "folder": [                      # 资源/归档
        ("plc", [(12, 28), (42, 28), (50, 40), (88, 40), (88, 80), (12, 80)]),
    ],
    "mail": [                        # 触达/通知
        ("rect", 12, 26, 76, 50, 6),
        ("pl", [(12, 30), (50, 58), (88, 30)]),
    ],
    "phone": [                       # 移动/终端
        ("rect", 32, 10, 36, 80, 8),
        ("line", 42, 20, 58, 20),
        ("line", 44, 80, 56, 80),
    ],
    "chat": [                        # 沟通/社群
        ("plc", [(12, 18), (88, 18), (88, 62), (48, 62), (28, 82),
                 (30, 62), (12, 62)]),
        ("fcircle", 34, 40, 5),
        ("fcircle", 50, 40, 5),
        ("fcircle", 66, 40, 5),
    ],
    "calendar": [                    # 计划/排期
        ("rect", 14, 24, 72, 62, 8),
        ("line", 14, 44, 86, 44),
        ("line", 34, 12, 34, 32),
        ("line", 66, 12, 66, 32),
        ("fcircle", 36, 60, 4),
        ("fcircle", 52, 60, 4),
        ("fcircle", 68, 60, 4),
    ],
    "clock": [                       # 效率/周期
        ("circle", 50, 50, 34),
        ("line", 50, 50, 50, 26),
        ("line", 50, 50, 70, 60),
    ],
    # ---------------------------------------------------------- 理念与态度
    "bulb": [                        # 创新/洞察
        ("circle", 50, 40, 24),
        ("line", 38, 64, 38, 76),
        ("line", 62, 64, 62, 76),
        ("line", 38, 84, 62, 84),
    ],
    "leaf": [                        # 绿色/可持续
        ("plc", [(18, 82), (22, 46), (44, 24), (82, 18), (78, 56), (56, 78)]),
        ("line", 18, 82, 64, 36),
    ],
    "heart": [                       # 体验/关怀
        ("plc", [(50, 82), (18, 52), (14, 34), (26, 22), (40, 22),
                 (50, 34), (60, 22), (74, 22), (86, 34), (82, 52)]),
    ],
    "ladder": [                      # 进阶/成长
        ("line", 22, 14, 22, 86),
        ("line", 78, 14, 78, 86),
        ("line", 22, 30, 78, 30),
        ("line", 22, 50, 78, 50),
        ("line", 22, 70, 78, 70),
    ],
}

# 中文 / 英文别名 → 规范名（用于内容里手写 icon 字段）
ICON_ALIASES = {
    "增长": "chart", "折线": "chart", "曲线": "chart", "growth": "chart",
    "柱状": "bars", "数据": "bars", "分析": "bars", "指标": "bars",
    "占比": "pie", "结构": "pie", "份额": "pie",
    "目标": "target", "精准": "target", "靶心": "target",
    "检索": "search", "搜索": "search", "洞察": "search",
    "监测": "eye", "可视": "eye", "视图": "eye",
    "分层": "layers", "底座": "layers", "架构": "layers", "中台": "layers",
    "生态": "network", "连接": "network", "网络": "network", "协同": "network",
    "流程": "flow", "链路": "flow", "路径": "flow",
    "安全": "shield", "防护": "shield", "风控": "shield", "隐私": "shield",
    "锁": "lock", "加密": "lock", "私有": "lock",
    "钥匙": "key", "准入": "key", "权限": "key",
    "合规": "check", "审核": "check", "通过": "check", "认证": "check",
    "平衡": "scale", "权衡": "scale", "公平": "scale",
    "风险": "warn", "预警": "warn", "挑战": "warn", "注意": "warn",
    "启动": "rocket", "加速": "rocket", "上线": "rocket", "增长突破": "rocket",
    "星": "star", "亮点": "star", "优质": "star",
    "突破": "spark", "赋能": "spark", "创新力": "spark",
    "荣誉": "award", "奖项": "award", "资质": "award",
    "里程碑": "flag", "达成": "flag", "阶段目标": "flag",
    "战略": "compass", "方向": "compass", "定位": "compass",
    "团队": "users", "组织": "users", "人才": "users", "人员": "users",
    "客户": "user", "用户": "user", "会员": "user", "个人": "user",
    "业务": "briefcase", "项目": "briefcase", "商务": "briefcase",
    "服务": "headset", "客服": "headset", "支持": "headset",
    "算法": "chip", "算力": "chip", "芯片": "chip", "技术": "chip",
    "研发": "code", "开发": "code", "代码": "code",
    "系统": "server", "机房": "server", "部署": "server",
    "数据库": "database", "存储": "database",
    "云": "cloud", "平台": "cloud", "saas": "cloud",
    "在线": "wifi", "实时": "wifi", "直播": "wifi",
    "机制": "gear", "运营": "gear", "配置": "gear",
    "迭代": "refresh", "复盘": "refresh", "优化": "refresh", "循环": "refresh",
    "模块": "grid", "矩阵": "grid", "组合": "grid",
    "成本": "wallet", "预算": "wallet", "投入": "wallet", "资金": "wallet",
    "收益": "coin", "收入": "coin", "价值": "coin", "变现": "coin",
    "金融": "bank", "支付": "bank", "结算": "bank", "银行": "bank",
    "交易": "cart", "订单": "cart", "商品": "cart", "转化": "cart",
    "权益": "tag", "标签": "tag", "价格": "tag",
    "物流": "truck", "履约": "truck", "配送": "truck", "供应链": "truck",
    "园区": "building", "门店": "building", "办公": "building", "基地": "building",
    "区域": "pin", "本地": "pin", "城市": "pin", "落地": "pin",
    "方案": "doc", "报告": "doc", "文档": "doc", "规范": "doc",
    "知识": "book", "培训": "book", "课程": "book", "手册": "book",
    "资源": "folder", "资料": "folder", "归档": "folder",
    "触达": "mail", "通知": "mail", "邮件": "mail", "邀约": "mail",
    "移动": "phone", "终端": "phone", "app": "phone", "小程序": "phone",
    "沟通": "chat", "社群": "chat", "私域": "chat", "对话": "chat",
    "计划": "calendar", "排期": "calendar", "日程": "calendar", "规划": "calendar",
    "效率": "clock", "周期": "clock", "时间": "clock", "响应": "clock",
    "创新": "bulb", "洞察力": "bulb", "想法": "bulb", "方案创意": "bulb",
    "绿色": "leaf", "低碳": "leaf", "环保": "leaf", "可持续": "leaf",
    "体验": "heart", "满意度": "heart", "关怀": "heart",
    "进阶": "ladder", "成长": "ladder", "阶梯": "ladder", "递进": "ladder",
}

# 关键词 → 图标。**顺序即优先级**：越具体、越不容易被上级词覆盖的写在前面
# （如"跨境资金"必须先命中 资金→wallet，不能被 跨境→globe 抢走）。
KEYWORD_ICONS = (
    # —— 复合词（最长、最具体）
    ("数据中台", "layers"), ("数据看板", "bars"), ("可视化", "eye"),
    ("供应链", "truck"), ("小程序", "phone"), ("满意度", "heart"),
    ("里程碑", "flag"), ("合规", "check"), ("风控", "shield"),
    ("复购", "refresh"), ("转化率", "cart"), ("毛利率", "chart"),
    ("渠道", "network"), ("营销", "spark"), ("投放", "target"),
    ("市场", "target"), ("选品", "tag"),
    # —— 行业场景（Q165 补：原表偏商务/电商，医疗/教育/制造/文旅/能源/政务
    #    几乎无词可命中，导致这些主题的图标大量落到哈希兜底）
    ("门诊", "building"), ("科室", "building"), ("病房", "building"),
    ("医院", "building"), ("卫生院", "building"), ("诊所", "building"),
    ("患者", "users"), ("病人", "users"), ("居民", "users"),
    ("诊疗", "heart"), ("诊断", "heart"), ("护理", "heart"),
    ("转诊", "refresh"), ("会诊", "users"), ("电话", "phone"),
    ("随访", "refresh"), ("体检", "heart"), ("健康", "heart"),
    ("病历", "doc"), ("处方", "doc"), ("医嘱", "doc"), ("影像", "eye"),
    ("学生", "users"), ("学员", "users"), ("教师", "user"), ("师资", "user"),
    ("课堂", "book"), ("教材", "book"), ("教学", "book"), ("培训", "book"),
    ("实训", "grid"), ("实验", "grid"), ("工位", "grid"),
    ("考试", "check"), ("考核", "check"), ("评价", "check"),
    ("证书", "award"), ("学历", "award"), ("资格", "award"),
    ("就业", "briefcase"), ("招聘", "briefcase"), ("岗位", "briefcase"),
    ("专业", "building"), ("院校", "building"), ("学校", "building"),
    ("产线", "gear"), ("生产线", "gear"), ("车间", "gear"),
    ("机床", "gear"), ("设备", "gear"), ("工装", "gear"), ("夹具", "gear"),
    ("良率", "check"), ("良品率", "check"), ("缺陷", "warn"),
    ("节拍", "refresh"), ("换型", "refresh"), ("调机", "gear"),
    ("工艺", "flow"), ("工序", "flow"), ("制程", "flow"),
    ("检测", "search"), ("测量", "search"), ("检查", "search"),
    ("刀具", "gear"), ("寿命", "clock"), ("磨损", "clock"),
    ("在制", "layers"), ("库存", "layers"), ("半成品", "layers"),
    ("能耗", "leaf"), ("用电", "leaf"),
    ("游客", "pin"), ("景区", "building"), ("酒店", "building"),
    ("非遗", "star"), ("文化", "star"),
    ("光伏", "spark"), ("风电", "spark"), ("储能", "spark"),
    ("电网", "gear"), ("充电", "gear"),
    ("政策", "doc"), ("审批", "check"), ("监管", "shield"),
    ("民生", "users"), ("政务", "building"),
    # —— 业务动作
    ("增长", "chart"), ("提升", "chart"), ("营收", "chart"), ("规模", "chart"),
    ("增速", "chart"), ("占比", "pie"), ("份额", "pie"), ("结构", "pie"),
    ("精准", "target"), ("命中", "target"), ("目标", "target"),
    # —— 资金/商务（先于地域词）
    ("资金", "wallet"), ("成本", "wallet"), ("预算", "wallet"),
    ("投入", "wallet"), ("收益", "coin"), ("收入", "coin"),
    ("价值", "coin"), ("变现", "coin"), ("毛利", "coin"),
    ("金融", "bank"), ("支付", "bank"), ("结算", "bank"), ("信贷", "bank"),
    ("交易", "cart"), ("订单", "cart"), ("商品", "cart"), ("商城", "cart"),
    ("权益", "tag"), ("价格", "tag"), ("标签", "tag"),
    ("物流", "truck"), ("履约", "truck"), ("配送", "truck"),
    ("仓储", "truck"), ("海外仓", "truck"), ("清关", "truck"),
    # —— 地域/全球化
    ("全球", "globe"), ("海外", "globe"), ("跨境", "globe"),
    ("国际", "globe"), ("国家", "globe"), ("出海", "globe"),
    # —— 安全/合规
    ("安全", "shield"), ("防护", "shield"), ("隐私", "lock"),
    ("审核", "check"), ("认证", "check"), ("质检", "check"),
    ("确定性", "check"), ("稳定", "check"), ("通过", "check"),
    ("风险", "warn"), ("挑战", "warn"), ("问题", "warn"), ("痛点", "warn"),
    ("平衡", "scale"), ("权衡", "scale"),
    # —— 组织与人
    ("团队", "users"), ("组织", "users"), ("人才", "users"), ("编制", "users"),
    ("客户", "user"), ("用户", "user"), ("会员", "user"), ("画像", "user"),
    ("品牌", "star"), ("制造", "gear"), ("生产", "gear"), ("工厂", "building"),
    # —— 技术底座
    ("云", "cloud"), ("平台", "cloud"), ("数据", "database"),
    ("存储", "database"), ("资产", "database"),
    ("算法", "chip"), ("模型", "chip"), ("算力", "chip"), ("智能", "chip"),
    ("技术", "chip"), ("研发", "code"), ("开发", "code"), ("系统", "server"),
    ("流程", "flow"), ("链路", "flow"), ("闭环", "flow"), ("路径", "flow"),
    ("生态", "network"), ("连接", "network"), ("协同", "network"),
    ("联盟", "network"),
    ("架构", "layers"), ("底座", "layers"), ("分层", "layers"),
    ("机制", "gear"), ("运营", "gear"), ("治理", "gear"),
    ("迭代", "refresh"), ("优化", "refresh"), ("复盘", "refresh"),
    ("在线", "wifi"), ("实时", "wifi"), ("直播", "wifi"),
    # —— 节奏与计划
    ("启动", "rocket"), ("上线", "rocket"), ("加速", "rocket"),
    ("爆发", "rocket"), ("阶段", "flag"), ("达成", "flag"),
    ("周期", "clock"), ("效率", "clock"), ("响应", "clock"),
    ("计划", "calendar"), ("排期", "calendar"), ("节奏", "calendar"),
    # —— 渠道与内容
    ("触达", "mail"), ("通知", "mail"), ("邮件", "mail"), ("邀约", "mail"),
    ("移动", "phone"), ("终端", "phone"),
    ("客服", "headset"), ("沟通", "chat"), ("社群", "chat"),
    ("私域", "chat"), ("对话", "chat"),
    ("内容", "doc"), ("方案", "doc"), ("报告", "doc"), ("规范", "doc"),
    ("标准", "doc"), ("知识", "book"), ("培训", "book"), ("课程", "book"),
    ("资源", "folder"), ("资料", "folder"), ("归档", "folder"),
    ("搜索", "search"), ("检索", "search"), ("筛选", "search"),
    # —— 场景与地点
    ("园区", "building"), ("门店", "building"), ("办公", "building"),
    ("基地", "building"), ("区域", "pin"), ("本地", "pin"),
    ("城市", "pin"), ("落地", "pin"),
    # —— 理念与荣誉
    ("绿色", "leaf"), ("低碳", "leaf"), ("环保", "leaf"), ("可持续", "leaf"),
    ("体验", "heart"), ("关怀", "heart"),
    ("荣誉", "award"), ("资质", "award"), ("奖项", "award"),
    ("战略", "compass"), ("定位", "compass"), ("方向", "compass"),
    ("创新", "bulb"), ("洞察", "bulb"),
    ("模块", "grid"), ("矩阵", "grid"), ("组合", "grid"),
    ("阶梯", "ladder"), ("进阶", "ladder"), ("成长", "ladder"),
    ("亮点", "star"), ("优势", "star"), ("突破", "spark"),
    ("业务", "briefcase"), ("项目", "briefcase"), ("商务", "briefcase"),
    # —— 兜底（最泛）
    ("服务", "headset"), ("支持", "headset"),
)

# 无关键词命中时的确定性轮转池（保证同一段文字永远拿到同一个图标）
FALLBACK_POOL = ("star", "layers", "target", "bulb", "chart", "gear",
                 "flag", "spark", "check", "compass", "grid", "rocket")


def resolve_icon(name):
    """图标名/中文别名 → 规范图标名；未知返回 None。"""
    if not name:
        return None
    key = str(name).strip()
    if key in ICONS:
        return key
    low = key.lower()
    if low in ICONS:
        return low
    if low in ICON_ALIASES:
        return ICON_ALIASES[low]
    if key in ICON_ALIASES:
        return ICON_ALIASES[key]
    return None


def pick_icon(text, seed=0):
    """按关键词确定性选图标；无命中按 seed 在池内轮转（同输入同输出）。"""
    s = str(text or "")
    for word, icon in KEYWORD_ICONS:
        if word in s:
            return icon
    idx = (_stable_hash(s or "x") + int(seed or 0)) % len(FALLBACK_POOL)
    return FALLBACK_POOL[idx]


def _stable_hash(s):
    h = 0
    for ch in str(s):
        h = (h * 131 + ord(ch)) % 1000003
    return h


def item_icon(item, idx=0, page=None):
    """一条要点/指标用哪个图标：显式 icon > 页面 icons[i] > 标题关键词。"""
    if isinstance(item, dict):
        explicit = resolve_icon(item.get("icon"))
        if explicit:
            return explicit
        head = item.get("h") or item.get("label") or item.get("t") or ""
        if head:
            return pick_icon(head, idx)
        d = item.get("d") or item.get("desc") or ""
        if d:
            return pick_icon(d, idx)
    elif isinstance(item, str):
        got = pick_icon(item, idx)
        if got:
            return got
    if isinstance(page, dict):
        seq = page.get("icons") or []
        if idx < len(seq):
            got = resolve_icon(seq[idx])
            if got:
                return got
        if page.get("icon"):
            got = resolve_icon(page["icon"])
            if got:
                return got
    return FALLBACK_POOL[idx % len(FALLBACK_POOL)]


# --------------------------------------------------------------- 几何工具
def _arc_points(cx, cy, r, a0, a1, steps=14):
    """圆弧 → 折线点列（角度制，0°=右，顺时针为正）。"""
    pts = []
    a0, a1 = float(a0), float(a1)
    if a1 < a0:
        a1 += 360.0
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# --------------------------------------------------------------- 原生后端
def draw_icon(slide, name, x, y, size, color, alpha=100, weight=DEFAULT_WEIGHT):
    """在 slide 上以 (x, y) 为左上角、边长 size 绘制图标；返回是否命中。"""
    ops = ICONS.get(resolve_icon(name))
    if not ops or size <= 0:
        return False
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    from .native import EMU_PX, _alpha, _hex, _px

    s = size / 100.0
    hexc = _hex(color)
    lw = max(0.6, weight * s * 0.5)

    def _pt(x_, y_):
        return _px(x + x_ * s), _px(y + y_ * s)

    def _line(x1, y1, x2, y2):
        c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT,
                                       *_pt(x1, y1), *_pt(x2, y2))
        c.line.color.rgb = RGBColor.from_string(hexc)
        c.line.width = Pt(lw)
        if alpha < 100:
            ln = c._element.spPr.find(qn("a:ln"))
            if ln is not None:
                _alpha(ln, alpha)
        try:
            c.shadow.inherit = False
        except Exception:
            pass

    def _polyline(pts, close=False):
        for i in range(len(pts) - 1):
            _line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
        if close and len(pts) > 2:
            _line(pts[-1][0], pts[-1][1], pts[0][0], pts[0][1])

    def _free(pts, fill=None):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        fb = slide.shapes.build_freeform(
            x + xs[0] * s, y + ys[0] * s, scale=EMU_PX)
        fb.add_line_segments([(x + p[0] * s, y + p[1] * s) for p in pts[1:]],
                             close=True)
        sp = fb.convert_to_shape()
        if fill:
            sp.fill.solid()
            sp.fill.fore_color.rgb = RGBColor.from_string(hexc)
            if alpha < 100:
                _alpha(sp._element.spPr, alpha)
        else:
            sp.fill.background()
        sp.line.fill.background()
        try:
            sp.shadow.inherit = False
        except Exception:
            pass

    def _box(x_, y_, w_, h_, r_, fill=False):
        kind = (MSO_SHAPE.ROUNDED_RECTANGLE if r_ else MSO_SHAPE.RECTANGLE)
        sp = slide.shapes.add_shape(kind, *_pt(x_, y_),
                                    _px(w_ * s), _px(h_ * s))
        if r_:
            try:
                sp.adjustments[0] = min(0.5, float(r_) / max(1.0, min(w_, h_)))
            except Exception:
                pass
        if fill:
            sp.fill.solid()
            sp.fill.fore_color.rgb = RGBColor.from_string(hexc)
            if alpha < 100:
                _alpha(sp._element.spPr, alpha)
            sp.line.fill.background()
        else:
            sp.fill.background()
            sp.line.color.rgb = RGBColor.from_string(hexc)
            sp.line.width = Pt(lw)
            if alpha < 100:
                ln = sp._element.spPr.find(qn("a:ln"))
                if ln is not None:
                    _alpha(ln, alpha)
        try:
            sp.shadow.inherit = False
        except Exception:
            pass

    for op in ops:
        kind = op[0]
        if kind == "line":
            _line(*op[1:5])
        elif kind == "pl":
            _polyline(op[1], close=False)
        elif kind == "plc":
            _polyline(op[1], close=True)
        elif kind == "poly":
            _free(op[1], fill=True)
        elif kind in ("rect", "frect"):
            _box(op[1], op[2], op[3], op[4], op[5], fill=(kind == "frect"))
        elif kind == "circle":
            _box(op[1] - op[3], op[2] - op[3], 2 * op[3], 2 * op[3],
                 op[3], fill=False)
        elif kind == "fcircle":
            _box(op[1] - op[3], op[2] - op[3], 2 * op[3], 2 * op[3],
                 op[3], fill=True)
        elif kind == "ellipse":
            sp = slide.shapes.add_shape(
                MSO_SHAPE.OVAL, _px(x + (op[1] - op[3]) * s),
                _px(y + (op[2] - op[4]) * s),
                _px(2 * op[3] * s), _px(2 * op[4] * s))
            sp.fill.background()
            sp.line.color.rgb = RGBColor.from_string(hexc)
            sp.line.width = Pt(lw)
            if alpha < 100:
                ln = sp._element.spPr.find(qn("a:ln"))
                if ln is not None:
                    _alpha(ln, alpha)
            try:
                sp.shadow.inherit = False
            except Exception:
                pass
        elif kind == "arc":
            _polyline(_arc_points(*op[1:6]))
    return True


def icon_badge(slide, name, cx, cy, r, pal, color=None, plate_alpha=16,
               icon_alpha=100, ring=False):
    """圆形底牌 + 居中图标（内容页最常用的"图标 + 文字"单元）。"""
    from .native import oval, rect
    tone = color or pal.get("gold") or "FFB545"
    oval(slide, cx, cy, r, tone, alpha=plate_alpha)
    if ring:
        rect(slide, cx - r, cy - r, 2 * r, 2 * r, radius=0.5, line=tone,
             line_alpha=min(100, plate_alpha + 40), line_w=1.2)
    draw_icon(slide, name, cx - r * 0.54, cy - r * 0.54, r * 1.08, tone,
              alpha=icon_alpha)


# --------------------------------------------------------------- 预览后端
def draw_icon_pil(draw, name, x, y, size, color, alpha=255, weight=DEFAULT_WEIGHT):
    """Pillow 后端：与 draw_icon 同一份 ops、同一份线宽换算。"""
    ops = ICONS.get(resolve_icon(name))
    if not ops or size <= 0:
        return False
    from .render import _rgba

    s = size / 100.0
    lw = max(1, int(round(weight * s * 0.5 * 2)))   # px≈pt*2
    fill = _rgba(color, int(alpha))

    def _p(x_, y_):
        return (x + x_ * s, y + y_ * s)

    def _polyline(pts, close=False):
        p = [_p(a, b) for a, b in pts]
        if close and len(p) > 2:
            p = p + [p[0]]
        draw.line(p, fill=fill, width=lw, joint="curve")

    for op in ops:
        kind = op[0]
        if kind == "line":
            draw.line([_p(op[1], op[2]), _p(op[3], op[4])], fill=fill, width=lw)
        elif kind == "pl":
            _polyline(op[1])
        elif kind == "plc":
            _polyline(op[1], close=True)
        elif kind == "poly":
            draw.polygon([_p(a, b) for a, b in op[1]], fill=fill)
        elif kind == "rect":
            x0, y0 = _p(op[1], op[2])
            draw.rounded_rectangle(
                [x0, y0, x0 + op[3] * s, y0 + op[4] * s],
                radius=op[5] * s, outline=fill, width=lw)
        elif kind == "frect":
            x0, y0 = _p(op[1], op[2])
            draw.rounded_rectangle(
                [x0, y0, x0 + op[3] * s, y0 + op[4] * s],
                radius=op[5] * s, fill=fill)
        elif kind == "circle":
            cx, cy = _p(op[1], op[2])
            r = op[3] * s
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=fill,
                         width=lw)
        elif kind == "fcircle":
            cx, cy = _p(op[1], op[2])
            r = op[3] * s
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)
        elif kind == "ellipse":
            cx, cy = _p(op[1], op[2])
            draw.ellipse([cx - op[3] * s, cy - op[4] * s,
                          cx + op[3] * s, cy + op[4] * s], outline=fill,
                         width=lw)
        elif kind == "arc":
            _polyline(_arc_points(*op[1:6]))
    return True


def icon_badge_pil(canvas, name, cx, cy, r, pal, color=None, plate_alpha=16,
                   icon_alpha=255, ring=False):
    """预览端圆形底牌 + 图标，几何与 icon_badge 一致（alpha 走 0-255）。"""
    tone = color or pal.get("gold") or "FFB545"
    canvas.circle(cx, cy, r, tone, alpha=int(plate_alpha * 255 / 100))
    if ring:
        from .render import _rgba
        canvas.d.ellipse([cx - r, cy - r, cx + r, cy + r],
                         outline=_rgba(tone, int(min(100, plate_alpha + 40) * 2.55)),
                         width=2)
    draw_icon_pil(canvas.d, name, cx - r * 0.54, cy - r * 0.54, r * 1.08,
                  tone, alpha=icon_alpha)


def icon_names():
    return sorted(ICONS)
