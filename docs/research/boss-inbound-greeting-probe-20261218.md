# BOSS 沟通页「牛人发起」真机探查（2026-12-18）

## 目的

为「牛人主动打招呼处理」的设计提供页面事实：沟通页的职位下拉、发起方标签下拉、会话列表与消息结构、在线简历浮层的读取与关闭、列表滚动方式。结论用于 [设计文档](../design/recruiting/boss-inbound-greeting-design.md)。

## 环境与方法

- Windows 真机，已登录的 BOSS 直聘 Chrome（调试端口 9222），沟通页 `/web/chat/index`，视口 2826×2536 设备像素。
- 工具为 BOSS CLI 源码构建（1.2.4）。读取用 `DOMSnapshot.captureSnapshot`，下拉、会话项、按钮用 Win32 真实鼠标点击，滚动用 Win32 真实滚轮。
- 只做查看类操作：选下拉、点会话、打开并读取在线简历、关闭浮层、滚动列表。没有发送消息，没有点「换电话」「换微信」。探查结束后页面已还原为「全部职位」。
- 含候选人个人信息的原始快照、截图与拼接图留在本机 `.tmp/`（已被 git 忽略），开发结束后删除。本文与附录不含个人信息。

## 结论

| 关注点 | 真机事实 | 对设计的约束 |
|---|---|---|
| 职位下拉 | 左上 `chat-top-job` 下拉，默认「全部职位」。展开后根节点带 `ui-dropmenu-visible`，`UL` 下每个 `LI` 一项，形如 `嵌入式软件工程师 _ 苏州 5-6K`，已关闭职位带「（关闭）」，当前项带 `LI.active`。选中后标签显示整项文字，会话区变为「未选中联系人」 | 按「 _ 」前的职位名精确匹配，唯一才点击；选中后读回标签，取「 _ 」前部分与职位名比对 |
| 发起方标签 | 顶部标签栏 `label-list` 里「全部」等 8 个 `chat-label-item` 之后是 `chat-label-more`，内含下拉框，下拉框的 `ui-dropmenu-label` 显示当前选择。展开后是 `UL.more-label` 下的 `LI`（不合适、牛人发起、我发起、道具来源、群聊），当前项 `LI.active`。再点一次下拉框即收起 | 选中态两处可读：外层 `chat-label-more.selected` 与收起时的 `ui-dropmenu-label` 文字 |
| 组合筛选 | 职位「嵌入式软件工程师 _ 苏州 5-6K」加标签「牛人发起」同时生效：列表 40 个会话，`source-job` 全是该职位。页面右侧提示「列表只展示近30天的联系人」 | 一轮处理的范围天然是近 30 天；首页窗口 40 条 |
| 会话列表项 | `DIV.geek-item`，带 `id`、`data-id`。内含 `figure` 下的头像 `IMG.image-square` 与未读数 `badge-count`，`geek-name`（title 为姓名）、`source-job`（title 为职位名）、`time`、`push-text`（最后一条预览）。CDP 合成点击无效，真实鼠标点击才打开会话；点完立即取快照时选中态与头部还没更新 | 打开会话必须用真实鼠标，点开后轮询核验；身份沿用姓名、职位、头像摘要、账号四元组 |
| 列表滚动 | CDP 合成滚轮对该列表无效。真实滚轮每格 333 像素，约 2 个条目。列表是窗口化的：DOM 只保留 40 条，向下滚约 6 格后整窗重排，「首项」换成另一条会话；被挤出窗口的条目在回顶之前定位不到。一次滚多格时位移不线性 | 逐格滚动，每格后重新快照并按引用重新定位，不能按下标定位；扫描前与目标找不到时先把列表回顶 |
| 会话头部 | `base-info-single-container` 内 `SPAN.name-box` 是姓名；`SPAN.position-name` 是当前沟通职位，带「切换沟通职位」图标；与列表项 `source-job`、系统行「沟通的职位-{职位名}」一致。另有活跃状态、年龄、工作年限、学历等资料文本 | 身份核验继续用 `position-name` 等于目标职位；资料文本不进模型上下文 |
| 消息结构 | `ChatReadExecutor.read()` 可读。`system` 行有「牛人{姓名}向您发起了沟通」和「{日期} 沟通的职位-{职位名}」；我方消息 `item-myself`，对方 `item-friend`。探查的首个会话里我方已人工回复过一条 | 「牛人主动」取系统行判定；「我方是否回复过」即是否存在 `me` 消息；人工回复过的会话真实存在 |
| 操作区 | 底部 `toolbar-box-right` 内 `operate-exchange-left` 有求简历、换电话、换微信、约面试，右侧是不合适。选择器与 `inspectGreeting` 的一致 | 交换申请直接复用 `checkFollowup` |
| 在线简历入口 | 会话头部 `A.btn.resume-btn-online`「在线简历」，旁边是 `resume-btn-file`（附件简历，探查的会话里为 `disabled`）。真实鼠标点击后打开 `boss-dialog` 弹层（`dialog-wrap.active` 下带 `new-chat-resume-dialog-main-ui`），简历在 iframe 的大画布里，URL 不变 | 入口按 `resume-btn-online` 唯一定位；附件简历不可用不影响在线简历 |
| 在线简历滚动 | iframe 高 6556 像素，在外层 `resume-detail-wrap` 里真实滚动，画布跟随滚动保持可见。中间位置时画布上沿在视口上方 1 像素，裁剪后高度 2535 而非 2536。样本简历滚到 4020 像素即到底，3 到 4 段可读完 | `ResumeReader.matchesCanvas` 目前要求裁剪高度完全相等，在这里会报「几何已变化」，需要放行这 1 像素 |
| 浮层关闭 | 滚动后按 Esc 关不掉浮层。浮层内 `DIV.close-btn`（视口 2826 宽时在 2521,24 起 60×60，盖在右上角账号区之上）真实鼠标点击可关闭，关闭后画布消失、文档数由 3 变 2 | 读完优先点浮层关闭按钮并验证画布消失，Esc 只作补充；账号区的坐标防护要按类名放行浮层内的关闭按钮 |
| 账号区 | 右上角 `top-profile-logout` 下拉是登录账号菜单。真实鼠标点它会直接跳到个人中心 `/web/chat/user-center` | 任何操作都不得点击右上角账号区；探查脚本曾误点一次，已用 `goto chat` 返回，没有写操作 |
| 搜索入口 | `open-chat` 的搜索入口在当前页面状态下报 `UI_CHANGED`（点击搜索入口后未发现搜索输入框），属既有问题 | 牛人发起链路不依赖搜索，改用列表点击 |
| 页面缩放变化 | 开发后复验时，一次读取执行途中页面缩放被改成 90%（浏览器配置里 `www.zhipin.com` 的站点缩放记录写于当时，此前为默认 100%；推断是真实滚轮发出时 Ctrl 键处于按下状态）。设备像素视口仍是 2826×2536，控件等比缩为 0.9 倍：职位框高 68→61、会话项间距 156→140、简历画布宽 1460→1314，CSS 视口度量变为约 1570×1409。输入守卫在变化后的第一次输入就拒绝（`STALE_OBSERVATION`，映射 `UI_CHANGED`，`effect=none`），失败路径把浮层关掉了；原样重新调用成功，拼接图 1314 宽、内容完整无错位 | 执行期间用户既不能动鼠标，也不能按住 Ctrl。缩放变化不需要代码处理：守卫拒绝后重新调用即可；拼接图宽度随缩放变化属正常 |

