# i18n 术语表（中英对照定版）

> 用途：全项目统一译法，翻译 locale 资源前必读；避免多人翻译漂移。新词条随开发持续登记。
> 依据：[design-i18n-multilanguage-support.md](design-i18n-multilanguage-support.md) §8.1。
>
> **空间敏感位置（菜单、按钮、表头、徽章）的短译法**在「位置」列标注（如 菜单/详情），未标注位置时用默认译法。

## 项目专有词

| 中文 | 英文（默认） | 短译法位置 | 说明 |
|------|-------------|-----------|------|
| 数字员工 | Digital Employee | 菜单层 = Agents；详情页 = Digital Employee | 项目核心概念，禁止用 AI Assistant/Robot |
| 主智能体 | Main Agent | 菜单层 = Main | CEO智能体的通用层 |
| 积分 | Credit | — | 计费单位（1 积分 = 0.01 元成本价）；禁止 point/token |
| 余额 | Balance | — | 与 Credit 组合为 Credit Balance |
| 充值 | Top-up | — | — |
| 知识库 | Knowledge Base | 菜单层 = Knowledge | — |
| 回访 | Recap | — | 定时回访任务机制专名，不意译 |
| 留资 | Lead Capture | 菜单层 = Leads | — |
| 租户 | Tenant | — | — |
| 数字员工实例 | Agent Instance | — | 租户定制副本 |
| 扩展提示词 | Extra Prompt | — | 租户定制的工作说明书 |
| 快捷按钮 | Quick Prompt | — | 新会话空态按钮 |
| 技能 | Skill | — | — |
| 工具 | Tool | — | — |
| 子智能体 | Sub-agent | — | 与数字员工在 UI 层同义时优先「数字员工」 |
| 数字员工名称（各智能体） | 见 SUBAGENT.md `name_i18n` | 侧边栏菜单 ≤24 英文字符（超出折行）；超长时去 Agent/Specialist 后缀或缩写 | DB 侧 subagent_definitions.name_i18n 由 db_update 同步（2026-12-02） |

## 通用界面词

| 中文 | 英文 | 说明 |
|------|------|------|
| 保存 / 取消 / 确认 | Save / Cancel / Confirm | — |
| 删除 / 编辑 / 详情 | Delete / Edit / Details | — |
| 新增 / 搜索 / 刷新 | Add / Search / Refresh | — |
| 上传 / 下载 | Upload / Download | — |
| 退出登录 | Sign Out | 禁止 Logout（按钮短） |
| 序号 / 操作 | No. / Actions | 表头短译法 |
| 加载中... | Loading... | — |
| 暂无数据 | No data | — |
| 转人工 | Transfer to Agent | 渠道文案（模板层） |
| 租户设置 | Tenant Settings | — |
| 访问授权 | Access Authorization | 菜单层 = Access |
| 渠道配置 | Channel Configuration | 菜单层 = Channels |
| 防滥用中心 | Abuse Prevention | 菜单层 = Abuse Center |
| 回复风格 | Reply Style | — |
| 通知规则 | Notification Rules | 菜单层 = Notifications |

## 维护规则

1. 新词条在开发 PR 中顺手登记，译法有争议时在 PR 描述中说明取舍
2. 同一概念在资源文件中的译法必须与本表一致；发现漂移以本表为准修正
3. 短译法只用于标注的空间位置，正文/帮助文字用默认译法保证可读性
