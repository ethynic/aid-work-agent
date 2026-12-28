# wechat_rpa 渠道媒体支持设计（语音输入 / 图片输入 / 图片输出）

> 日期：2026-12-28　状态：评审中
> 前置文档：[wechat-rpa-channel-design.md](./wechat-rpa-channel-design.md)（V1.1，媒体能力原定 Phase 2，本文提前实施）
> 决策记录：2026-12-28 用户裁决——三条链路一次做完；媒体提取全部在本项目（连接器+平台）实现，vendor/my_wechat（`wechat_rpa_connector/vendor/`）为探索性临时项目稍后删除，**新功能不得加深对 vendor 的依赖**。

## 1. 目标与范围

| 能力 | 入站 | 出站 |
|---|---|---|
| 语音 | 语音消息 → ASR 转文字进入对话（复用 wecom_kf 既有 ASR 管线） | 不做（微信发语音需录音 RPA，风险高价值低） |
| 图片 | 图片消息 → 解密落盘 → 附件注入 Agent → `image_read` VL 判读 | Agent 生成的图片（ImageRef）→ RPA 粘贴发送回群/单聊 |

不在范围：文件/视频/引用消息、真 @（成员选择器）、主动发媒体。

## 2. 连接器侧设计

### 2.1 媒体提取模块（自有代码，vendor 收编）

新增 `wechat_rpa_connector/connector/media_extract.py`：

- **解密读库核心收编**：vendor `wx_monitor_v2.py` 的 `DbReader`（dec_page/walk_btree/leaf_rows，约 200 行，AES-CBC 页解密 + WAL 当前代 overlay）收编为连接器自有代码，作为 vendor 退役的第一步；密钥沿用现有 `db_keys.json`（`message/message_0.db` 键）。
- **媒体行解析**：读 `Msg_*` 分表中 `local_type`（1=text、3=图片、34=语音、10000=系统通知）的行，取 content XML（zstd 解压后为 `<msg>...` 报文）。类型码与列下标以 M0 实测为准（开发计划附录 A1）。
- **语音提取**：音频 SILK BLOB 在 `db_storage/message/media_0.db` 的 `VoiceInfo` 表（col[2]=消息 rowid、col[4]=blob，头 `\x02#!SILK_`），按 local_id 关联，无需盘上文件与新增挂载；消息行 col[14] protobuf `f5.f2` 携带微信自带转写结果，有则直接采用免 ASR。语音 silk → WAV（复用平台侧 `src/utils/audio_format.py` 的 `decode_silk_to_wav` 语义，连接器内独立实现不 import src/——CI 边界禁 import src/）。
- **图片提取（M0 spike-2 定版）**：优先读 `cache/{月份}/Message/{chat_md5}/ImageTemp/{local_id}_{ts}_mid_temp_convert`（wxgf 容器，内部 HEVC）→ ffmpeg 解码 → JPEG；wxgf 缺失（图未被渲染）→ 占位上报。dat 本地加密的账户级图片 key 提取留 Phase 2 非阻塞优化。连接器需新增 `cache/.../Message` 只读挂载与 ffmpeg 依赖。
- **fail-closed**：提取失败（文件缺失/解密失败/超限）不阻塞消息上报，降级为无附件的媒体占位上报。

### 2.2 ingest 媒体消息上报（`ingest.py` 改造）

- 现状：`message_from_monitor_obj`（ingest.py:91-95）丢弃 text 为空的消息（即全部媒体）。
- 改为：`local_type` 命中媒体类型时不再丢弃；媒体提取成功 → 上报体附 `media` 字段（base64 内嵌，单文件上限 10MB，超限降级占位）；提取失败 → 仅占位。系统通知（`<sysmsg`）维持丢弃。
- 攒批（buffer.py）按体积拆批：单批 JSON 体积上限（如 8MB）优先于 50 条上限，防 base64 撑爆请求。
- 占位文本口径：图片 `[图片]`、语音 `[语音]`（与平台落库占位一致）。

### 2.3 图片输出发送（`sender.py` 扩展）

- pelorus desktop API 无剪贴板工具（实测工具面：look/click/type/key/scroll/window/launch/screenshot/wait），图片粘贴走 **docker.sock 白名单通道**（现有 `wechat-selkies-*` 白名单复用）：
  `docker cp 图片 → wechat-selkies 容器 /tmp → docker exec xclip 写剪贴板（image/png）→ pelorus key ctrl+v → look 确认输入框出现缩略图 → click 发送 → look 确认输入框清空（verified）`
- xclip 不可用时 spike 备选：容器内 python-xlib / 安装 xclip（镜像层）。
- 核实口径：文本 `_sent_check` 回读不适用，图片按「粘贴出现缩略图 + 发送后输入框清空」两段核实；失败按现有 failed/unverified 熔断阈值语义处理。
- 发送定位与防串群沿用文本发送既有防坑（会话列表/搜索定位、focused 输入框 a11y 名核对、弹窗清理）。

## 3. 平台侧设计

### 3.1 入站 API 与落库（`src/saas/api/wechat_rpa.py`）