## 未验证项（需要写动作授权后补验）

1. 牛人主动会话里「换电话」「换微信」按钮点击后的确认文案与系统回执。按钮已确认存在，点击属于写动作。

## 附录：页面结构摘录（脱敏）

来自 2026-12-18 真机 `DOMSnapshot` 转储。每行是 `标签.class [x,y,w,h] {属性}`。姓名替换为「姓名N」，头像只留摘要，`id` 中的数字置 0，消息与个人资料文本只显示长度。坐标为设备像素，随窗口尺寸变化，只作形状参考。

```
#### 0. 职位框（收起）
DIV.ui-dropmenu.ui-dropmenu-label-arrow.ui-dropmenu-drop-arrow.chat-top-job [436,248,583,68]
  DIV.ui-dropmenu-label [436,248,583,68]
    SPAN.dropmenu-label.chat-select-job [468,263,104,39]
      #text [468,267,104,30] "全部职位"
    I.ui-icon-arrow-down [977,270,24,24]
#### 0. 发起方标签框（收起）
DIV.ui-dropmenu.ui-dropmenu-label-arrow.ui-dropmenu-drop-arrow [1775,126,172,52]
  DIV.ui-dropmenu-label [1775,122,172,56]
    SPAN [1775,134,112,31]
      #text [1775,134,112,31] "牛人发起"
    I.ui-icon-arrow-down [1903,134,28,28]
#### 1. 职位下拉（展开）
DIV.ui-dropmenu.ui-dropmenu-visible.ui-dropmenu-label-arrow.ui-dropmenu-drop-arrow.chat-top-job [436,248,583,68]
  DIV.ui-dropmenu-label [436,248,583,68]
    I.ui-icon-arrow-down [977,270,24,24]
  DIV.ui-dropmenu-list [436,326,583,264]
    DIV [436,338,583,240]
      UL [436,338,583,240] {d-c=00000}
        LI.active [448,338,559,80] {value=-0}
          SPAN [466,363,104,30]
            #text [466,363,104,30] "全部职位"
        LI [448,418,559,80] {value=000000000}
          SPAN [466,443,351,30]
            #text [466,443,351,30] "嵌入式软件工程师 _ 苏州 5-6K"
        LI [448,498,559,80] {value=000000000}
          SPAN [466,523,470,30]
            #text [466,523,470,30] "嵌入式软件工程师（关闭） _ 上海 9-10K"
#### 2. 发起方标签面板（展开）
UL.more-label [1501,196,700,216]
  LI [1541,244,118,68]
    #text [1561,263,78,30] "不合适"
  LI.active [1679,244,144,68]
    #text [1699,263,104,30] "牛人发起"
  LI [1843,244,118,68]
    #text [1863,263,78,30] "我发起"
  LI [1981,244,144,68]
    #text [2001,263,104,30] "道具来源"
  LI [1541,320,92,68]
    #text [1561,339,52,30] "群聊"
#### 3. 会话列表容器祖先链（自 user-list 向上）
DIV.user-list b-scroll-stable [416,392,718,2104]
DIV.user-container [416,392,718,2104]
DIV.chat-user [416,220,720,2276]
DIV.chat-container [416,220,2330,2276]
DIV.chat-box [416,80,2330,2456]
DIV.page-content [336,80,2490,2456]
DIV. [336,80,2490,2456]
DIV.chat-container-private [0,0,2826,2536]
DIV.wrap-v2 wrap-chat-private [0,0,2826,2536]
BODY. [0,0,2826,2536]
HTML. [0,0,2826,2536]
#document. [0,0,2826,2536]
#### 3.1 会话列表项（姓名1）
DIV.geek-item [436,544,678,148] {id=_000000000-0, data-id=000000000-0}
  DIV.figure [456,574,88,88]
    SPAN.badge [456,574,88,88]
      DIV.image-content [456,574,88,88]
        IMG.image-square [456,574,88,88] {src=#97c6f6f3b16f, alt=}
  DIV.text.uid [568,572,526,92]
    DIV.title [568,572,526,92]
      SPAN.time.time-shadow [1030,572,64,42]
        #text [1034,579,60,27] "10:37"
      SPAN.geek-item-top [568,572,462,40]
        SPAN.geek-name [568,572,90,40] {title=姓名N}
          #text [568,575,90,33] "姓名1"
        SPAN.source-job [666,572,192,40] {title=嵌入式软件工程师}
          #text [666,578,192,27] "嵌入式软件工程师"
      DIV.gray [568,622,526,42]
        SPAN.push-text [568,629,96,27]
          #text [568,629,96,27] "<已隐去 4 字>"
#### 3.2 会话列表项（姓名2）
DIV.geek-item [436,700,678,148] {id=_000000000-0, data-id=000000000-0}
  DIV.figure [456,730,88,88]
    SPAN.badge [456,730,88,88]
      DIV.image-content [456,730,88,88]
        IMG.image-square [456,730,88,88] {src=#9064c1bef3ed, alt=}
      SPAN.badge-count.badge-count-common-less [516,724,32,32]
        SPAN [525,724,13,32]
          #text [525,726,13,27] "1"
  DIV.text.uid [568,728,526,92]
    DIV.title [568,728,526,92]
      SPAN.time.time-shadow [1030,728,64,42]
        #text [1034,735,60,27] "10:00"
      SPAN.geek-item-top [568,728,462,40]
        SPAN.geek-name [568,728,60,40] {title=姓名N}
          #text [568,731,60,33] "姓名2"
        SPAN.source-job [636,728,192,40] {title=嵌入式软件工程师}
          #text [636,734,192,27] "嵌入式软件工程师"
      DIV.gray [568,778,526,42]
        SPAN.push-text [568,785,1983,27]
          #text [568,785,1983,27] "<已隐去 97 字>"
#### 3.3 会话列表项（姓名3）
DIV.geek-item [436,856,678,148] {id=_000000000-0, data-id=000000000-0}
  DIV.figure [456,886,88,88]
    SPAN.badge [456,886,88,88]
      DIV.image-content [456,886,88,88]
        IMG.image-square [456,886,88,88] {src=#6d778d196712, alt=}
  DIV.text.uid [568,884,526,92]
    DIV.title [568,884,526,92]
      SPAN.time.time-shadow [1042,884,52,42]
        #text [1046,891,48,27] "昨天"
      SPAN.geek-item-top [568,884,474,40]
        SPAN.geek-name [568,884,90,40] {title=姓名N}
          #text [568,887,90,33] "姓名3"
        SPAN.source-job [666,884,192,40] {title=嵌入式软件工程师}
          #text [666,890,192,27] "嵌入式软件工程师"
      DIV.gray [568,934,526,42]
        SPAN.push-text [568,941,4856,27]
          #text [568,941,4856,27] "<已隐去 258 字>"
#### 4.1 会话头部
DIV.base-info-single-container [1136,220,1550,278]
  DIV.base-info-single-top [1136,220,1550,92]
    DIV.base-info-single-top-detail [1196,244,1430,68]
      DIV.base-info-single-detial [1196,256,1028,44]
        DIV.base-info-item.name-contet [1196,256,150,44]
          SPAN.base-name [1196,256,150,44]
            SPAN.name-container [1196,256,108,41]
            #text [1304,255,10,41] "<已隐去 0 字>"
        DIV.high-light-orange.active-time [1346,256,152,44]
          SPAN [1366,258,112,40]
            #text [1366,262,112,31] "<已隐去 4 字>"
        DIV [1498,256,99,44]
          #text [1518,262,59,31] "<已隐去 3 字>"
        DIV [1597,256,140,44]
          #text [1617,262,100,31] "<已隐去 4 字>"
        DIV [1737,256,96,44]
          #text [1757,262,56,31] "<已隐去 2 字>"
      DIV.resume-btn-content [2224,244,402,68]
        A.btn.resume-btn-online [2244,244,179,68] {d-c=00000}
          #text [2292,263,7,30] "<已隐去 0 字>"
          SPAN [2299,263,104,30]
            #text [2299,263,104,30] "<已隐去 4 字>"
        DIV.not-appropriate-content-warp [2423,244,203,68]
          DIV.btn.resume-btn-file.disabled [2443,244,183,68]
            #text [2495,263,7,30] "<已隐去 0 字>"
            SPAN [2502,263,104,30]
  DIV.base-info-single-main.slide-content [1136,312,1550,186]
    DIV.slide-content-click-content [1136,332,1550,164]
      DIV.content [1156,332,1510,164] {currentdata=[object Object]}
        DIV.experience-content.time-list [1196,364,262,102]
          UL.time-content [1196,364,262,92]
            LI [1230,364,228,36]
            LI [1230,420,228,36]
        DIV.experience-content.detail-list [1458,364,544,102]
          UL.work-content [1458,364,544,92]
            LI [1458,364,544,36]
            LI [1458,420,544,36]
        DIV.position-content [2082,364,544,102]
          DIV.position-item [2082,364,544,36]
            DIV.job-content [2082,364,544,36]
          DIV.position-item.expect [2082,420,544,36]
            SPAN.label [2082,423,78,30]
            #text [2160,423,7,30] "<已隐去 0 字>"
            SPAN.value.job [2167,423,449,30]
    DIV.slide-icon [1875,462,58,36]
#### 4.2 交换操作区 1
DIV.toolbar-box-right [1552,2126,1114,48]
  DIV.operate-exchange-left [1552,2126,575,48]
    DIV.operate-icon-item [1552,2126,134,48] {d-c=00000}
      SPAN.operate-btn [1562,2126,114,48]
        #text [1580,2136,78,30] "求简历"
    DIV.operate-icon-item [1686,2126,134,48] {d-c=00000}
      SPAN.operate-btn [1696,2126,114,48]
        #text [1714,2136,78,30] "换电话"
    DIV.operate-icon-item [1820,2126,134,48] {d-c=00000}
      SPAN.operate-btn [1830,2126,114,48]
        #text [1848,2136,78,30] "换微信"
    DIV.operate-icon-item [1954,2126,173,48]
      DIV.operate-btn [1964,2126,153,48]
        SPAN.interview [1982,2136,117,30]
          #text [2014,2136,85,30] "约面试"
  DIV.operate-exchange-right [2522,2126,134,48]
    DIV.not-fit-wrap [2522,2126,134,48]
      DIV.operate-icon-item [2522,2126,134,48]
        SPAN.operate-btn [2532,2126,114,48]
          #text [2550,2136,78,30] "不合适"
#### 4.3 在线简历按钮 1
DIV.base-info-single-top-detail [1196,244,1430,68]
  DIV.base-info-single-detial [1196,256,1028,44]
    DIV.base-info-item.name-contet [1196,256,150,44]
      SPAN.base-name [1196,256,150,44]
        SPAN.name-container [1196,256,108,41]
        #text [1304,255,10,41] ""
    DIV.high-light-orange.active-time [1346,256,152,44]
      SPAN [1366,258,112,40]
        #text [1366,262,112,31] "<已隐去 4 字>"
    DIV [1498,256,99,44]
      #text [1518,262,59,31] "<已隐去 3 字>"
    DIV [1597,256,140,44]
      #text [1617,262,100,31] "<已隐去 4 字>"
    DIV [1737,256,96,44]
      #text [1757,262,56,31] "<已隐去 2 字>"
  DIV.resume-btn-content [2224,244,402,68]
    A.btn.resume-btn-online [2244,244,179,68] {d-c=00000}
      #text [2292,263,7,30] ""
      SPAN [2299,263,104,30]
        #text [2299,263,104,30] "在线简历"
    DIV.not-appropriate-content-warp [2423,244,203,68]
      DIV.btn.resume-btn-file.disabled [2443,244,183,68]
        #text [2495,263,7,30] ""
        SPAN [2502,263,104,30]
#### 4.4 消息区（前若干子节点）
DIV.conversation-message [1136,498,1550,1608]
  DIV.chat-message-list.is-to-top [1136,468,1538,1638]
    DIV.message-item [1196,468,1418,252]
      DIV.message-time [1196,468,1418,40]
        SPAN.time [1875,474,60,27]
          #text [1875,474,60,27] "10:14"
      DIV.item-resume [1196,548,1418,172]
        DIV.item-system [1196,548,1418,172]
          DIV.message-card-wrap.blue [1645,548,520,172]
    DIV.message-item [1196,760,1418,56]
      DIV.item-system.clearfix [1196,760,1418,56]
        DIV.text [1731,760,348,56]
          SPAN.text-content [1761,774,288,27]
    DIV.message-item [1196,856,1418,312]
      DIV.item-friend.clearfix [1196,856,1418,312]
        DIV.text [1292,856,1134,312]
          SPAN.text-content [1316,876,1076,271]
        DIV.figure [1196,856,72,72]
          DIV.image-content [1196,856,72,72]
    DIV.message-item [1196,1208,1418,392]
      DIV.item-friend.clearfix [1196,1208,1418,392]
        DIV.text [1292,1208,1134,392]
          SPAN.text-content [1316,1228,1078,351]
        DIV.figure [1196,1208,72,72]
          DIV.image-content [1196,1208,72,72]
    DIV.message-item [1196,1640,1418,72]
      DIV.item-friend.clearfix [1196,1640,1418,72]
        DIV.text [1292,1640,1056,72]
          SPAN.text-content [1316,1660,1008,31]
        DIV.figure [1196,1640,72,72]
          DIV.image-content [1196,1640,72,72]
    DIV.message-item [1196,1752,1418,162]
      DIV.message-time [1196,1752,1418,40]
        SPAN.time [1875,1758,60,27]
          #text [1875,1758,60,27] "10:34"
      DIV.item-myself.clearfix [1196,1832,1418,82]
        DIV.text [2228,1832,386,82]
          I.status.status-read [2170,1880,48,34]
          SPAN.text-content [2252,1855,338,31]
    DIV.message-item [1196,1954,1418,72]
      DIV.item-friend.clearfix [1196,1954,1418,72]
        DIV.text [1292,1954,160,72]
          SPAN.text-content [1316,1974,112,31]
        DIV.figure [1196,1954,72,72]
          DIV.image-content [1196,1954,72,72]
#### 5.1 简历浮层 IFRAME 1 祖先链
IFRAME. [329,0,1460,6556]
DIV.resume-detail resume-detail-chat resume-content-wrap iframe-resume-detail [329,0,1468,2536]
DIV.resume-detail-wrap [329,0,2168,2536]
DIV.new-resume-online-main-ui [329,0,2168,2536]
DIV.resume-recommend resume-common-wrap [329,0,2168,2536]
DIV.boss-dialog__body [329,0,2168,2536]
DIV.boss-popup__content [329,0,2168,2536]
DIV.boss-popup__wrapper boss-dialog boss-dialog__wrapper resume-common-dialog search-resume new-chat-resume-dialog-main-ui resume-container [329,0,2168,2536]
DIV.dialog-wrap active [0,0,2826,2536]
BODY.boss-layer__lock-scroll [0,0,2826,2536]
HTML. [0,0,2826,2536]
#document. [0,0,2826,2536]
```
