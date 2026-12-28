# wechat_rpa 媒体支持开发计划

> 设计文档：[wechat-rpa-media-support-design.md](../design/weixin/wechat-rpa-media-support-design.md)
> 决策：2026-12-28 用户裁决，三条链路一次做完；媒体提取全部本项目实现，不加深 vendor 依赖。

## 开发进度

| 阶段 | 状态 | 说明 |
|---|---|---|
| M0 真机 spike（72） | ✅ 完成（2026-12-28） | 结论见附录 A：语音全通；图片输出剪贴板通路验证；图片输入 dat/wxgf 解码未破解，方案待定 |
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

## 附录 A：M0 spike 实测结论（2026-12-28，72 wx1 容器实测）

### A1. 消息类型码（message_0.db Msg_* 表，col[2]=local_type）

| local_type | 含义 | 备注 |
|---|---|---|
| 1 | 文本 | 现链路已支持 |
| 3 | 图片 | content XML 含 aeskey/cdnthumburl 等 |
| 34 | 语音 | voiceformat=4（SILK），XML 含 aeskey/voiceurl/voicelength(ms)/length |
| 10000 | 系统通知 | 现链路按 `<sysmsg` 丢弃，维持 |
| 其他复合值（如 244813135921） | appmsg/引用等 | Phase 外 |

消息行 17 列关键下标：col[1]=MsgSvrId、col[2]=local_type、col[3]=sort_seq、col[4]=sender(Name2Id id)、col[5]=ctime、col[11]=msgsource、col[12]=content（zstd，`发送者:\n正文`）、col[14]=扩展 protobuf。

### A2. 语音输入：全链路可行 ✅（无需盘上文件、无需新挂载）

1. **音频 BLOB 在 `db_storage/message/media_0.db`（连接器已挂载路径内）**：表 `VoiceInfo`，5 行实测——col[0]=chat（media_0.db 自有 Name2Id）、col[1]=ctime、col[2]=**消息行 rowid（local_id）**、col[3]=MsgSvrId（与消息行 col[1] 一致）、col[4]=**SILK BLOB（头 `\x02#!SILK_`，长度与 XML length 一致）**。媒体库密钥 `message/media_0.db` 已在 keys JSON 中。
2. **微信自带转文字结果直接可用**：消息行 col[14] protobuf `f5 { f1, f2: "转写文本" }`（实测 "有这样的运动鞋吗？给我推荐一双。"）。有转写时直接采用（免 ASR）；无转写时 SILK→WAV（decode_silk_to_wav 语义）→ 阿里云 ASR 兜底。转写覆盖率为真机验收观测项。
3. 计费口径不变：ASR 兜底路径外补 `add_asr_usage`；纯转写路径无 ASR 调用不计费。

### A3. 图片输入：链路定位完成，解码未破解 ⚠️

- 盘上加密文件：`msg/attach/{chat_md5}/{YYYY-MM}/Img/{file_md5}.dat`（`_t.dat`=缩略图）。dat = **31 字节头 + payload**（payload 长度与 XML cdnthumblength/cdnmidimgurl_size 精确吻合）；头部含固定段（`07 08 56 32 08 07 00 04 00 00`）+ 变量段 + 15B 随机段。**消息 XML 的 aeskey 是 CDN 侧密钥，对本地 dat 无效**（AES CBC/ECB/CTR/CFB/OFB × 多密钥派生 × IV 候选 × RC4/ChaCha20/XOR 循环全量暴力未命中）。
- 显示链缓存：`cache/{月份}/Message/{chat_md5}/ImageTemp/{local_id}_{ts}_mid_temp_convert` = **wxgf 格式**（魔数 `wxgf`，内含宽高 1200×1200 等，自定义图形容器，无内嵌 JPEG/PNG 标记）。
- 结论：图片像素级提取依赖 wxgf/dat 解码器（社区已有逆向成果，如 wechatDataBackup 的 wxgf 解码实现，可移植为连接器自有代码）；本会话 Web 通道不可用未能取源。**图片输入方案待裁决**（见下）。

### A4. 图片输出：通路验证通过 ✅

- selkies 容器内 `xclip`/`xdotool` 可用；X display = `:20`（`/tmp/.X11-unix/X20`）。
- 实测：`docker cp` PNG → `xclip -selection clipboard -t image/png -i` → `xclip -o` md5 一致。
- 粘贴发送链路（ctrl+v → 缩略图核实 → 点发送）留 M4 真机验收。

### A5. 连接器挂载缺口

- 语音：`media_0.db` 在已挂载 `db_storage` 内，**无需新挂载**。
- 图片输入：`msg/attach` 与 `cache/.../Message/` 在连接器容器不可见，**M1 需新增挂载**（宿主 `selkies-1/config/xwechat_files/wxid_*_b255/` 下）。

### A6. 图片输入方案待裁决

| 方案 | 说明 | 代价 |
|---|---|---|
| A：移植 wxgf/dat 解码器 | 像素级原图/缩略图，附件质量最高 | 需取社区逆向源码（Web 恢复后）并收编自有实现；dat 本地加密仍未破解，或需走 wxgf 路径 |
| B：RPA 截屏兜底 | 打开会话 → look 定位图片气泡 → screenshot 截图区域 | 有损（分辨率/UI 遮挡），但零逆向依赖，可先上 |
| C：先占位降级 | 图片落占位「[图片消息]」+ 暂不支持回复 | 最小代价，图片输入延后 |
