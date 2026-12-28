# wechat_rpa 媒体支持开发计划

> 设计文档：[wechat-rpa-media-support-design.md](../design/weixin/wechat-rpa-media-support-design.md)
> 决策：2026-12-28 用户裁决，三条链路一次做完；媒体提取全部本项目实现，不加深 vendor 依赖。

## 开发进度

| 阶段 | 状态 | 说明 |
|---|---|---|
| M0 真机 spike（72） | ✅ 完成（2026-12-28） | 结论见附录 A：语音全通；图片输出剪贴板通路验证；图片输入 ImageTemp wxgf ffmpeg 直解（方案 A 定版） |
| M1 连接器媒体提取与发送 | ✅ 完成（2026-12-28，222 测试全绿） | media_extract 收编 + ingest 媒体上报 + voice_transcript 直采字段 + buffer 体积拆批 + send_image（docker 剪贴板 + 非 PNG ffmpeg 转换）+ Dockerfile ffmpeg |
| M2 平台入站与 ASR/附件 | ✅ 完成（2026-12-28） | inbound media 落库（租户存储规范 + ImageRegistry）+ ASR 外补计费（credit_blocked 先于媒体预处理，评审 P1 已修）+ 开关 i18n 话术 |
| M3 平台图片输出 | ✅ 完成（2026-12-28） | 回图 enqueue（_image_reply 复用）+ wechat_rpa_outbound 三列迁移 + outbound 下发（_row_id 不泄漏） |
| M4 测试与真机验收 | ✅ 完成（2026-12-28 真机，agent2+72 wx1） | 部署+验收结论见附录 C；遗留项转附录 B 跟踪 |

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

## 附录 C：M4 真机验收结论（2026-12-28，agent2 91d9810bb→e2fb930f2 + 72 wx1）

### 验收通过项

| 用例 | 结论 |
|---|---|
| 语音提取入库 | ✅ voice 消息 message_type=voice + WAV media 落盘（SILK 解码需 pysilk，真机首测暴露缺依赖，已补 1fd85cc54） |
| 判定前语音转写 | ✅ 真机语音解出「这是一条语音测试消息…」进 judge（两轮修复：判定前转写 0661dae53 + fetch_window_messages 补 message_type 列 e2fb930f2） |
| 文本 @ 直答回归 | ✅ 基线不回归 |
| 回图粘贴发送 | ✅ 直接 outbound(media_b64) 驱动：docker cp → xclip(DISPLAY=:20) → ctrl+v → 点击发送 → 截图确认图片气泡落群（16:16） |
| 防重投幂等 | ✅ outbound_id 撞旧 sent_records 时按 already_sent_local 跳过重发 |
| 计费 | ✅ trigger/audit/主循环记录正常落账 |

### 验收发现并已修复

1. pysilk-mod 未入连接器 requirements（1fd85cc54）
2. Dockerfile apt 换国内源（099f3d6a2）
3. 判定前转写缺失（0661dae53）+ SELECT 缺 message_type（e2fb930f2）

### 遗留（转常规跟踪，不阻塞发布）

1. **知识库产品图推送场景（用户 2026-12-28 定版口径）**：场景 = 知识库产品图随回答推给客户，无需 image_render 渲染新图（模型不调 image_render 一事就此降级为模型行为瑕疵）。链路已核查端到端具备：knowledge_base_search 返回 `documents[].cover_image` → Runner 自动提取（agent_events.py:286）→ AgentResponse.images → 回图链路（真机已验证粘贴落群）。**待真实数据实测**：产品图按文档封面口径导入（一个产品一个文档+封面图；正文内嵌多图暂不进响应，多图支持扩展点在 `_extract_image_refs_from_tool_result` 加 `documents[].images` 遍历，改动小）。测试租户 KB 无带封面图文档，真实产品知识库就绪后随巡检补测。
2. 图片输入（用户手机发图 → wxgf 解码 → image_read 判读）本轮未走完整真机闭环，机制各环节已在 spike 验证；下次巡检补一条真机用例。
3. `_image_pasted_check` 历史图误报（P2，本轮 verified=0 由此产生）——建议改粘贴前后增量对比。
4. wx2 实例 DISPLAY 号配置化、`batch_max_bytes` 环境变量接入。

## 附录 B：M4 验收前清单（历史，供回溯）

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

### A3. 图片输入：解码链路已打通 ✅（2026-12-28 spike-2，方案 A 定版）

- 用户裁决方案 A（移植 wxgf 解码器）。实测发现**更优路径，无需破解 dat 本地加密**：
  - **ImageTemp wxgf 可直接 ffmpeg 解码**：`cache/{月份}/Message/{chat_md5}/ImageTemp/{local_id}_{ts}_mid_temp_convert`（魔数 `wxgf`，微信 4.x 自研容器，内部为 HEVC 码流）——`ffmpeg -i sample -frames:v 1 out.png` **直接成功**（实测 1200×1200 回力产品图，与同会话语音转写内容吻合）。参考社区实现（stilburn007/wechat-emoticon-exporter，MIT）：ffmpeg 失败时剥离头部到首个 VPS/SPS NAL（`00 00 00 01 40 01`/`42 01`）再喂 ffmpeg。
  - dat 本地加密（附录 A3 旧结论）：`msg/attach/{chat_md5}/{YYYY-MM}/Img/{file_md5}.dat` = 15B 头（magic `07 08 V2...` + aes_size + xor_size + pad）+ 16B IV + AES 段 + raw 段 + 单字节 XOR 尾段（结构对齐社区 wx-dat2img 逆向，MIT）。**账户级图片 AES key 未提取到**（进程内存 ASCII-hex 候选 37842 个全量验证未命中；需 raw 二进制候选扫描，留作 Phase 2 优化，非阻塞）。
- **M1 图片输入管线定版**：连接器读 ImageTemp wxgf（需新增 `cache/.../Message` 挂载）→ ffmpeg 解码 → JPEG（限边长/质量）→ base64 上报；wxgf 不存在（图未被显示渲染）→ 占位上报（后续可选 RPA 打开会话触发转换再重取）。
- 连接器镜像需加 ffmpeg 依赖。

### A4. 图片输出：通路验证通过 ✅

- selkies 容器内 `xclip`/`xdotool` 可用；X display = `:20`（`/tmp/.X11-unix/X20`）。
- 实测：`docker cp` PNG → `xclip -selection clipboard -t image/png -i` → `xclip -o` md5 一致。
- 粘贴发送链路（ctrl+v → 缩略图核实 → 点发送）留 M4 真机验收。

### A5. 连接器挂载缺口

- 语音：`media_0.db` 在已挂载 `db_storage` 内，**无需新挂载**。
- 图片输入：`msg/attach` 与 `cache/.../Message/` 在连接器容器不可见，**M1 需新增挂载**（宿主 `selkies-1/config/xwechat_files/wxid_*_b255/` 下）。

### A6. 图片输入方案裁决（2026-12-28 用户裁决）

选 **方案 A（移植 wxgf 解码器）**，实施路径按 A3 定版：ImageTemp wxgf + ffmpeg 直解（社区 stilburn007/wechat-emoticon-exporter MIT 参考实现），dat 密钥破解留 Phase 2 非阻塞优化。