- inbound 请求体消息条目扩展可选 `media` 字段：`{media_type: "image"|"voice", filename, data_b64}`。
- `_persist_batch`：媒体数据落盘 `storage/tenants/{tenant_id}/conversation/`（`get_tenant_storage_path`，命名 `{prefix}_{uuid12}.{ext}`）；`channel_messages.message_type` 落 `'image'` / `'voice'`（现为恒 'text'）；metadata 记录 `file_path` / `file_id`（经 ImageRegistry 登记得跨轮 file_id）。
- 落盘失败降级为占位落库，不阻塞消息判定（fail-open 落库 + fail-closed 附件）。
- 媒体开关：绑定配置扩展 `media_switches`（对齐 `DEFAULT_MEDIA_SWITCHES` 口径：`asr_enabled=True`、`image_recognition_enabled=False` 默认值，channel_factory 现有机制）；关闭时按占位落库并回复「暂不支持」提示（i18n，`t()` + 绑定租户 locale 显式解析）。

### 3.2 语音 → ASR（复用 wecom_kf 管线）

- 触发点在 `pipeline.answer_session` / 判定前置：语音附件读回 → `SpeechToTextTool.execute`（阿里云 NLS）→ 成功：`user_input = "[ASR识别结果] {文本}"`（<10 字短句宽容同 wecom_kf 口径）→ ASR 成功后语音附件不传 Agent；失败：占位 `[语音消息，识别失败]`。
- 音频规范化复用 `src/utils/audio_format.py`（连接器已输出 WAV，平台侧保留 magic bytes 复检兜底）。
- **计费**：`SessionRecordManager.start_record` 之后外层补 `add_asr_usage(calls=1)`（billing_audit §3.3/§4.4 口径：渠道层调用工具内部计费不生效，需外补且防双计）。
- 合并窗口判定无改动（语音已转文本进窗口；ASR 在判定前完成，单聊直答路径同样先转文本）。

### 3.3 图片 → Agent 附件

- `pipeline.answer_session` 读回图片文件 base64 → `ChannelRunnerAgent.process_message_sync(attachments=[{file_id, name, type, mime_type, content, size}])`（参数现成，runner_agent.py:255）。
- 占位文本 `[图片消息：见附件，可调 image_read 判读其内容]`（对齐 wecom_kf `_build_user_input_for_agent` 口径）。
- VL 判读由 Agent 调 `image_read` 工具（qwen3-vl-plus），其内部已有 `add_llm_usage` 计费（image_read_tool.py:167），无需外补。
- `llm_judge` 为 flash 文本模型：图片仅以占位文本参与判定，明确「有人发图并 @ 我」语义即可触发；不做判定期 VL 识别（省成本）。

### 3.4 图片输出（Agent 回图 → RPA 发送）

- `pipeline.render_reply` 后解析 `UnifiedResponse.get_images()` → 复用 `src/channels/_image_reply.py`：`resolve_image_ref_local_path`（file_id → 本地路径）+ `resolve_downloadable_file_local_path`（租户归属校验 `is_tenant_owned_file`）；大小上限 10MB，超限/失败降级文本。
- `wechat_rpa_outbound` 表扩展（db_update.yaml 新批次，幂等）：
  - `media_type TEXT NOT NULL DEFAULT 'text'`（text | image）
  - `media_path TEXT`（平台本地路径，仅审计）
  - `media_b64 TEXT`（下发用；单条 ≤10MB）
- outbound API 响应条目带 `media_type` / `media_b64`；ACK/重投/熔断语义不变。
- 多图：每图一条 outbound（发送顺序即入队顺序），文本先行（对齐 `_image_reply` 模块「文本含占位 → images → files」顺序口径）。

## 4. 计费与审计清单（billing_audit §3 自检口径）

| 调用点 | 计费方式 | 备注 |
|---|---|---|
| 渠道层 ASR（SpeechToTextTool） | 外层 `add_asr_usage(calls=1)`，start_record 之后 | 工具内部计费此路径不生效，防双计 |
| `image_read`（VL 判读） | 工具内部 `add_llm_usage`（既有） | 无需改动 |
| `llm_judge` / 回答主循环 / 每日总结 | 既有基线不变 | 图片/语音仅改变输入文本形态 |

## 5. 开发阶段

见 [开发计划](../plans/plan-wechat-rpa-media-support.md)。M0 真机 spike（72 测试环境）先行：媒体文件路径/格式/类型码实测、图片 aeskey 解密验证、xclip 剪贴板路径验证。

## 6. 风险与降级

| 风险 | 应对 |
|---|---|
| 微信 4.0 盘上媒体路径/加密与预期不符 | M0 实测定版；提取失败一律降级占位，不阻塞文本链路 |
| xclip 不可用 / docker exec 受限 | spike 验证备选方案；图片输出可整体降级为文本链接（download_url 有有效期上限 24h 需提示） |
| base64 撑爆 inbound 批量 | buffer 体积拆批 + 单文件 10MB 上限 |
| 粘贴发送焦点/弹窗坑 | 沿用文本发送防坑（弹窗清理、a11y 名核对）；失败走熔断语义 |
| RPA 粘贴大图卡顿 | 10MB 上限 + 发送超时 + 降级 |
