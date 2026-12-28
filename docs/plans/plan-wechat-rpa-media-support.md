# wechat_rpa 媒体支持开发计划

> 设计文档：[wechat-rpa-media-support-design.md](../design/weixin/wechat-rpa-media-support-design.md)
> 决策：2026-12-28 用户裁决，三条链路一次做完；媒体提取全部本项目实现，不加深 vendor 依赖。

## 开发进度

| 阶段 | 状态 | 说明 |
|---|---|---|
| M0 真机 spike（72） | ⬜ 未开始 | 媒体文件路径/格式实测、类型码表、aeskey 解密验证、xclip 剪贴板验证 |
| M1 连接器媒体提取与发送 | ⬜ 未开始 | media_extract 收编 + ingest 媒体上报 + send_image |
| M2 平台入站与 ASR/附件 | ⬜ 未开始 | inbound media 字段、落库扩展、ASR 链路、attachments 透传 |
| M3 平台图片输出 | ⬜ 未开始 | _image_reply 接入、outbound 表扩展、图片下发 |
| M4 测试与真机验收 | ⬜ 未开始 | 单测/隔离库 SQL/真机验收用例 |

## M0 真机 spike（72 测试环境）

前置：需真机部署授权（AGENTS.md）。产出写入本文附录 A，作为 M1/M2 实现依据。

1. **媒体文件盘点**：微信容器数据目录实测——语音文件（格式/扩展名/目录规则）、图片文件（加密格式/目录规则）、消息 XML 中 aeskey 字段与文件路径字段的对应关系；整理 `local_type` 类型码表（图片/语音/表情等）。
2. **图片解密验证**：取一条真实图片消息 XML aeskey + 盘上加密文件，验证解密算法输出可打开的 jpg/png。
3. **语音验证**：语音文件格式（silk/amr/其他）+ 解密/转 WAV 验证（`decode_silk_to_wav` 语义移植可行性）。
4. **剪贴板路径验证**：`docker exec` 进 wechat-selkies 容器写剪贴板（xclip -t image/png）→ pelorus `key ctrl+v` → 微信输入框出现图片缩略图 → 点击发送真机成功。
5. **体积与超时观测**：真实群聊图片典型大小分布，确定 10MB 上限合理性与发送耗时。

## M1 连接器（wechat_rpa_connector/）

1. `connector/media_extract.py`：DbReader 解密读库核心收编（vendor → 自有，~200 行）+ 媒体行解析（XML/aeskey）+ 盘上文件定位解密 + silk→WAV（连接器内独立实现，不 import src/）。
2. `ingest.py`：媒体消息不丢弃；`media` 字段组装（base64 ≤10MB，fail-closed 降级占位）；占位口径 `[图片]`/`[语音]`。
3. `buffer.py`：按体积拆批（单批 ≤8MB 优先于条数上限）。
4. `sender.py`：`SelkiesDesktop.send_image`（docker cp → xclip → ctrl+v → 两段核实）+ `OutboundSender` 媒体消息分支。
5. 单测：`wechat_rpa_connector/tests/`（import boundary 保持）。

## M2 平台入站 + ASR + 附件

1. `src/saas/api/wechat_rpa.py`：inbound 条目 `media` 字段解析 → 落盘 `storage/tenants/{tid}/conversation/` → `channel_messages.message_type` 落 `'image'`/`'voice'` + metadata（file_path/file_id，ImageRegistry 登记）。
2. `src/channels/wechat_rpa/pipeline.py`：回答前语音 ASR（SpeechToTextTool + `[ASR识别结果]` 前缀 + 短句宽容）→ `start_record` 后 `add_asr_usage`；图片读回 base64 → `process_message_sync(attachments=[...])`。
3. 媒体开关：绑定配置 `media_switches`（asr_enabled=True / image_recognition_enabled=False 默认），关闭时「暂不支持」回复走 `t()` + 绑定租户 locale（i18n 双 locale 文案）。
4. ASR 失败/图片超限降级占位路径。

## M3 平台图片输出

1. `pipeline.py`：`render_reply` 后解析 `UnifiedResponse.get_images()` + `downloadable_files` → `_image_reply.py` 解析本地路径 + 租户校验 + 10MB 上限 → 多图多条 enqueue（文本先行）。
2. DB 迁移：`db_update.yaml` 新批次——`wechat_rpa_outbound` 加 `media_type` / `media_path` / `media_b64`（幂等）。
3. outbound API 响应带媒体字段；enqueue_outbound / ACK / 游标推进语义回归核对。
4. `src/channels/wechat_rpa/adapter.py` 的 `send_message` 保持固定 False（出站仍统一走队列）。

## M4 测试与验收

1. 平台单测：inbound 媒体落库（隔离库 SQL 用例，新列）、ASR 成功/失败/短句、附件透传、图片 enqueue 降级、计费外补不双计。
2. 连接器单测：媒体提取（mock 盘上文件）、拆批、send_image 分支（mock desktop API）。
3. 真机验收（72）：语音发群 @ → ASR 直答；图片发群 @ → VL 判读回复；Agent 生成图片回群；关闭开关占位回复；熔断/失败降级回归。
4. billing_audit §3 自检结论附 PR。

## 附录 A：M0 spike 实测结论

（待 M0 填写：类型码表、媒体路径规则、加密格式、剪贴板验证结果）
