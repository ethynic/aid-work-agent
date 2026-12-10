/* ==================================================================
   数据源导入优化 · 交互设计稿
   纯静态、无外部依赖，示例数据，不调用接口。双击 index.html 即可打开。
   ================================================================== */
(function () {
  'use strict';

  // ===== 工具 =====
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const $ = (sel, root) => (root || document).querySelector(sel);
  const num = (n) => Number(n).toLocaleString('zh-CN');
  const mark = (n, title) => `<button type="button" class="mark" data-mark="${n}" title="${esc(title || '查看设计说明')}">${n}</button>`;
  const TYPE_LABEL = { text: '文本', integer: '整数', decimal: '小数', date: '日期', boolean: '布尔' };
  const DB_LABEL = { mysql: 'MySQL', postgresql: 'PostgreSQL' };
  const DEFAULT_PORT = { mysql: '3306', postgresql: '5432' };

  let toastTimer = null;
  function toast(message) {
    const el = $('#toast');
    el.textContent = message;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2600);
  }

  const timers = [];
  function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
  function clearTimers() { timers.forEach(clearTimeout); timers.length = 0; }

  const ICON = {
    file: '<svg width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 12h6m-6 3.75h3.75M6.75 21h10.5a2.25 2.25 0 0 0 2.25-2.25V9.75a2.25 2.25 0 0 0-2.25-2.25h-4.5A1.125 1.125 0 0 1 11.625 6.4v-.6a2.25 2.25 0 0 0-2.25-2.25H6.75A2.25 2.25 0 0 0 4.5 6v12.75A2.25 2.25 0 0 0 6.75 21z"/></svg>',
    db: '<svg width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 5.625c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125"/></svg>',
    trash: '<svg width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"/></svg>',
    lock: '<svg width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 1 0-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 0 0 2.25-2.25v-6.75a2.25 2.25 0 0 0-2.25-2.25H6.75a2.25 2.25 0 0 0-2.25 2.25v6.75a2.25 2.25 0 0 0 2.25 2.25Z"/></svg>',
    upload: '<svg width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75z"/></svg>',
    table: '<svg class="empty-hero-icon" fill="none" stroke="currentColor" stroke-width="1.2" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M3.375 19.5h17.25m-17.25 0a1.125 1.125 0 0 1-1.125-1.125M3.375 19.5h7.5a1.125 1.125 0 0 0 1.125-1.125M3.375 19.5V5.625m16.5 13.125V5.625m0 13.125a1.125 1.125 0 0 1-1.125 1.125m0-14.25H3.375m16.5 0c.621 0 1.125.504 1.125 1.125M20.625 4.5H12M3.375 4.5c-.621 0-1.125.504-1.125 1.125M3.375 4.5h7.5M12 4.5v15m0 0h7.125M12 19.5V4.5m0 0H8.25"/></svg>',
  };

  // ===== 问题（现状）与优化点 =====
  const PAINS = [
    { id: 'P1', title: '入口分散，没有引导', detail: '文件入口在「已注册数据表」页的工具栏，数据库入口在另一个页签的连接器行内「导入」。首次使用只能靠空状态的一行文字摸索；数据库导入完成后还要切回第一个页签才能看到结果。', code: 'DataSourceManager.vue:48、:154、:749' },
    { id: 'P2', title: '格式要求后置', detail: '「第一行是表头、不含合并单元格」只在上传后的校验弹框里出现，文件全部不合格时用户已经失败了一次。没有模板，也没有正确示例。', code: 'DataSourceManager.vue:497-499' },
    { id: 'P3', title: '逐张确认、串行入库', detail: '审核弹框一次只显示一张表，每张都要点一次「确认入库」并发一次请求。10 个工作表就是 10 次点击加 10 次等待，没有「全部确认」。', code: 'DataSourceManager.vue:164-221、:818-861' },
    { id: 'P4', title: '审核时看不到数据', detail: '字段表只有列名、语义名、类型、说明和枚举值，不显示样例值（接口已经返回 sample_values），无法判断类型和说明对不对。表名标了必填，但没有校验。', code: 'DataSourceManager.vue:193-213；dataSource.ts:24-31' },
    { id: 'P5', title: '数据库导入没有进度', detail: '「导入选中表」是一个阻塞请求，后端逐表调用 AI 推断，界面只有按钮变灰显示「导入中...」，不能取消。选表弹框只有表名：没有搜索、全选，不标记哪些表已经导入过，看不到表注释，也不能去掉不需要的字段。', code: 'DataSourceManager.vue:392-411、:1520-1537；data_analysis.py:470-522' },
    { id: 'P6', title: '重复表只能事后被告知', detail: '重复表要等入库后才知道，结果是一条 alert；不能更新已有表。「源已失效」的表重新上传也修不好（命中重复后不更新来源），只能删除后重导，丢失可用智能体设置和手工修改。', code: 'schema_saver.py:176-212；DataSourceManager.vue:854' },
    { id: 'P7', title: '关联关系环节不可用', detail: '「自动推断关联」发送的是表 ID 数组，后端读取的是完整表结构，点击必然报「至少需要 2 个 schema」；推断结果也只显示不保存。手动添加要手敲表名和字段名。列表「关联数」统计的 foreign_key 字段没有任何地方写入，恒为 0。', code: 'dataSource.ts:531-546；data_analysis.py:1237-1248；DataSourceManager.vue:719' },
    { id: 'P8', title: '连接器列表信息失真', detail: '状态列恒显示「异常」，已导入表恒为 0：后端列表接口不返回 is_active 和 imported_tables。端口不随数据库类型联动，选 PostgreSQL 时默认仍是 3306。', code: 'data_analysis.py:311；DataSourceManager.vue:142-147、:1403' },
    { id: 'P9', title: '结果反馈靠原生弹窗', detail: '入库完成只是弹框关闭加列表刷新。重复表、保存失败、连接测试结果都用 alert 或 confirm，长流程里被打断，也看不到整批的结果。', code: 'DataSourceManager.vue:757、:854、:1133、:1372' },
    { id: 'P10', title: 'AI 推断拿不到字段说明', detail: '数据库表的字段注释没有送给 AI：推断的输入只有列名、类型和前 10 行样例。语义名称只是把列名重写成另一个英文列名，枚举值只能列出样例里出现过的几个取值，给不出每个取值的含义。提示词里也没有语言规则：写死了「中文描述」和英文蛇形列名，不看租户的默认语言。审核页的枚举值是只读文字，AI 列错了也改不了。', code: 'schema_extractor.py:23-55；data_analysis.py:496-505；DataSourceManager.vue:210-212' },
  ];

  const FIXES = [
    { id: 'F1', pain: 'P1', title: '统一「导入数据」向导', detail: '文件和数据库汇合到同一个向导：① 选择来源 → ② 检查 / 选表 → ③ 审核并入库 → ④ 完成。列表页只保留一个主按钮，空状态直接给出两个入口卡片。', dep: '第一批 · 仅前端' },
    { id: 'F2', pain: 'P2', title: '格式指引前置', detail: '选择来源页常驻一句格式契约，可展开正确示例、下载模板。全部可导入的文件不停下来询问，直接进入审核。', dep: '第一批 · 仅前端' },
    { id: 'F3', pain: 'P3', title: '批量审核，一键入库', detail: '本批全部表在一屏，主按钮「确认入库（N 张）」按顺序逐表调用现有保存接口，逐张可跳过，失败可重试。可用智能体入库前设置一次。', dep: '第一批 · 仅前端' },
    { id: 'F4', pain: 'P4', title: '带样例值审核', detail: '字段表增加「样例值」列；表名为空时停在当前表并标红。', dep: '第一批 · 仅前端' },
    { id: 'F5', pain: 'P5', title: '数据库导入逐表进度', detail: '选表支持搜索（表名和注释）、全选。导入时逐表显示「解析中 → 待审核」，前端把一次大请求拆成逐表调用现有接口，可随时取消。', dep: '第一批 · 仅前端' },
    { id: 'F6', pain: 'P6', title: '重复表提前标出，支持更新', detail: '文件重新上传时，与已注册的表同表名、同来源的，在审核时给出明确选择：跳过，或更新字段（保留可用智能体设置，来源指向新文件）。「源已失效」走同一条路。需要后端补判重预检。', dep: '第二批 · 需后端小改' },
    { id: 'F7', pain: 'P7', title: '关联关系可用', detail: '推断改为发送完整表结构（现有接口已支持），结果进入待确认区，勾选后保存；手动添加改为下拉选择；「关联数」按已保存的关系统计；导入完成时提示推断本批关联。', dep: '第一批 · 仅前端' },
    { id: 'F8', pain: 'P8', title: '连接器信息真实', detail: '切换数据库类型时自动带出默认端口。状态与已导入表数需要后端列表接口补字段。', dep: '第二批 · 需后端小改' },
    { id: 'F10', pain: 'P5', title: '数据库选表与审核：表注释、已导入、删除字段', detail: '表注释跟在表名后，过长时截断、悬浮看全文；已导入的表整行灰显、复选框禁用，不能重复导入；审核时可以删除不需要的字段（主键、外键不能删），删除的不写入元数据。需要后端在表列表接口返回表注释、已导入标记、字段的主外键标记。', dep: '第二批 · 需后端小改' },
    { id: 'F9', pain: 'P9', title: '结果汇总页', detail: '完成页汇总新入库、更新、跳过、失败各多少，失败项可重试；引导下一步（可用智能体、关联关系）。流程中的原生 alert 改为页面内提示。', dep: '第一批 · 仅前端' },
    { id: 'F11', pain: 'P10', title: '语义名称、枚举值按字段说明推断', detail: 'AI 推断时带上字段说明。语义名称按「字段说明 → 列名加样例值 → 原始列名」的顺序推断，推断不出的保留原始列名；枚举值优先从字段说明里提取，值和含义成对保存。审核页标出靠样例值推断的字段；枚举值在小弹窗里逐行填写「值」「含义」。生成的文字跟随租户的默认语言，入库只存这一种语言：中文租户是中文，英文租户是英文；数据库注释、表头、样例值保持原文。需要后端把字段说明送给 AI，并调整推断规则。', dep: '第二批 · 需后端小改' },
  ];
  const fixesOf = (painId) => FIXES.filter((f) => f.pain === painId);
  const painOf = (fixId) => FIXES.find((f) => f.id === fixId).pain;

  // ===== 各场景的设计说明（序号与界面上的圆点一一对应） =====
  const FE = '第一批 · 仅前端';
  const BE = '第二批 · 需后端小改';
  const FE2 = '第二批 · 仅前端';

  const SCENES = [
    { id: 'list-empty', label: '列表页 · 空状态', group: '列表页' },
    { id: 'list', label: '列表页 · 有数据', group: '列表页' },
    { id: 'wizard-source', label: '① 选择来源', group: '导入向导' },
    { id: 'wizard-check', label: '② 检查工作表（文件）', group: '导入向导' },
    { id: 'wizard-pick', label: '② 选择数据表（数据库）', group: '导入向导' },
    { id: 'wizard-review', label: '③ 审核并入库（文件）', group: '导入向导' },
    { id: 'wizard-review-db', label: '③ 审核并入库（数据库）', group: '导入向导' },
    { id: 'wizard-review-existing', label: '③ 审核并入库（含已存在的表）', group: '导入向导' },
    { id: 'wizard-done', label: '④ 完成', group: '导入向导' },
    { id: 'relations', label: '关联关系', group: '导入后' },
  ];

  const NOTES = {
    compare: [
      { t: '怎么看这张图', d: '上面是现有流程，按代码路径逐步画出，红色序号是问题；下面是优化后的流程，绿色序号是对应的优化点。悬停或点击序号，会同时高亮对应项和底部的对照表。' },
      { t: '分两批落地', d: '第一批只改前端，不动后端接口；第二批需要后端做小改动。每一项属于哪一批，见对照表最后一列。' },
      { t: '有三处现状缺陷建议先单独修', d: '关联推断按钮必然报错、列表「关联数」恒为 0、连接器状态恒显示「异常」。改动都很小，不必等这次改版。' },
    ],
    'list-empty': [
      { t: '空状态直接给出两个入口', d: '两张卡片对应两种来源，点击即进入向导的对应分支，不用再在两个页签之间摸索。', tag: FE, pains: ['P1'] },
      { t: '格式要求前置', d: '「可直接导入的表格」常驻在入口下方：一句格式契约、正确示例、下载模板。用户在上传前就知道要求。', tag: FE, pains: ['P2'] },
    ],
    list: [
      { t: '单一主按钮「导入数据」', d: '文件和数据库都从这一个按钮进入向导。原来的「上传 Excel/CSV」和连接器行内的「导入」收拢到这里，「管理关联关系」保持为次要按钮。', tag: FE, pains: ['P1'] },
      { t: '「源已失效」可在行内修复', d: '点「重新上传」进入向导，解析后这张表被识别为已存在，选「更新字段」即可写回新的来源路径，并保留可用智能体设置。现状只能删除后重导。', tag: BE, pains: ['P6'] },
      { t: '「关联数」反映真实关联', d: '改为按已保存的关联关系统计（接口已有，页面加载时取一次），不再读取无人写入的 foreign_key 字段。', tag: FE, pains: ['P7'] },
      { t: '其余保持不变', d: '来源文件下载、可用智能体的链接式按钮、批量设置、编辑、删除的位置和交互都不动。', tag: FE, pains: [] },
    ],
    'wizard-source': [
      { t: '两条来源汇合到同一个向导', d: '① 选择来源 → ② 检查 / 选表 → ③ 审核并入库 → ④ 完成。沿用现有弹框的 xl 尺寸（92vw × 95vh）和 create 模式（点遮罩不关闭，避免长流程误关）。', tag: FE, pains: ['P1'] },
      { t: '上传前就知道格式要求', d: '格式契约常驻在向导底部，可展开正确示例、下载模板。全部可导入的文件不会停下来询问，直接进入审核。', tag: FE, pains: ['P2'] },
      { t: '可多选文件', d: '一次选择多个文件，逐个解析后合并到同一批审核。前端按文件依次调用现有流式上传接口，不需要新接口。', tag: FE2, pains: ['P1'] },
      { t: '数据库来源：选已有连接器，或就地新建', d: '有连接器直接选；没有就点「新建连接器」，在当前向导里弹出原有表单。切换数据库类型时自动带出默认端口。', tag: FE, pains: ['P1', 'P8'] },
    ],
    'wizard-check': [
      { t: '检查并入向导，不再弹第二个框', d: '原「表格结构校验结果」弹框成为向导的第 ② 步，顶部显示文件名，可直接重新选择文件。', tag: FE, pains: ['P2'] },
      { t: '只展开需要决定的表', d: '可导入的工作表折叠成一行。需要确认的自动展开，写明会发生什么，并给出修复后的预览。', tag: FE, pains: ['P9'] },
      { t: '表头行可以改', d: '系统检测到表头在第 3 行时，用户可以点其他行号切换，预览随之更新。现状只能接受或放弃整张表。需要后端在校验事件里附带前 10 行原始数据。', tag: BE, pains: ['P2'] },
      { t: '无法导入的表不影响其他表', d: '写明具体位置、后果和改法（沿用现有文案），默认不勾选；其余工作表照常导入。', tag: FE, pains: ['P2'] },
    ],
    'wizard-pick': [
      { t: '搜索、全选、行数与字段数', d: '现状的选表弹框只有一列复选框和表名，表多的库没法找，只能逐个勾。这里可以按表名或表注释搜索，可以全选未导入的表。', tag: FE, pains: ['P5'] },
      { t: '已导入的表不可再选', d: '已导入的表整行灰显，状态显示「已导入」和导入时间，复选框禁用，不能再次选择，避免同一张表重复入库。要改字段，去「已注册数据表」里编辑。需要后端在表列表接口里附带是否已导入和导入时间。', tag: BE, pains: ['P5'] },
      { t: '表注释跟在表名后', d: '数据库里有表注释的，注释显示在表名后面，一眼能看出这张表是做什么的。注释过长时只显示一部分，鼠标悬浮看全文；没有注释的表不显示。需要后端在表列表接口里返回表注释。', tag: BE, pains: ['P5'] },
      { t: '逐表进度，可停止', d: '进入下一步后逐表显示「解析中 → 待审核」。前端把一次大请求拆成逐表调用现有导入接口，随时可以停止，已完成的不丢。', tag: FE, pains: ['P5'] },
    ],
    'wizard-done': [
      { t: '结果汇总，失败可重试', d: '新入库、更新、跳过、失败各多少，逐表列出结果。示例里放了一条失败记录，用来演示重试入口：只重试失败项，不会重复提交成功的表。', tag: FE, pains: ['P9'] },
      { t: '下一步：可用智能体', d: '本批新表当前对哪些智能体可用，一键打开现有的范围弹框（批量模式）。', tag: FE, pains: ['P9'] },
      { t: '下一步：关联关系', d: '本批有两张以上的表时，提示让 AI 推断表之间的关联，确认后保存。多表分析依赖关联关系，现状导入完成后没有任何提示。', tag: FE, pains: ['P7'] },
    ],
    relations: [
      { t: '推断结果先确认再保存', d: '点「自动推断关联」后，结果进入待确认区，每条带依据，勾选后才保存。默认不勾选：错误的关联会让分析算出错误的数字。', tag: FE, pains: ['P7'] },
      { t: '手动添加改为下拉选择', d: '源表、源字段、目标表、目标字段都从已注册的表里选，不再手敲。', tag: FE, pains: ['P7'] },
      { t: '跨全部表推断', d: '只推断本批的表，前端即可。对全部已注册的表做推断时，建议后端支持按表 ID 读取结构（前端已经在发这个参数），否则前端只能传当前页。', tag: BE, pains: ['P7'] },
    ],
  };
  // 审核页的说明：文件、数据库共用前 4 点，各自的补充点排在后面
  const REVIEW_BASE = [
    { t: '本批全部表在一屏，一键入库', d: '左侧是本批所有表和各自状态，右侧是选中表的字段。主按钮按顺序逐表调用现有保存接口，左侧实时显示结果，失败可重试。', tag: FE, pains: ['P3'] },
    { t: '可用智能体：入库前设置一次', d: '沿用现有规则：默认「全部智能体」，零操作。需要专用时点「更改」，保存后对整批新表生效。因为改为最后一次入库，不再需要「首张入库后锁定」。', tag: FE, pains: ['P3'] },
    { t: '字段表带样例值', d: '接口已经返回 sample_values，现状没有展示。有了样例值，才能判断类型和字段说明是否正确。', tag: FE, pains: ['P4'] },
    { t: '表名必填校验', d: '表名为空时停在当前表并标红，不再允许提交空表名。', tag: FE, pains: ['P4'] },
    { t: '边解析边审核', d: '解析完的表立刻可以审核，不必等整批结束。数据库来源逐表调用接口，仅前端即可；文件来源需要后端在 sheet_done 事件里附带该表的 schema。', tag: BE, pains: ['P5'] },
  ];
  NOTES['wizard-review'] = REVIEW_BASE.concat([
    { t: '语义名称、枚举值由 AI 推断', d: '文件没有字段说明，AI 按表头和样例值推断。表头本身能看懂的（如「订单编号」），语义名称沿用表头；表头是缩写或代号的（如 khmc、sjh），按样例值推断，并在语义名称下方标出来；判断不出的保留原表头。样例值里明显只有少数几种取值的，列为枚举值。枚举值在小弹窗里改：一行一个，「值」「含义」分开填；字段表里只显示一行摘要，枚举值多了也不撑高表格。生成的文字跟随租户的默认语言：租户是英文时，表头是中文，语义名称也是英文（如「订单编号」→ Order ID），表头本身保持原文。', tag: BE, pains: ['P10'] },
  ]);
  NOTES['wizard-review-existing'] = REVIEW_BASE.concat([
    { t: '重复表在入库前就标出', d: '文件重新上传时，与已注册的表同表名、同来源的，左侧标「已存在」，右侧给出两个明确选择，不再等到入库后弹提示。来源文件失效的表点「重新上传」，走的也是这条路。数据库表已导入后不能再选，不涉及这一步。', tag: BE, pains: ['P6'] },
    { t: '跳过，或更新字段', d: '「跳过」保留现有表不动。「更新字段」用最新结构覆盖字段和说明，可用智能体设置保持不变，来源指向这次上传的文件。差异表列出新增的字段。', tag: BE, pains: ['P6'] },
  ]);
  NOTES['wizard-review-db'] = REVIEW_BASE.slice(0, 4).concat([
    { t: '逐表进度，可停止、可继续', d: '数据库来源由前端逐表调用现有导入接口：解析完一张就能审核一张，随时可以停止，已完成的表不受影响；点「继续解析」从停下的地方接着处理。现状是一个请求阻塞到全部解析完，中途只能干等或关掉页面。', tag: FE, pains: ['P5'] },
    { t: '每个字段最前面有删除图标', d: '审核数据库表时，字段表每个字段的最前面就是删除图标，点一下把这个字段从这张表里删掉，不写入元数据，不用再打开别的窗口。删掉的字段列在字段表上方，可以逐个撤销或全部恢复。主键、外键字段显示为锁，不能删除，悬浮写明原因。需要后端在表列表接口返回字段的主外键标记。', tag: BE, pains: ['P5'] },
    { t: '语义名称、枚举值由 AI 推断', d: 'AI 推断时带上数据库的字段说明。语义名称先从字段说明里提炼（如「明细状态：0-正常，1-已取消」提炼为「明细状态」）；没有字段说明的，按列名和样例值推断；都判断不出的保留原始列名。枚举值优先从字段说明里提取，值和含义成对保存（0=正常、1=已取消），分析时才知道每个取值是什么意思。没有字段说明、靠样例值推断的字段，在语义名称下方标出来，方便重点核对。枚举值在小弹窗里改：一行一个，「值」「含义」分开填；字段表里只显示一行摘要，枚举值多了也不撑高表格。AI 生成的文字跟随租户的默认语言，入库只存这一种语言：中文租户输出中文，英文租户输出英文；数据库的注释、表头、样例值保持原文，不翻译。界面文案仍按操作者自己的界面语言显示。顶栏可以切换，模拟默认语言不同的租户，对比同一条注释的结果。需要后端把字段说明送给 AI，加一句语言规则（语言取租户的默认语言）。', tag: BE, pains: ['P10'] },
  ]);

  // ===== 演示数据 =====
  // AI 生成的文字跟随租户的默认语言：下面按中文租户写，en 是英文租户下的推断结果（顶栏可切换模拟）。
  // 原始数据（列注释、表头、样例值）不随语言变化。
  const en = (sem, enumValues, desc) => ({ sem, enum: enumValues || [], desc: desc || '' });

  // 文件来源：表头是原始列名。ai = { sem 语义名称，source 依据（header 表头 / sample 样例值 / none 判断不出），en 英文租户下的结果 }
  const col = (name, data_type, description, sample_values, enum_values, ai) => {
    const a = ai || {};
    return {
      name, data_type, description,
      semantic_name: a.sem || name, sem_source: a.source || 'header',
      sample_values: sample_values || [], enum_values: enum_values || [],
      en: Object.assign({ sem: name, desc: description, enum: enum_values || [] }, a.en),
    };
  };

  const SCHEMAS = {
    销售明细: {
      table: 'nov_sales_detail', desc: '2026 年 11 月的销售订单明细，每行对应一个订单行。', descEn: 'Sales order lines for November 2026, one row per order line.',
      columns: [
        col('订单编号', 'text', '订单唯一编号', ['SO-20261101-0031', 'SO-20261101-0032'], [], { en: en('Order ID', null, 'Unique order ID') }),
        col('下单日期', 'date', '订单下单日期', ['2026-11-01', '2026-11-02'], [], { en: en('Order Date', null, 'Order placement date') }),
        col('客户名称', 'text', '下单客户全称', ['杭州明达科技有限公司', '宁波华拓实业有限公司'], [], { en: en('Customer Name', null, 'Full name of the ordering customer') }),
        col('产品名称', 'text', '订单包含的产品名称', ['高精度无缝钢管 DN50', '镀锌管 DN80'], [], { en: en('Product Name', null, 'Product included in the order') }),
        col('数量', 'integer', '订单采购数量（件）', ['120', '48'], [], { en: en('Quantity', null, 'Quantity ordered (units)') }),
        col('单价', 'decimal', '含税单价（元 / 件）', ['5,860.00', '6,120.00'], [], { en: en('Unit Price', null, 'Unit price incl. tax (CNY per unit)') }),
        col('金额', 'decimal', '订单总金额（元）', ['703,200.00', '293,760.00'], [], { en: en('Amount', null, 'Total order amount (CNY)') }),
        col('销售区域', 'text', '客户所属销售大区', ['华东', '华中'], ['华东', '华中', '华南', '华北', '西南'], { en: en('Sales Region', ['East China', 'Central China', 'South China', 'North China', 'Southwest'], 'Sales region of the customer') }),
      ],
    },
    客户信息: {
      table: 'nov_customer_info', desc: '截至 2026 年 11 月的客户主数据。', descEn: 'Customer master data as of November 2026.',
      columns: [
        col('客户编号', 'text', '客户唯一编号', ['C-100231', 'C-100232'], [], { en: en('Customer ID', null, 'Unique customer ID') }),
        col('khmc', 'text', '客户全称', ['杭州明达科技有限公司', '宁波华拓实业有限公司'], [], { sem: '客户名称', source: 'sample', en: en('Customer Name', null, 'Full customer name') }),
        col('所属行业', 'text', '客户主营行业', ['制造业', '建筑业'], ['制造业', '建筑业', '批发和零售业', '交通运输业'], { en: en('Industry', ['Manufacturing', 'Construction', 'Wholesale and retail', 'Transportation'], "Customer's primary industry") }),
        col('联系人', 'text', '主要联系人姓名', ['王莉', '周建军'], [], { en: en('Contact', null, 'Name of the primary contact') }),
        col('sjh', 'text', '联系人手机号', ['138****0921', '139****3376'], [], { sem: '手机号', source: 'sample', en: en('Mobile Number', null, "Contact's mobile number") }),
        col('省份', 'text', '客户注册地所在省份', ['浙江省', '浙江省'], [], { en: en('Province', null, 'Province where the customer is registered') }),
      ],
    },
    区域目标: {
      table: 'nov_region_target', desc: '各销售大区的月度销售目标。', descEn: 'Monthly sales targets by sales region.',
      columns: [
        col('月份', 'date', '目标所属月份（仅到月）', ['2026-11-01', '2026-12-01'], [], { en: en('Month', null, 'Target month (month only)') }),
        col('销售区域', 'text', '销售大区', ['华东', '华中'], ['华东', '华中', '华南', '华北', '西南'], { en: en('Sales Region', ['East China', 'Central China', 'South China', 'North China', 'Southwest'], 'Sales region') }),
        col('目标金额', 'decimal', '月度销售目标（元）', ['12,000,000.00', '8,500,000.00'], [], { en: en('Target Amount', null, 'Monthly sales target (CNY)') }),
        col('负责人', 'text', '大区销售负责人', ['陈志远', '李慧'], [], { en: en('Owner', null, 'Regional sales owner') }),
      ],
    },
    运费明细: {
      table: 'nov_freight_detail', desc: '华东区 2026 年 11 月的物流运费明细。', descEn: 'Freight details for East China, November 2026.',
      columns: [
        col('运单号', 'text', '物流运单编号', ['SF1388220110001', 'DB9920110088'], [], { en: en('Waybill No.', null, 'Logistics waybill number') }),
        col('发货日期', 'date', '发货日期', ['2026-11-03', '2026-11-04'], [], { en: en('Ship Date', null, 'Shipping date') }),
        col('承运商', 'text', '承运物流公司', ['顺丰速运', '德邦物流'], ['顺丰速运', '德邦物流', '中通快递'], { en: en('Carrier', ['SF Express', 'Deppon Express', 'ZTO Express'], 'Logistics company') }),
        col('目的地', 'text', '收货城市', ['杭州市', '南京市'], [], { en: en('Destination', null, 'Delivery city') }),
        col('重量(kg)', 'decimal', '计费重量（千克）', ['86.5', '132.0'], [], { en: en('Weight (kg)', null, 'Billable weight (kg)') }),
        col('运费', 'decimal', '含税运费（元）', ['468.20', '630.00'], [], { en: en('Freight', null, 'Freight incl. tax (CNY)') }),
        col('结算状态', 'text', '与承运商的对账状态', ['已对账', '待确认'], ['已对账', '待确认'], { en: en('Settlement Status', ['Reconciled', 'Pending'], 'Reconciliation status with the carrier') }),
      ],
    },
    承运商结算: {
      table: 'nov_carrier_settlement', desc: '华东区 2026 年 11 月各承运商的月度结算。', descEn: 'Monthly settlements with each carrier for East China, November 2026.',
      columns: [
        col('结算单号', 'text', '结算单编号', ['JS-2611-001', 'JS-2611-002'], [], { en: en('Settlement No.', null, 'Settlement number') }),
        col('承运商', 'text', '承运物流公司', ['顺丰速运', '德邦物流'], ['顺丰速运', '德邦物流', '中通快递'], { en: en('Carrier', ['SF Express', 'Deppon Express', 'ZTO Express'], 'Logistics company') }),
        col('结算月份', 'date', '结算所属月份（仅到月）', ['2026-11-01', '2026-11-01'], [], { en: en('Settlement Month', null, 'Settlement month (month only)') }),
        col('票数', 'integer', '当月结算运单数', ['128', '76'], [], { en: en('Bill Count', null, 'Waybills settled in the month') }),
        col('应付金额', 'decimal', '应付含税金额（元）', ['46,820.00', '21,305.50'], [], { en: en('Payable Amount', null, 'Amount payable incl. tax (CNY)') }),
        col('状态', 'text', '结算单状态', ['已对账', '待确认'], ['已对账', '待确认'], { en: en('Status', ['Reconciled', 'Pending'], 'Settlement status') }),
      ],
    },
    // 「源已失效」修复场景：重新上传的文件里的两个工作表
    报价明细: {
      table: 'q3_supplier_price', desc: '供应商三季度报价明细。', descEn: 'Supplier quotation details for Q3.',
      columns: [
        col('quote_id', 'text', '报价单号（主键）', ['QT-26701', 'QT-26702'], [], { en: en('quote_id', null, 'Quotation No. (primary key)') }),
        col('supplier_name', 'text', '供应商名称', ['江苏恒钢物资有限公司', '浙江宏远钢铁贸易公司'], [], { en: en('supplier_name', null, 'Supplier name') }),
        col('material_name', 'text', '物料名称', ['高精度无缝钢管 DN50', '镀锌管 DN80'], [], { en: en('material_name', null, 'Material name') }),
        col('unit_price', 'decimal', '含税单价（元）', ['5,860.00', '6,120.00'], [], { en: en('unit_price', null, 'Unit price incl. tax (CNY)') }),
        col('quote_date', 'date', '报价日期', ['2026-07-03', '2026-07-18'], [], { en: en('quote_date', null, 'Quotation date') }),
        col('quote_valid_to', 'date', '报价有效期至', ['2026-09-30', '2026-09-30'], [], { en: en('quote_valid_to', null, 'Quotation valid until') }),
      ],
      newColumns: ['quote_valid_to'],
    },
    报价审批记录: {
      table: 'q3_quote_approval', desc: '报价审批记录。', descEn: 'Quotation approval records.',
      columns: [
        col('approval_id', 'text', '审批单号（主键）', ['SP-2611-01', 'SP-2611-02'], [], { en: en('approval_id', null, 'Approval No. (primary key)') }),
        col('quote_id', 'text', '报价单号', ['QT-26701', 'QT-26702'], [], { en: en('quote_id', null, 'Quotation No.') }),
        col('approver', 'text', '审批人', ['陈海', '吴敏'], [], { en: en('approver', null, 'Approver') }),
        col('approval_status', 'text', '审批结果', ['已通过', '已驳回'], ['已通过', '已驳回', '审批中'], { en: en('approval_status', ['Approved', 'Rejected', 'In review'], 'Approval result') }),
        col('approval_time', 'date', '审批时间', ['2026-11-04 10:20:00', '2026-11-04 15:42:00'], [], { en: en('approval_time', null, 'Approval time') }),
      ],
    },
  };

  const FILES = {
    standard: {
      key: 'standard', name: '2026年11月销售数据.xlsx', size: '286 KB',
      menu: '标准文件：2026年11月销售数据.xlsx（3 个工作表，全部可导入）',
      sheets: [
        { name: '销售明细', verdict: 'ok', cols: 8, rows: 1284 },
        { name: '客户信息', verdict: 'ok', cols: 6, rows: 326 },
        { name: '区域目标', verdict: 'ok', cols: 4, rows: 32 },
      ],
    },
    tricky: {
      key: 'tricky', name: '华东区物流对账表.xlsx', size: '1.4 MB',
      menu: '含问题工作表：华东区物流对账表.xlsx（1 张可导入、1 张需确认、1 张无法导入）',
      sheets: [
        { name: '运费明细', verdict: 'ok', cols: 7, rows: 2156, warnings: ['「运费」列：3 个值已自动换算（单位/货币/百分比/日期）'] },
        {
          name: '承运商结算', verdict: 'fixable', cols: 6, rows: 488, headerRow: 3, merged: 4,
          issues: ['检测到表头在第 3 行：第 1~2 行将被视为说明行丢弃。', '数据区存在 4 处合并单元格，导入时自动把合并值填充到覆盖的每个单元格（不会丢失数据）。'],
          raw: [
            ['华东区 2026 年 11 月承运商结算表', '', '', '', '', ''],
            ['统计口径：按签收日期；金额含税', '', '', '', '', ''],
            ['结算单号', '承运商', '结算月份', '票数', '应付金额', '状态'],
            ['JS-2611-001', '顺丰速运', '2026-11', '128', '¥46,820.00', '已对账'],
            ['JS-2611-002', '德邦物流', '2026-11', '76', '¥21,305.50', '待确认'],
            ['JS-2611-003', '中通快递', '2026-11', '240', '¥9,870.00', '已对账'],
          ],
        },
        {
          name: '汇总', verdict: 'error', cols: 5,
          issues: ['表头行（第 2 行）存在合并单元格。合并单元格会让 AI 无法判断该列归属，数据会算错。请取消该行合并，每列填写独立的表头名称后重新上传。'],
        },
      ],
    },
    repair: {
      key: 'repair', name: '供应商三季度报价.xls', size: '96 KB',
      menu: '重新上传：供应商三季度报价.xls（与已失效的表同名同源，演示「已存在」）',
      sheets: [
        { name: '报价明细', verdict: 'ok', cols: 6, rows: 640 },
        { name: '报价审批记录', verdict: 'ok', cols: 5, rows: 212 },
      ],
    },
  };

  // 数据库表的物理结构与 AI 推断结果。
  // 字段：name / type / comment（数据库里的字段说明，可能没有，原文不翻译）/ key（pk = 主键，fk = 外键）。
  // AI 推断：sem 语义名称（默认取字段说明）、desc 说明（默认与字段说明相同）、samples 样例值、enum 枚举值（有含义的写成「值=含义」）、
  // en 是英文租户下的结果（没有单独写的与中文租户相同，比如原始列名）。
  // source 是推断依据：有字段说明的是 comment；没有字段说明时，sem 与列名不同表示按列名和样例值推断出来（sample），相同表示推断不出（none）。
  const dc = (name, type, comment, key, ai) => {
    const a = ai || {};
    const sem = a.sem !== undefined ? a.sem : (comment || name);
    const desc = a.desc !== undefined ? a.desc : comment;
    const enumValues = a.enum || [];
    const e = a.en || {};
    return {
      name, type, comment, key: key || '', sem, desc, samples: a.samples || [], enum: enumValues,
      source: sem === name ? 'none' : (comment ? 'comment' : 'sample'),
      en: { sem: e.sem || sem, desc: e.desc || desc, enum: e.enum || enumValues },
    };
  };
  const ts = 'timestamp';
  const DB_TABLES = [
    {
      name: 'customers', rows: 3208, importedAt: '2026-11-05 14:20', registeredCols: 9,
      comment: '客户主数据：付费客户与企业客户的档案，联系人以最近一次回访为准',
      columns: [dc('customer_id', 'varchar(32)', '客户编号', 'pk'), dc('customer_name', 'varchar(128)', '客户全称'), dc('customer_level', 'varchar(8)', '客户等级：A / B / C', '', { sem: '客户等级', enum: ['A', 'B', 'C'] }), dc('industry', 'varchar(64)', '所属行业'), dc('contact_name', 'varchar(32)', '主要联系人'), dc('contact_phone', 'varchar(20)', '联系电话'), dc('province', 'varchar(32)', '省份'), dc('credit_limit', 'numeric(14,2)', '信用额度'), dc('created_at', ts, '建档时间'), dc('updated_at', ts, '最后更新时间')],
    },
    {
      name: 'order_items', rows: 402110,
      comment: '订单明细：每个订单包含的产品、数量与成交价',
      columns: [
        dc('order_item_id', 'bigint', '订单明细号', 'pk', { samples: ['9007199254740113', '9007199254740114'], en: en('Order Line ID') }),
        dc('order_id', 'varchar(32)', '订单编号，关联 orders.order_id', 'fk', { sem: '订单编号', samples: ['SO-20261101-0031', 'SO-20261101-0032'], en: en('Order ID') }),
        dc('product_id', 'varchar(32)', '产品编号，关联 products.product_id', 'fk', { sem: '产品编号', samples: ['P-000318', 'P-000322'], en: en('Product ID') }),
        dc('quantity', 'integer', '购买数量', '', { samples: ['120', '48'], en: en('Quantity') }),
        dc('unit_price', 'numeric(12,2)', '成交单价', '', { samples: ['5860.00', '6120.00'], en: en('Unit Price') }),
        dc('discount', 'numeric(5,2)', '折扣率（0~1）', '', { sem: '折扣率', samples: ['0.95', '1.00'], en: en('Discount Rate') }),
        // 枚举值的含义写在字段说明里：AI 把值和含义成对提取出来（含义用租户语言）
        dc('item_status', 'varchar(16)', '明细状态：0-正常，1-已取消，2-已退货', '', { sem: '明细状态', samples: ['0', '2'], enum: ['0=正常', '1=已取消', '2=已退货'], en: en('Item Status', ['0=Normal', '1=Cancelled', '2=Returned']) }),
        // 数据库里没有字段说明：AI 按列名和样例值推断，说明也由 AI 用租户语言写
        dc('created_at', ts, '', '', { sem: '创建时间', desc: '记录创建时间', samples: ['2026-11-03 09:12:40', '2026-11-05 16:40:02'], en: en('Created Time', null, 'Record creation time') }),
        // 既没有字段说明，样例值也是空的：推断不出，保留原始列名
        dc('ext1', 'varchar(64)', '', '', { samples: [] }),
      ],
    },
    {
      name: 'orders', rows: 128450, importedAt: '2026-11-05 14:18',
      comment: '订单主表：只含已提交的订单，草稿在 order_drafts',
      columns: [dc('order_id', 'varchar(32)', '订单编号', 'pk'), dc('customer_id', 'varchar(32)', '客户编号，关联 customers.customer_id', 'fk', { sem: '客户编号' }), dc('order_no', 'varchar(40)', '业务订单号'), dc('order_status', 'varchar(16)', '订单状态'), dc('pay_type', 'varchar(16)', '支付方式'), dc('total_amount', 'numeric(14,2)', '订单金额'), dc('discount_amount', 'numeric(14,2)', '优惠金额'), dc('pay_time', ts, '支付时间'), dc('channel', 'varchar(16)', '下单渠道'), dc('sales_region', 'varchar(32)', '销售区域'), dc('created_at', ts, '创建时间'), dc('updated_at', ts, '最后更新时间')],
    },
    {
      name: 'products', rows: 860,
      comment: '产品主数据',
      columns: [dc('product_id', 'varchar(32)', '产品编号', 'pk', { samples: ['P-000318', 'P-000322'], en: en('Product ID') }), dc('product_name', 'varchar(128)', '产品名称', '', { samples: ['高精度无缝钢管 DN50', '镀锌管 DN80'], en: en('Product Name') }), dc('category', 'varchar(32)', '产品分类', '', { samples: ['管材', '管材'], en: en('Category') }), dc('unit', 'varchar(8)', '计量单位', '', { samples: ['件', '件'], en: en('Unit') }), dc('list_price', 'numeric(12,2)', '目录价', '', { samples: ['6200.00', '6500.00'], en: en('List Price') }), dc('is_active', 'boolean', '是否在售', '', { samples: ['true', 'true'], en: en('Active') })],
    },
    {
      name: 'refund_requests', rows: 1592,
      comment: '退款申请：按订单维度记录，一个订单可以有多条',
      columns: [
        dc('refund_id', 'varchar(32)', '退款单号', 'pk', { samples: ['RF-2611-0031', 'RF-2611-0032'], en: en('Refund ID') }),
        dc('order_id', 'varchar(32)', '订单编号，关联 orders.order_id', 'fk', { sem: '订单编号', samples: ['SO-20261101-0031', 'SO-20261101-0032'], en: en('Order ID') }),
        dc('refund_type', 'varchar(16)', '退款类型：仅退款 / 退货退款', '', { sem: '退款类型', samples: ['仅退款', '退货退款'], enum: ['仅退款', '退货退款'], en: en('Refund Type', ['Refund only', 'Return and refund']) }),
        dc('refund_amount', 'numeric(14,2)', '申请退款金额', '', { samples: ['1,280.00', '460.00'], en: en('Requested Refund Amount') }),
        // 字段说明只有「原因编码」，没写每个编码的含义：AI 不会乱列枚举值
        dc('reason_code', 'varchar(16)', '原因编码', '', { samples: ['R01', 'R03'], en: en('Reason Code') }),
        dc('reason_desc', 'varchar(255)', '原因描述', '', { samples: ['尺寸不符', '发货延迟'], en: en('Reason Description') }),
        dc('status', 'varchar(16)', '状态：0-待审核，1-已通过，2-已驳回', '', { sem: '状态', samples: ['0', '1'], enum: ['0=待审核', '1=已通过', '2=已驳回'], en: en('Status', ['0=Pending', '1=Approved', '2=Rejected']) }),
        dc('approver_id', 'varchar(32)', '审批人工号', '', { samples: ['E-1024', 'E-1088'], en: en('Approver ID') }),
        dc('created_at', ts, '申请时间', '', { samples: ['2026-11-06 10:02:15', '2026-11-07 15:44:30'], en: en('Request Time') }),
        dc('updated_at', ts, '最后更新时间', '', { samples: ['2026-11-08 09:30:00', '2026-11-08 11:20:41'], en: en('Last Updated Time') }),
      ],
    },
    {
      name: 'regions', rows: 34,
      comment: '区域字典表',
      columns: [dc('region_id', 'varchar(8)', '区域编号', 'pk', { samples: ['R-01', 'R-02'], en: en('Region ID') }), dc('region_name', 'varchar(32)', '区域名称', '', { samples: ['华东', '华中'], en: en('Region Name') }), dc('manager_id', 'varchar(16)', '区域负责人工号', '', { samples: ['E-1024', 'E-1088'], en: en('Manager ID') }), dc('is_active', 'boolean', '是否启用', '', { samples: ['true', 'true'], en: en('Active') })],
    },
    {
      name: 'supplier_quotations', rows: 2046,
      comment: '供应商报价：同一物料、同一供应商保留全部历史报价，分析时按 valid_from 取有效期内的最新一条；unit_price 为含税价，币种见 currency 字段',
      columns: [dc('quotation_id', 'bigint', '报价记录号', 'pk', { en: en('Quotation ID') }), dc('supplier_id', 'varchar(32)', '供应商编号，关联 suppliers.supplier_id', 'fk', { sem: '供应商编号', en: en('Supplier ID') }), dc('material_code', 'varchar(32)', '物料编码', '', { samples: ['M-50031', 'M-50042'], en: en('Material Code') }), dc('material_name', 'varchar(128)', '物料名称', '', { samples: ['高精度无缝钢管 DN50', '镀锌管 DN80'], en: en('Material Name') }), dc('qty', 'integer', '报价数量（起报价）', '', { sem: '报价数量', samples: ['50', '100'], en: en('Quoted Quantity') }), dc('unit_price', 'numeric(12,2)', '含税单价', '', { samples: ['5,860.00', '6,120.00'], en: en('Unit Price') }), dc('tax_rate', 'numeric(5,2)', '税率', '', { samples: ['0.13', '0.13'], en: en('Tax Rate') }), dc('currency', 'char(3)', '币种', '', { samples: ['CNY', 'USD'], en: en('Currency') }), dc('valid_from', 'date', '报价生效日', '', { samples: ['2026-07-01', '2026-08-01'], en: en('Valid From') }), dc('valid_to', 'date', '报价截止日', '', { samples: ['2026-07-31', '2026-08-31'], en: en('Valid To') }), dc('created_at', ts, '创建时间', '', { samples: ['2026-06-28 14:10:05', '2026-07-26 09:32:48'], en: en('Created Time') })],
    },
    {
      name: 'warehouses', rows: 18, desc: '仓库主数据', descEn: 'Warehouse master data',
      columns: [
        dc('warehouse_id', 'varchar(16)', '仓库编号', 'pk', { samples: ['WH-01', 'WH-02'], en: en('Warehouse ID') }),
        dc('warehouse_name', 'varchar(64)', '仓库名称', '', { samples: ['杭州中心仓', '宁波前置仓'], en: en('Warehouse Name') }),
        dc('address', 'varchar(255)', '仓库地址', '', { samples: ['杭州市萧山区红垦路 8 号', '宁波市镇海区骆驼街道'], en: en('Address') }),
        dc('capacity', 'integer', '库容（托）', '', { samples: ['12000', '4800'], en: en('Capacity (pallets)') }),
        // 没有字段说明：AI 按列名和样例值推断
        dc('is_default', 'boolean', '', '', { sem: '是否默认仓', desc: '是否为默认发货仓', samples: ['false', 'true'], en: en('Default Warehouse', null, 'Whether this is the default shipping warehouse') }),
        dc('updated_at', ts, '最后更新时间', '', { en: en('Last Updated Time') }),
      ],
    },
  ];

  const LIST_ROWS = [
    { id: 1, name: 'nov_sales_detail', source: '2026年11月销售数据.xlsx', kind: 'file', status: 'available', scope: 'all', fields: 8, relations: 2, created: '2026-12-05 16:42' },
    { id: 2, name: 'nov_customer_info', source: '2026年11月销售数据.xlsx', kind: 'file', status: 'available', scope: 'all', fields: 6, relations: 1, created: '2026-12-05 16:42' },
    { id: 3, name: 'nov_region_target', source: '2026年11月销售数据.xlsx', kind: 'file', status: 'available', scope: 'all', fields: 4, relations: 1, created: '2026-12-05 16:42' },
    { id: 4, name: 'customers', source: '订单库（生产只读）› customers', kind: 'db', status: 'available', scope: 'all', fields: 9, relations: 1, created: '2026-11-05 14:20' },
    { id: 5, name: 'orders', source: '订单库（生产只读）› orders', kind: 'db', status: 'available', scope: 'specified', scopeLabel: '销售助手 +1', fields: 12, relations: 2, created: '2026-11-05 14:18' },
    { id: 6, name: 'q3_supplier_price', source: '供应商三季度报价.xls', kind: 'file', status: 'missing', scope: 'specified', scopeLabel: '销售分析师', fields: 5, relations: 0, created: '2026-10-12 09:15' },
    { id: 7, name: 'oct_sales_summary', source: '10月销售数据.xlsx', kind: 'file', status: 'available', scope: 'all', fields: 4, relations: 0, created: '2026-11-03 10:02' },
  ];

  const AGENTS = [
    { id: 'a1', name: '销售助手' }, { id: 'a2', name: '销售分析师' }, { id: 'a3', name: '财务分析助手' },
    { id: 'a4', name: '客服助手' }, { id: 'a5', name: '招聘助手' }, { id: 'a6', name: '数据周报助手' },
  ];

  const REL_CANDIDATE_POOL = [
    { from: 'nov_sales_detail.customer_name', to: 'nov_customer_info.customer_name', type: '多对一', reason: '两表都有客户名称，客户信息中唯一。销售明细没有客户编号列，只能按名称关联。' },
    { from: 'nov_sales_detail.sales_region', to: 'nov_region_target.sales_region', type: '多对一', reason: '区域字段同名，区域目标中「月份 + 销售区域」唯一。' },
    { from: 'nov_sales_detail.customer_name', to: 'customers.customer_name', type: '多对一', reason: '客户主数据中名称唯一。与客户信息表的两个候选只能二选一，请确认以哪张表为准。' },
    { from: 'oct_sales_summary.sales_region', to: 'nov_region_target.sales_region', type: '多对一', reason: '区域字段同名。10 月汇总表没有月份列，关联后需按表名区分月份。' },
    { from: 'order_items.order_id', to: 'orders.order_id', type: '多对一', reason: 'order_items.order_id 是「表名 + _id」形式，对应订单表主键。' },
    { from: 'order_items.product_id', to: 'products.product_id', type: '多对一', reason: '列名与产品表主键相同，取值形态一致（P-000318）。' },
    { from: 'nov_freight_detail.carrier', to: 'nov_carrier_settlement.carrier', type: '多对一', reason: '承运商名称相同，结算表中「承运商 + 结算月份」唯一。' },
  ];
  const REL_SAVED_INIT = [
    { id: 'r1', from: 'customers.customer_id', to: 'orders.customer_id', type: '一对多', origin: '自动推断 · 2026-11-05' },
  ];

  // ===== 状态 =====
  const state = {
    view: 'compare', scene: 'compare', runId: 0,
    // 模拟的租户默认语言：AI 生成的文字跟随它变化（zh-CN / en），原始数据不变
    lang: 'zh-CN',
    step: 1, source: null, file: null, sheetSel: {}, sheetOpen: {}, headerRow: {}, sampleMenuOpen: false, fmtOpen: false,
    connectorId: 'c1', connectors: [
      { id: 'c1', name: '订单库（生产只读）', db: 'postgresql', host: '10.0.8.21', port: 5432, database: 'order_center' },
      { id: 'c2', name: '营销活动库', db: 'mysql', host: '10.0.8.35', port: 3306, database: 'marketing' },
    ],
    picked: [], pickQuery: '',
    // 审核页正在添加枚举值的字段：{ key, index }
    enumDraft: null,
    // 审核页删除的数据库表字段（不写入元数据）：{ 表名: [字段名] }
    excluded: {},
    connectorModal: false, nc: null,
    batch: [], activeKey: null, saving: false,
    scope: { choice: 'all', ids: [] }, scopeModal: false, scopeDraft: null,
    relCandidates: [], relSaved: REL_SAVED_INIT.slice(), relNextId: 2, relInferring: false, relFromBatch: false, relFromWizard: false, relManual: {},
  };

  // ===== 流程对比 =====
  function flowStep(title, desc, chips, extra) {
    return `<div class="fstep ${extra || ''}" data-chips="${chips.join(' ')}"><span class="fstep-title">${esc(title)}</span>${desc ? `<span class="fstep-desc">${esc(desc)}</span>` : ''}${chips.length ? `<span class="chip-row">${chips.map((c) => `<button type="button" class="chip ${c[0] === 'P' ? 'chip-pain' : 'chip-fix'}" data-chip="${c}">${c}</button>`).join('')}</span>` : ''}</div>`;
  }
  const arrow = () => '<span class="farrow" aria-hidden="true">→</span>';
  const branch = (text) => `<span class="fbranch">${esc(text)}</span>`;

  function renderCompare() {
    const flowNow = `
      <div class="lane lane-now">
        <div class="lane-head"><span class="badge lane-tag">现状</span><h2>现有导入流程</h2><span class="lane-sub">按前端页面与后端接口的实际代码路径梳理</span></div>
        <div class="flow">
          <div class="flow-row"><div class="flow-src">Excel / CSV</div>
            ${flowStep('上传 Excel/CSV', '系统文件框，一次一个文件', ['P1'])}${arrow()}
            ${flowStep('进度弹框', '上传、结构校验', [])}${arrow()}
            ${flowStep('AI 逐表推断', '每个工作表调用一次', [])}${arrow()}
            ${flowStep('Schema 审核', '弹框一次一张，看不到样例值', ['P3', 'P4'], 'is-modal')}${arrow()}
            ${flowStep('确认入库 × N', '每张一次点击、一次请求', ['P9'])}${arrow()}
            ${flowStep('列表刷新', '没有结果汇总', [])}
          </div>
          <div class="flow-row"><div class="flow-src">存在可修复的表</div>
            ${branch('暂停推断')}${flowStep('校验结果', '弹框里勾选后才能继续；格式要求到这时才出现', ['P2'], 'is-modal')}${arrow()}<span class="fstep-desc">回到 AI 逐表推断</span>
          </div>
          <div class="flow-row"><div class="flow-src">全部无法导入</div>
            ${branch('中断')}${flowStep('校验结果', '弹框只能取消，改完文件重新上传', ['P2'], 'is-modal')}
          </div>
          <div class="flow-row"><div class="flow-src">数据库表</div>
            ${flowStep('连接器页签', '先切到「数据连接器」', ['P1'])}${arrow()}
            ${flowStep('新建连接器', '7 个字段，端口不联动', ['P8'], 'is-modal')}${arrow()}
            ${flowStep('连接器列表', '状态恒「异常」，已导入表恒 0', ['P8'])}${arrow()}
            ${flowStep('行内「导入」', '选表弹框只有表名：无搜索、不标记已导入', ['P5'], 'is-modal')}${arrow()}
            ${flowStep('导入选中表', '一个阻塞请求，不能取消；AI 推断拿不到字段说明', ['P5', 'P10'])}${arrow()}
            ${flowStep('Schema 审核', '弹框一次一张；完成后切回第一个页签查看', ['P3', 'P4', 'P1', 'P9'], 'is-modal')}
          </div>
          <div class="flow-row"><div class="flow-src">导入之后</div>
            ${flowStep('关联关系', '弹框里自动推断必然报错；结果不保存；手敲字段名', ['P7'], 'is-modal')}
            ${flowStep('重复的表', '入库后才提示；不能更新；失效来源修不好', ['P6'])}
          </div>
        </div>
      </div>`;

    const flowNew = `
      <div class="lane lane-new">
        <div class="lane-head"><span class="badge lane-tag">优化后</span><h2>统一的「导入数据」向导</h2><span class="lane-sub">一个弹框、四个步骤，两种来源走同一条主线</span></div>
        <div class="flow">
          <div class="flow-row"><div class="flow-src">Excel / CSV</div>
            ${flowStep('① 选择来源', '拖拽或点选；格式要求、示例、模板都在这里', ['F1', 'F2'])}${arrow()}
            ${flowStep('② 检查工作表', '只展开需要决定的表；表头行可改', ['F2'])}${arrow()}
            ${flowStep('③ 审核并入库', '本批全部表在一屏，带样例值，一键入库；已存在的表选跳过或更新', ['F3', 'F4', 'F6', 'F11'])}${arrow()}
            ${flowStep('④ 完成', '结果汇总；引导可用智能体、关联关系', ['F9'])}
          </div>
          <div class="flow-row"><div class="flow-src">数据库表</div>
            ${flowStep('① 选择来源', '选已有连接器，或就地新建', ['F1', 'F8'])}${arrow()}
            ${flowStep('② 选择数据表', '搜索、全选；表注释；已导入不可选', ['F5', 'F10'])}${arrow()}
            ${flowStep('③ 审核并入库', '逐表进度、可停止；可删除字段；语义名称、枚举值按字段说明推断', ['F5', 'F10', 'F11'])}${arrow()}
            ${flowStep('④ 完成', '同左', ['F9'])}
          </div>
          <div class="flow-row"><div class="flow-src">导入之后</div>
            ${flowStep('关联关系', '推断结果确认后保存；下拉选择添加', ['F7'])}
            ${flowStep('列表页', '失效来源行内修复；关联数真实', ['F6', 'F7'])}
          </div>
        </div>
      </div>`;

    const firstCount = FIXES.filter((f) => f.dep.indexOf('仅前端') >= 0).length;
    const tableRows = PAINS.map((p) => {
      const fixes = fixesOf(p.id);
      return fixes.map((f, i) => `<tr data-row="${p.id}">${i === 0 ? `<td class="cmp-pain" rowspan="${fixes.length}"><button type="button" class="chip chip-pain" data-chip="${p.id}">${p.id}</button></td><td rowspan="${fixes.length}"><div class="strong">${esc(p.title)}</div><div class="small muted" style="margin-top:2px">${esc(p.detail)}</div></td><td rowspan="${fixes.length}"><code>${esc(p.code)}</code></td>` : ''}<td><button type="button" class="chip chip-fix" data-chip="${f.id}">${f.id}</button> <span class="strong">${esc(f.title)}</span><div class="small muted" style="margin-top:2px">${esc(f.detail)}</div></td><td class="nowrap">${esc(f.dep)}</td></tr>`).join('');
    }).join('');

    $('#compare').innerHTML = `
      <div class="cmp">
        <p class="cmp-intro">共 ${PAINS.length} 个问题、${FIXES.length} 个对应的优化点。其中 ${firstCount} 项第一批只改前端即可落地，其余需要后端做小改动。顶部可切换到「交互演示」，按场景查看优化后的界面。</p>
        ${flowNow}
        ${flowNew}
        <div class="lane">
          <div class="lane-head"><h2>问题与优化点对照</h2><span class="lane-sub">「代码依据」列可直接到源码核对</span></div>
          <div style="overflow-x:auto"><table class="cmp-table">
            <thead><tr><th style="width:56px">问题</th><th style="width:26%">现状</th><th style="width:23%">代码依据</th><th style="width:26%">优化点</th><th>批次与依赖</th></tr></thead>
            <tbody>${tableRows}</tbody>
          </table></div>
        </div>
      </div>`;
    linkChips($('#compare'));
  }

  // 悬停 / 点击序号：同时高亮流程步骤、对应序号和对照表行
  function linkChips(root) {
    const hot = (id, on) => {
      const ids = id[0] === 'P' ? [id].concat(fixesOf(id).map((f) => f.id)) : [id, painOf(id)];
      const rowId = id[0] === 'P' ? id : painOf(id);
      ids.forEach((cid) => {
        root.querySelectorAll(`[data-chip="${cid}"]`).forEach((el) => el.classList.toggle('is-hot', on));
        root.querySelectorAll(`.fstep[data-chips~="${cid}"]`).forEach((el) => el.classList.toggle('is-hot', on));
      });
      root.querySelectorAll(`tr[data-row="${rowId}"]`).forEach((el) => el.classList.toggle('is-hot', on));
    };
    root.querySelectorAll('[data-chip]').forEach((el) => {
      el.addEventListener('mouseenter', () => hot(el.dataset.chip, true));
      el.addEventListener('mouseleave', () => hot(el.dataset.chip, false));
    });
  }

  // ===== 设计说明面板 =====
  function renderNotes(sceneId, notes) {
    const scene = SCENES.find((s) => s.id === sceneId);
    $('#notes-title').textContent = scene ? `设计说明 · ${scene.label}` : '设计说明';
    $('#notes-body').innerHTML = notes.map((n, i) => {
      const pains = (n.pains || []).map((pid) => {
        const p = PAINS.find((x) => x.id === pid);
        return `<button type="button" class="chip chip-pain" data-goto="${pid}" title="${esc(p.title)}">${pid} ${esc(p.title)}</button>`;
      }).join('');
      const dep = n.tag ? `<span class="small"><i class="dep ${n.tag.indexOf('需后端') >= 0 ? 'dep-be' : 'dep-fe'}" style="margin-left:0"></i>${esc(n.tag)}</span>` : '';
      return `<div class="note" data-note="${i + 1}"><span class="mark" aria-hidden="true">${i + 1}</span><div><div class="note-title">${esc(n.t)}</div><div class="note-text">${esc(n.d)}</div>${pains || dep ? `<div class="note-meta">${dep}${pains}</div>` : ''}</div></div>`;
    }).join('');
  }

  // ===== 列表页 =====
  function pageHtml(mode) {
    const empty = mode === 'empty';
    return `<div class="page">
      <div class="tabs"><button type="button" class="tab is-active">已注册数据表</button><button type="button" class="tab">数据连接器</button></div>
      <div class="toolbar">
        <div class="toolbar-left"><input class="input input-sm" style="width:260px" placeholder="搜索表名..." aria-label="搜索表名"><button type="button" class="btn btn-secondary btn-sm">搜索</button></div>
        <div class="toolbar-right">${empty ? '' : '<button type="button" class="btn btn-secondary" data-action="open-relations">管理关联关系</button>'}<span class="mark-anchor"><button type="button" class="btn btn-primary" data-action="open-wizard">导入数据</button>${empty ? '' : mark(1, '单一主按钮「导入数据」')}</span></div>
      </div>
      ${empty ? emptyHtml() : listHtml()}
    </div>`;
  }

  function emptyHtml() {
    return `<div class="empty-hero">
      ${ICON.table}
      <h3>还没有已注册的数据表</h3>
      <p>导入后，数据分析智能体才能读取这些表的结构。选择一种来源开始：</p>
      <div class="entry-cards">
        <div class="entry-slot">
          <button type="button" class="entry-card" data-action="open-wizard" data-source="file">
            <span class="entry-icon">${ICON.file}</span>
            <span><span class="entry-title">上传 Excel / CSV</span><span class="entry-desc" style="display:block">适合文件形式的数据，每个工作表注册为一张表</span></span>
          </button>
          ${mark(1, '空状态直接给出两个入口')}
        </div>
        <div class="entry-slot">
          <button type="button" class="entry-card" data-action="open-wizard" data-source="db">
            <span class="entry-icon">${ICON.db}</span>
            <span><span class="entry-title">从数据库导入</span><span class="entry-desc" style="display:block">选择已保存的连接器，勾选要注册的表</span></span>
          </button>
        </div>
      </div>
      <div class="fmt-bar" style="margin-top:0;max-width:696px;text-align:left">
        <strong>可直接导入的表格：</strong><span>第一行是表头（仅一行、不含合并单元格），第二行起是数据，每个工作表一张表。</span>
        <button type="button" class="btn btn-link btn-sm">查看示例</button><button type="button" class="btn btn-link btn-sm">下载模板</button>
        ${mark(2, '格式要求前置')}
      </div>
    </div>`;
  }

  function listHtml() {
    const rows = LIST_ROWS.map((r, i) => `
      <tr>
        <td><input type="checkbox" class="checkbox" aria-label="选择 ${esc(r.name)}"></td>
        <td class="muted">${i + 1}</td>
        <td><span class="strong">${esc(r.name)}</span>${r.id === 6 ? mark(2, '「源已失效」可在行内修复') : ''}${r.id === 1 ? mark(3, '「关联数」反映真实关联') : ''}</td>
        <td><span class="${r.kind === 'file' ? 'btn-link small' : 'small muted'}">${esc(r.source)}</span></td>
        <td>${r.status === 'available' ? '<span class="badge badge-success">可用</span>' : '<span class="badge badge-danger">源已失效</span>'}</td>
        <td>${r.scope === 'all' ? '<span class="muted">全部智能体</span>' : `<button type="button" class="btn btn-link btn-sm">${esc(r.scopeLabel)} ✎</button>`}</td>
        <td class="num">${r.fields}</td>
        <td class="num">${r.relations}</td>
        <td class="muted small nowrap">${esc(r.created)}</td>
        <td><div class="cell-actions"><button type="button" class="btn btn-ghost btn-sm btn-xs-text">编辑</button>${r.status === 'missing' ? '<button type="button" class="btn btn-ghost btn-sm btn-xs-text" data-action="reupload" data-row="6">重新上传</button>' : ''}<button type="button" class="btn btn-danger-ghost btn-sm btn-xs-text">删除</button></div></td>
      </tr>`).join('');
    return `<div class="table-wrap"><table class="table is-wide">
      <thead><tr><th style="width:40px"><input type="checkbox" class="checkbox" aria-label="全选当前页"></th><th style="width:60px">序号</th><th>表名</th><th>来源</th><th style="width:110px">状态</th><th style="width:150px">可用智能体</th><th style="width:80px">字段数</th><th style="width:80px">关联数</th><th style="width:160px">创建时间</th><th style="width:170px">操作</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <div class="small muted" style="margin-top:12px;text-align:center">显示 1-7 条，共 7 条　　‹　<b style="color:var(--color-primary-600)">1</b>　›</div>`;
  }

  // ===== 向导：状态 =====
  function resetWizard() {
    Object.assign(state, {
      step: 1, source: null, file: null, sheetSel: {}, sheetOpen: {}, headerRow: {}, sampleMenuOpen: false, fmtOpen: false,
      picked: [], pickQuery: '', excluded: {}, enumDraft: null, batch: [], activeKey: null, saving: false,
      scope: { choice: 'all', ids: [] }, scopeModal: false, scopeDraft: null,
      connectorModal: false, nc: null, relFromWizard: false,
    });
  }

  function genericColumns(key, n) {
    const names = [];
    for (let i = 0; i < n; i += 1) names.push(i === 0 ? `${key}_id` : (i === n - 1 ? 'updated_at' : `field_${i + 1}`));
    return names.map((name, i) => col(name, i === n - 1 ? 'date' : 'text', ''));
  }

  function makeItem(origin, kind, extra) {
    const schema = kind === 'file' ? SCHEMAS[origin] : null;
    return Object.assign({
      key: `${kind}:${origin}`, origin, kind, status: 'parsing', repaired: false,
      tableName: schema ? schema.table : origin, description: schema ? (state.lang === 'en' && schema.descEn ? schema.descEn : schema.desc) : '',
      columns: schema ? schema.columns.map(fileColumnOf) : genericColumns(origin, 4),
      newColumns: schema ? (schema.newColumns || []) : [], rows: null, existing: null, choice: 'skip', error: '',
    }, extra || {});
  }

  function fileItems() {
    return state.file.sheets
      .filter((s) => state.sheetSel[s.name])
      .map((s) => makeItem(s.name, 'file', { rows: s.rows, repaired: s.verdict === 'fixable' }));
  }

  const KEY_LABEL = { pk: '主键', fk: '外键' };
  const DB_TYPE_LABEL = { bigint: '整数', integer: '整数', boolean: '布尔', date: '日期', timestamp: '日期' };

  // 审核页里的字段：AI 生成的文字（语义名称、说明、枚举含义）按当前模拟的租户语言取，原始数据不变
  function fileColumnOf(c) {
    const e = state.lang === 'en' ? c.en : c;
    return Object.assign({}, c, { semantic_name: e.sem || c.name, description: e.desc || '', enum_values: (e.enum || []).slice() });
  }

  function dbColumnOf(c) {
    const e = state.lang === 'en' ? c.en : c;
    return {
      name: c.name, semantic_name: e.sem || c.name, sem_source: c.source,
      data_type: DB_TYPE_LABEL[c.type] || 'text', description: e.desc || '',
      sample_values: c.samples.slice(), enum_values: (e.enum || []).slice(),
      key: c.key, db_type: c.type, db_comment: c.comment,
    };
  }

  function dbItems() {
    return state.picked.map((name) => {
      const t = DB_TABLES.find((x) => x.name === name);
      // 表的描述取表注释（原文）；没有表注释的用 AI 推断的描述（随租户语言）
      const ownDesc = state.lang === 'en' && t.descEn !== undefined ? t.descEn : t.desc;
      return makeItem(name, 'db', { rows: t.rows, description: ownDesc !== undefined ? ownDesc : (t.comment || ''), columns: t.columns.map(dbColumnOf) });
    });
  }

  // 判重预检（第二批）：重新上传的文件里，与已注册的表「同表名、同来源文件」被判为已存在
  function existingFor(it) {
    if (it.kind !== 'file' || !state.file || state.file.key !== 'repair') return null;
    const row = LIST_ROWS.find((r) => r.name === it.tableName);
    return row ? { importedAt: row.created, registeredCols: row.fields, sourceMissing: row.status === 'missing' } : null;
  }

  function buildBatch(autoStart) {
    const prev = new Map(state.batch.map((it) => [it.key, it]));
    const items = state.source === 'file' ? fileItems() : dbItems();
    // 返回上一步再进来时沿用已解析的结果，不重复调用 AI
    state.batch = items.map((it) => {
      const old = prev.get(it.key);
      return old && old.status !== 'parsing' ? old : it;
    });
    state.batch.forEach((it) => { const ex = existingFor(it); if (ex) it.existing = ex; });
    const first = state.batch.find((it) => it.status !== 'parsing') || state.batch[0];
    state.activeKey = first ? first.key : null;
    const pending = state.batch.filter((it) => it.status === 'parsing');
    if (pending.length && autoStart !== false) startParsing(pending);
  }

  function startParsing(pending) {
    const run = state.runId;
    pending.forEach((it, i) => later(() => {
      // 期间被「停止解析」或场景已切换时，不再改动状态
      if (run !== state.runId || it.status !== 'parsing') return;
      it.status = 'ready';
      renderWizard();
    }, 500 + i * 900));
  }

  function useFile(key, autoStart) {
    const file = FILES[key];
    state.source = 'file'; state.file = file; state.sampleMenuOpen = false; state.batch = [];
    let allOk = true;
    file.sheets.forEach((s) => {
      state.sheetSel[s.name] = s.verdict !== 'error';
      state.sheetOpen[s.name] = s.verdict !== 'ok';
      state.headerRow[s.name] = s.headerRow || 1;
      if (s.verdict !== 'ok') allOk = false;
    });
    if (allOk) { state.step = 3; buildBatch(autoStart); } else state.step = 2;
  }

  function initWizardScene(id) {
    resetWizard();
    if (id === 'wizard-check') { useFile('tricky'); return; }
    if (id === 'wizard-pick') { state.source = 'db'; state.step = 2; state.picked = ['order_items', 'products', 'regions']; return; }
    if (id === 'wizard-review') {
      // 演示「边解析边审核」：前两张已解析，第三张仍在解析
      useFile('standard', false);
      state.batch.slice(0, 2).forEach((it) => { it.status = 'ready'; });
      state.activeKey = state.batch[0].key;
      startParsing([state.batch[2]]);
      return;
    }
    if (id === 'wizard-review-db') {
      // 数据库来源：前两张已解析，其余仍在解析
      state.source = 'db'; state.step = 3; state.picked = ['order_items', 'products', 'refund_requests', 'regions', 'supplier_quotations', 'warehouses'];
      buildBatch(false);
      state.batch.slice(0, 2).forEach((x) => { x.status = 'ready'; });
      state.activeKey = state.batch[0].key;
      startParsing(state.batch.slice(2));
      return;
    }
    if (id === 'wizard-review-existing') {
      // 文件来源：重新上传「供应商三季度报价.xls」，「报价明细」与已注册的表同名同源，被判为已存在
      useFile('repair', false);
      state.batch.forEach((x) => { x.status = 'ready'; });
      state.activeKey = state.batch[0].key;
      return;
    }
    if (id === 'wizard-done') {
      state.source = 'file'; state.file = FILES.standard; state.step = 4;
      state.batch = FILES.standard.sheets.map((s) => makeItem(s.name, 'file', { rows: s.rows, status: 'done' }));
      const last = state.batch[2];
      last.status = 'error'; last.error = '保存失败，请稍后重试';
      state.activeKey = null;
    }
  }

  // ===== 向导：渲染 =====
  const isActiveItem = (it) => it.status === 'ready' && (!it.existing || it.choice === 'update');

  function badgeFor(it) {
    if (it.status === 'parsing') return '<span class="badge badge-neutral">解析中</span>';
    if (it.status === 'stopped') return '<span class="badge badge-neutral">未解析</span>';
    if (it.status === 'skipped') return '<span class="badge badge-neutral">已跳过</span>';
    if (it.status === 'saving') return '<span class="badge badge-info">入库中</span>';
    if (it.status === 'error') return '<span class="badge badge-danger">失败</span>';
    if (it.status === 'done') return '<span class="badge badge-success">已入库</span>';
    if (it.status === 'updated') return '<span class="badge badge-success">已更新</span>';
    if (it.existing) return `<span class="badge badge-warning">已存在</span>${it.choice === 'update' ? '' : '<span class="small muted">将跳过</span>'}`;
    return '<span class="badge badge-primary">新表</span>';
  }

  function sourceLabel(it) {
    return it.kind === 'file' ? `${it.origin}（${state.file ? state.file.name : ''}）` : `${currentConnector().name} › ${it.origin}`;
  }

  function wizardSceneId() {
    if (state.step === 1) return 'wizard-source';
    if (state.step === 2) return state.source === 'db' ? 'wizard-pick' : 'wizard-check';
    if (state.step === 3) {
      if (state.batch.some((it) => it.existing)) return 'wizard-review-existing';
      return state.source === 'db' ? 'wizard-review-db' : 'wizard-review';
    }
    return 'wizard-done';
  }

  // 界面上的序号圆点对应右侧设计说明；从列表页点进来的真实流程也按当前步骤切换说明
  function syncWizardScene() {
    const id = wizardSceneId();
    if (id === state.scene) return;
    state.scene = id;
    $('#scene').value = id;
    renderNotes(id, NOTES[id]);
  }

  function wizardShell(body, foot) {
    const label2 = state.source === 'db' ? '选择数据表' : '检查工作表';
    const steps = [['选择来源', 1], [label2, 2], ['审核并入库', 3], ['完成', 4]].map(([text, n]) => {
      const cls = n === state.step ? 'is-current' : (n < state.step ? 'is-done' : '');
      return `<div class="step ${cls}"><span class="step-dot">${n < state.step ? '✓' : n}</span><span class="step-label">${text}</span></div>${n < 4 ? '<span class="step-line"></span>' : ''}`;
    }).join('');
    return `<div class="overlay" id="wizard-overlay"><div class="modal modal-xl" role="dialog" aria-modal="true" aria-label="导入数据">
      <div class="modal-head"><h3 class="modal-title">导入数据</h3><button type="button" class="modal-close" data-action="w-close" aria-label="关闭导入向导">×</button></div>
      <div class="stepper">${steps}</div>
      <div class="wizard-body">${body}</div>
      <div class="modal-foot">${foot}</div>
    </div></div>`;
  }

  function renderWizard() {
    syncWizardScene();
    const overlay = $('#app-overlay');
    const keep = ['.wizard-body', '.review-list', '.review-detail'].map((sel) => { const el = $(sel, overlay); return el ? el.scrollTop : null; });
    let html = '';
    if (state.step === 1) html = wizardShell(stepSourceHtml(), `<button type="button" class="btn btn-secondary" data-action="w-close">取消</button><button type="button" class="btn btn-primary" data-action="w-next" ${state.source === 'file' && !state.file ? 'disabled' : ''}>下一步</button>`);
    else if (state.step === 2 && state.source === 'file') html = wizardShell(stepCheckHtml(), stepFoot());
    else if (state.step === 2 && state.source === 'db') html = wizardShell(stepPickHtml(), stepFoot());
    else if (state.step === 3) html = wizardShell(stepReviewHtml(), stepReviewFoot());
    else html = wizardShell(stepDoneHtml(), `<button type="button" class="btn btn-primary" data-action="done-finish">完成</button>`);
    overlay.innerHTML = html + (state.scopeModal ? scopeModalHtml() : '') + (state.connectorModal ? connectorModalHtml() : '') + (state.enumDraft ? enumModalHtml() : '');
    ['#wizard-overlay .wizard-body', '#wizard-overlay .review-list', '#wizard-overlay .review-detail'].forEach((sel, i) => { const el = $(sel, overlay); if (el && keep[i] != null) el.scrollTop = keep[i]; });
    focusEnumRow(overlay);
  }

  // ----- ① 选择来源 -----
  function fmtExampleHtml() {
    return `<div class="fmt-example">
      <div class="fmt-col">
        <div class="fmt-col-title" style="color:var(--color-success-700)">✓ 可以直接导入</div>
        <div class="table-wrap"><table class="table"><thead><tr><th>产品名称</th><th>数量</th><th>单价</th></tr></thead><tbody><tr><td>高精度无缝钢管 DN50</td><td>120</td><td>5,860.00</td></tr><tr><td>镀锌管 DN80</td><td>48</td><td>6,120.00</td></tr></tbody></table></div>
        <div class="small muted">第一行是表头，从第二行开始是数据。数值里带单位、千分位、货币符号都可以，导入后会自动换算。</div>
      </div>
      <div class="fmt-col">
        <div class="fmt-col-title" style="color:var(--color-warning-700)">! 需要你确认后才能导入</div>
        <div class="small muted">表头前有标题或说明行；数据区有合并单元格。上传时会给出预览，确认后自动整理。</div>
        <div class="fmt-col-title" style="color:var(--color-danger-700);margin-top:10px">× 无法导入</div>
        <div class="small muted">表头行有合并单元格，或找不到表头。请取消合并、把字段名整理到一行后重新上传。</div>
      </div>
    </div>`;
  }

  function stepSourceHtml() {
    const s = state.source;
    const connectors = state.connectors.map((c) => `<label class="connector-option ${state.connectorId === c.id ? 'is-selected' : ''}"><input type="radio" name="connector" class="radio" value="${c.id}" ${state.connectorId === c.id ? 'checked' : ''} data-change="pick-connector"><span class="strong">${esc(c.name)}</span><span class="badge badge-info">${DB_LABEL[c.db]}</span><span class="connector-meta">${esc(c.host)}:${c.port} / ${esc(c.database)}</span></label>`).join('');
    const filePart = state.file
      ? `<div class="file-chip">${ICON.file}<span class="name">${esc(state.file.name)}</span><span class="muted small">${esc(state.file.size)}</span><button type="button" class="btn btn-link btn-sm" data-action="clear-file">重新选择</button></div>`
      : `<div style="position:relative"><button type="button" class="dropzone" data-action="toggle-sample-menu">${ICON.upload}<span><strong>拖拽文件到此处，或点击选择</strong></span><span class="small">支持 .xlsx / .xls / .csv，单个文件不超过 50MB，可多选</span></button>
         ${state.sampleMenuOpen ? `<div class="sample-menu">${Object.keys(FILES).map((k) => `<button type="button" data-action="choose-file" data-file="${k}">${esc(FILES[k].menu)}</button>`).join('')}</div>` : ''}</div>`;
    return `
      <div class="wiz-section-head"><span class="section-title">选择要导入的数据来源</span>${mark(1, '统一「导入数据」向导')}</div>
      <div class="source-grid">
        <div class="source-card ${s === 'file' ? 'is-selected' : ''}" data-action="pick-source" data-source="file">
          <div class="source-card-head">${ICON.file}<span>上传文件</span><span class="small muted">Excel / CSV</span>${mark(3, '可多选文件')}</div>
          ${filePart}
          <div class="small muted">每个工作表注册为一张表。系统先检查结构，再让 AI 推断字段含义。</div>
        </div>
        <div class="source-card ${s === 'db' ? 'is-selected' : ''}" data-action="pick-source" data-source="db">
          <div class="source-card-head">${ICON.db}<span>从数据库导入</span><span class="small muted">MySQL / PostgreSQL</span>${mark(4, '选已有连接器，或就地新建')}</div>
          <div class="connector-list">${connectors}</div>
          <div><button type="button" class="btn btn-secondary btn-sm" data-action="open-connector-modal">+ 新建连接器</button></div>
        </div>
      </div>
      <div class="fmt-bar">
        <strong>可直接导入的表格：</strong><span>第一行是表头（仅一行、不含合并单元格），第二行起是数据，每个工作表一张表。</span>
        <button type="button" class="btn btn-link btn-sm" data-action="toggle-fmt">${state.fmtOpen ? '收起示例' : '查看示例'}</button><button type="button" class="btn btn-link btn-sm">下载模板</button>
        ${mark(2, '上传前就知道格式要求')}
      </div>
      ${state.fmtOpen ? fmtExampleHtml() : ''}`;
  }

  // ----- ② 检查工作表（文件） -----
  function sheetCardHtml(sheet) {
    const sel = state.sheetSel[sheet.name];
    const open = !!state.sheetOpen[sheet.name];
    const verdict = sheet.verdict === 'ok' ? '<span class="badge badge-ok">可导入</span>' : sheet.verdict === 'fixable' ? '<span class="badge badge-warning">需确认</span>' : '<span class="badge badge-danger">无法导入</span>';
    const cls = sheet.verdict === 'ok' ? '' : `is-${sheet.verdict}`;
    let body = '';
    if (open) {
      const warnings = (sheet.warnings || []).map((w) => `<li class="muted">· ${esc(w)}（导入后 AI 分析时会自动处理并如实说明）</li>`).join('');
      if (sheet.verdict === 'ok') {
        body = `<div class="sheet-body"><ul class="issue-list">${warnings || '<li class="muted">结构符合要求，无需处理。</li>'}</ul></div>`;
      } else if (sheet.verdict === 'error') {
        body = `<div class="sheet-body"><ul class="issue-list">${sheet.issues.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>`;
      } else {
        const head = state.headerRow[sheet.name] || 1;
        const header = sheet.raw[head - 1] || [];
        const previewRows = sheet.raw.slice(head, head + 3);
        const issues = head === sheet.headerRow ? sheet.issues : [`将以第 ${head} 行为表头，第 1~${head - 1} 行将被视为说明行丢弃。`, sheet.issues[1]];
        const picker = `<span class="header-row-picker" role="group" aria-label="选择表头行">${sheet.raw.map((r, i) => `<span class="${i + 1 === head ? 'is-head' : 'is-skip'}" data-action="set-header-row" data-sheet="${esc(sheet.name)}" data-row="${i + 1}" role="button" tabindex="0">第 ${i + 1} 行</span>`).join('')}</span>`;
        body = `<div class="sheet-body">
          <ul class="issue-list">${issues.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
          <div class="fix-row"><span class="muted">表头行：</span>${picker}${mark(3, '表头行可以改')}</div>
          <div><div class="preview-label">修复后预览（AI 将按以下结构读取，前 3 行）：</div>
            <div class="table-wrap" style="background:var(--bg-surface)"><table class="table"><thead><tr>${header.map((c, i) => `<th>${esc(c || `列${i + 1}`)}</th>`).join('')}</tr></thead>
            <tbody>${previewRows.map((r) => `<tr>${header.map((_c, i) => `<td>${esc(r[i] || '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>
        </div>`;
      }
    }
    return `<div class="sheet-card ${cls} ${sel ? '' : 'is-off'}">
      <div class="sheet-head">
        <input type="checkbox" class="checkbox" ${sheet.verdict === 'error' ? 'disabled' : ''} ${sel ? 'checked' : ''} data-change="toggle-sheet" data-sheet="${esc(sheet.name)}" aria-label="导入 ${esc(sheet.name)}">
        <span class="sheet-name">${esc(sheet.name)}</span>${verdict}
        <span class="muted small">${num(sheet.rows || 0)} 行 · ${sheet.cols} 列</span>
        ${sheet.verdict === 'fixable' ? mark(2, '只展开需要决定的表') : ''}${sheet.verdict === 'error' ? mark(4, '无法导入的表不影响其他表') : ''}
        <button type="button" class="btn btn-ghost btn-sm btn-xs-text sheet-toggle" data-action="toggle-open-sheet" data-sheet="${esc(sheet.name)}">${open ? '收起' : '展开'}</button>
      </div>${body}</div>`;
  }

  function stepCheckHtml() {
    const file = state.file;
    const count = (v) => file.sheets.filter((s) => s.verdict === v).length;
    const parts = [count('ok') ? `${count('ok')} 张可导入` : '', count('fixable') ? `${count('fixable')} 张需要确认` : '', count('error') ? `${count('error')} 张无法导入` : ''].filter(Boolean).join('，');
    return `
      <div class="wiz-section-head">
        <div class="cell-flex">${ICON.file}<span class="strong">${esc(file.name)}</span><span class="muted small">${esc(file.size)} · ${file.sheets.length} 个工作表 · 已检查完成：${parts}</span></div>
        <span class="spacer"></span><button type="button" class="btn btn-secondary btn-sm" data-action="rechoose-file">重新选择文件</button>${mark(1, '检查并入向导')}
      </div>
      <div class="sheet-list">${file.sheets.map(sheetCardHtml).join('')}</div>`;
  }

  function selectedCount() {
    if (state.source === 'file' && state.file) return state.file.sheets.filter((s) => state.sheetSel[s.name]).length;
    return state.picked.length;
  }

  function stepFoot() {
    const n = selectedCount();
    return `<button type="button" class="btn btn-secondary" data-action="w-back">上一步</button><button type="button" class="btn btn-primary" data-action="w-next" ${n ? '' : 'disabled'}>解析并继续（${n} 张表）</button>`;
  }

  // ----- ② 选择数据表（数据库） -----
  function currentConnector() { return state.connectors.find((c) => c.id === state.connectorId) || state.connectors[0]; }

  function visibleTables() {
    const kw = state.pickQuery.trim().toLowerCase();
    // 表名和表注释都可以搜
    return DB_TABLES.filter((t) => !kw || t.name.toLowerCase().indexOf(kw) >= 0 || (t.comment || '').toLowerCase().indexOf(kw) >= 0);
  }

  // 表注释跟在表名后；过长时截断，悬浮显示全文
  function tableCommentHtml(t, markHtml) {
    if (!t.comment) return '';
    return `<span class="tbl-comment" title="${esc(t.comment)}">${esc(t.comment)}</span>${markHtml || ''}`;
  }

  // 说明圆点只在第一次出现的位置渲染
  function once() {
    let used = false;
    return (html) => { if (used) return ''; used = true; return html; };
  }

  function stepPickHtml() {
    const c = currentConnector();
    const shown = visibleTables();
    const fresh = shown.filter((t) => !t.importedAt);
    const allFresh = fresh.length > 0 && fresh.every((t) => state.picked.indexOf(t.name) >= 0);
    const mImported = once();
    const mComment = once();
    const rows = shown.map((t) => {
      const on = state.picked.indexOf(t.name) >= 0;
      if (t.importedAt) {
        // 已导入的表：复选框禁用，不能再次选择
        return `<tr class="is-muted is-imported"><td><input type="checkbox" class="checkbox" disabled aria-label="${esc(t.name)} 已导入，不可选择"></td>
          <td class="tbl-name"><div class="tbl-name-line"><span class="mono">${esc(t.name)}</span>${tableCommentHtml(t, mComment(mark(3, '表注释跟在表名后')))}</div></td><td class="num">${num(t.rows)}</td><td class="num">${t.columns.length}</td>
          <td class="nowrap"><span class="badge badge-neutral">已导入</span> <span class="small">${esc(t.importedAt)}</span>${mImported(mark(2, '已导入的表不可再选'))}</td></tr>`;
      }
      return `<tr class="${on ? 'is-picked' : ''}"><td><input type="checkbox" class="checkbox" ${on ? 'checked' : ''} data-change="toggle-table" data-name="${esc(t.name)}" aria-label="选择 ${esc(t.name)}"></td>
        <td class="tbl-name"><div class="tbl-name-line"><span class="mono strong">${esc(t.name)}</span>${tableCommentHtml(t, mComment(mark(3, '表注释跟在表名后')))}</div></td><td class="num">${num(t.rows)}</td><td class="num">${t.columns.length}</td>
        <td></td></tr>`;
    }).join('');
    return `
      <div class="wiz-section-head">
        <div class="cell-flex">${ICON.db}<span class="strong">${esc(c.name)}</span><span class="badge badge-info">${DB_LABEL[c.db]}</span><span class="muted small">${esc(c.host)}:${c.port} / ${esc(c.database)}</span><span class="small" style="color:var(--color-success-700)">连接正常</span></div>
        <span class="spacer"></span><button type="button" class="btn btn-secondary btn-sm" data-action="w-back">更换连接器</button>
      </div>
      <div class="picker">
        <div class="picker-toolbar">
          <input class="input input-sm" style="width:260px" placeholder="搜索表名或注释..." value="${esc(state.pickQuery)}" data-input="pick-query" aria-label="搜索表名">${mark(1, '搜索、全选、行数与字段数')}
          <span class="spacer"></span>
          <label class="cell-flex small" style="cursor:pointer"><input type="checkbox" class="checkbox" ${allFresh ? 'checked' : ''} data-change="select-all-unimported">全选未导入</label>
          <span class="picker-summary">已选 ${state.picked.length} 张</span>
        </div>
        <div class="table-wrap"><table class="table is-pick">
          <thead><tr><th style="width:40px"><input type="checkbox" class="checkbox" ${allFresh ? 'checked' : ''} data-change="select-all-unimported" aria-label="全选未导入"></th><th>表名</th><th style="width:110px" class="num">行数（估算）</th><th style="width:84px" class="num">字段数</th><th style="width:206px">状态 ${mImported(mark(2, '已导入的表不可再选'))}</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="5" class="muted center" style="padding:24px">没有匹配的表</td></tr>'}</tbody></table></div>
        <div class="small muted">已导入的表不能重复导入，要改字段请在「已注册数据表」中编辑。点击「解析并继续」后逐表显示进度，可随时停止。${mark(4, '逐表进度，可停止')}</div>
      </div>`;
  }


  // ----- ③ 审核并入库 -----
  function scopeLabelHtml() {
    const ids = state.scope.ids;
    const label = state.scope.choice === 'all' || !ids.length ? '全部智能体' : (AGENTS.find((a) => a.id === ids[0]).name + (ids.length > 1 ? ` +${ids.length - 1}` : ''));
    return `<div class="scope-bar"><span class="muted">本批新表可用智能体：</span><span class="strong">${esc(label)}</span>${state.step === 4 ? '' : `<button type="button" class="btn btn-link btn-sm" data-action="open-scope">更改</button>`}${mark(2, '可用智能体：入库前设置一次')}<span class="spacer"></span></div>`;
  }

  // 审核页删除的字段（仅数据库表）
  function droppedOf(it) { return it.kind === 'db' ? (state.excluded[it.origin] || []) : []; }

  function itemMeta(it) {
    const dropped = droppedOf(it).length;
    const bits = [`${it.columns.length - dropped} 字段${dropped ? `（删 ${dropped}）` : ''}`];
    if (it.rows != null) bits.push(`${num(it.rows)} 行`);
    if (it.repaired) bits.push('已自动整理');
    return `${esc(it.origin)} · ${bits.join(' · ')}`;
  }

  function reviewItemHtml(it) {
    const cls = ['review-item', state.activeKey === it.key ? 'is-active' : '', `is-${it.status}`, it.status === 'ready' && it.existing && it.choice === 'skip' ? 'is-skipped' : ''].join(' ');
    return `<div class="${cls}" data-action="pick-item" data-key="${esc(it.key)}" role="button" tabindex="0" aria-label="${esc(it.tableName)}">
      <span class="status-dot" aria-hidden="true"></span><span class="strong ellipsis">${esc(it.tableName || '（未命名）')}</span><span class="nowrap">${badgeFor(it)}</span>
      <span class="item-meta">${itemMeta(it)}</span></div>`;
  }

  // 字段表最前面的删除图标：普通字段可删，主键、外键显示为锁
  function colDeleteHtml(it, c) {
    if (!c.key) {
      return `<button type="button" class="icon-btn" data-action="col-delete" data-key="${esc(it.key)}" data-col="${esc(c.name)}" aria-label="删除字段 ${esc(c.name)}" title="删除字段：不写入元数据，可以撤销">${ICON.trash}</button>`;
    }
    return `<span class="icon-btn is-locked" role="img" aria-label="${KEY_LABEL[c.key]}字段，不能删除" title="${KEY_LABEL[c.key]}字段不能删除">${ICON.lock}</span>`;
  }

  // 「语义名称、枚举值由 AI 推断」这条说明的序号：数据库审核是第 7 点，文件审核是第 6 点；含已存在表的场景没有这条
  function aiMarkNo() { return state.scene === 'wizard-review-db' ? 7 : (state.scene === 'wizard-review' ? 6 : 0); }

  // 审核页里随语言变化的提示文字。界面文案走 vue-i18n、按操作者自己的界面语言显示；这里假设操作者的界面语言与租户语言相同，随顶栏一起切换
  const LANG_TEXT = {
    'zh-CN': {
      sample: '按样例值推断', sampleTitle: '没有字段说明，AI 按列名和样例值推断，请核对',
      none: '保留原始列名', noneTitle: '字段说明和样例值都不足以判断含义，保留原始列名',
      helpDb: '语义名称、枚举值优先取自数据库的字段说明；没有说明的由 AI 按列名和样例值推断',
      helpFile: '语义名称、说明和枚举值由 AI 按表头和样例值推断，请核对',
    },
    en: {
      sample: 'Inferred from samples', sampleTitle: 'No field comment. AI inferred this from the column name and sample values; please check.',
      none: 'Original name kept', noneTitle: 'Neither the field comment nor the sample values show what this column means, so the original column name is kept.',
      helpDb: 'Semantic names and enum values come from the database field comments; columns without a comment are inferred by AI from the column name and sample values',
      helpFile: 'Semantic names, descriptions and enum values are inferred by AI from the headers and sample values. Please check.',
    },
  };

  function reviewHelpHtml(it) {
    return it.kind === 'db' ? LANG_TEXT[state.lang].helpDb : LANG_TEXT[state.lang].helpFile;
  }

  // 语义名称下方的来源提示：没有字段说明、靠列名和样例值推断的要核对；推断不出的保留原始列名
  function semHintHtml(c) {
    const t = LANG_TEXT[state.lang];
    if (c.sem_source === 'sample') return `<div class="sem-hint is-sample" title="${esc(t.sampleTitle)}">${esc(t.sample)}</div>`;
    if (c.sem_source === 'none') return `<div class="sem-hint is-none" title="${esc(t.noneTitle)}">${esc(t.none)}</div>`;
    return '';
  }

  // 枚举值：单元格只占一行。没有值时是「+ 添加」；有值时显示第一个值和「等 N 个」，悬浮列出全部；点开小弹窗编辑
  function enumCellHtml(it, c, i) {
    const attrs = `data-key="${esc(it.key)}" data-index="${i}"`;
    const vals = c.enum_values;
    const name = esc(c.name);
    if (!vals.length) return `<div class="enum-cell"><button type="button" class="enum-btn is-empty" data-action="enum-edit" ${attrs} aria-label="给 ${name} 添加枚举值">+ 添加</button></div>`;
    const more = vals.length > 1 ? `<span class="enum-more">等 ${vals.length} 个</span>` : '';
    const title = vals.map((v) => enumText(v)).join('\n');
    return `<div class="enum-cell"><button type="button" class="enum-btn" data-action="enum-edit" ${attrs} title="${esc(title)}" aria-label="编辑 ${name} 的枚举值，共 ${vals.length} 个">${enumChipHtml(vals[0])}${more}</button></div>`;
  }

  // 有含义的枚举值保存成「值=含义」，显示成「值 含义」；没有含义的只有值
  function enumParts(v) {
    const eq = v.indexOf('=');
    return eq > 0 ? { value: v.slice(0, eq), label: v.slice(eq + 1) } : { value: v, label: '' };
  }
  function enumText(v) { const p = enumParts(v); return p.label ? `${p.value} ${p.label}` : p.value; }
  function enumChipHtml(v) {
    const p = enumParts(v);
    return `<span class="echip"><b>${esc(p.value)}</b>${p.label ? `<span title="${esc(p.label)}">${esc(p.label)}</span>` : ''}</span>`;
  }

  // 枚举值小弹窗：一行一个枚举值，「值」「含义」分开填，保存时才写回字段
  function enumModalHtml() {
    const d = state.enumDraft;
    const c = state.batch.find((x) => x.key === d.key).columns[d.index];
    const rows = d.rows.map((r, n) => `<div class="enum-row${d.errorRow === n ? ' is-error' : ''}">
        <button type="button" class="icon-btn" data-action="enum-row-delete" data-row="${n}" aria-label="删除第 ${n + 1} 个枚举值">${ICON.trash}</button>
        <input class="input input-sm" value="${esc(r.value)}" data-input="enum-row" data-field="value" data-row="${n}" aria-label="第 ${n + 1} 个枚举值的值">
        <input class="input input-sm" value="${esc(r.label)}" data-input="enum-row" data-field="label" data-row="${n}" aria-label="第 ${n + 1} 个枚举值的含义">
      </div>`).join('');
    return `<div class="overlay is-nested"><div class="modal modal-sm" role="dialog" aria-modal="true" aria-label="编辑枚举值">
      <div class="modal-head"><h3 class="modal-title">枚举值<span class="modal-title-sub">${esc(c.semantic_name)}<i>${esc(c.name)}</i></span></h3><button type="button" class="modal-close" data-action="enum-cancel" aria-label="关闭">×</button></div>
      <div class="modal-body"><div class="form-section">
        <div class="help">值是数据里实际存的取值，含义是给人看的说明。一行一个枚举值，没有含义的只填值。</div>
        <div class="enum-grid">
          <div class="enum-grid-head"><span></span><span>值</span><span>含义</span></div>
          ${rows}
        </div>
        <div><button type="button" class="btn btn-link btn-sm" data-action="enum-row-add">+ 新增一行</button></div>
      </div></div>
      <div class="modal-foot"><span class="small help-danger foot-left">${esc(d.error)}</span><button type="button" class="btn btn-secondary" data-action="enum-cancel">取消</button><button type="button" class="btn btn-primary" data-action="enum-save">保存</button></div>
    </div></div>`;
  }

  // 弹窗渲染后把光标放到指定的输入框（打开弹窗、新增一行、保存出错时用）
  function focusEnumRow(overlay) {
    const d = state.enumDraft;
    if (!d || !d.focus) return;
    const input = overlay.querySelector(`[data-input="enum-row"][data-row="${d.focusRow}"][data-field="${d.focus}"]`);
    d.focus = '';
    if (input) input.focus();
  }

  function columnsTableHtml(it) {
    // 删除图标只对数据库表显示
    const deletable = it.kind === 'db';
    const dropped = droppedOf(it);
    const delHead = deletable ? `<th class="col-del" style="width:34px"><span class="mark-anchor">${mark(6, '每个字段最前面有删除图标')}</span></th>` : '';
    const delCell = (c) => (deletable ? `<td class="col-del">${colDeleteHtml(it, c)}</td>` : '');
    const ai = aiMarkNo();
    // 英文租户下语义名称和枚举含义更长，这两列放宽一些
    const isEn = state.lang === 'en';
    const w = isEn ? { sem: 140, enum: 140, sample: 84 } : { sem: 100, enum: 140, sample: 90 };
    return `<div class="table-wrap"><table class="table is-cols${isEn ? ' is-en' : ''}">
      <thead><tr>${delHead}<th style="width:152px">原始列名</th><th style="width:${w.sem}px">语义名称 ${ai ? mark(ai, '语义名称、枚举值由 AI 推断') : ''}</th><th style="width:74px">类型</th><th>字段说明</th><th style="width:${w.enum}px">枚举值</th><th style="width:${w.sample}px">样例值 ${mark(3, '字段表带样例值')}</th></tr></thead>
      <tbody>${it.columns.map((c, i) => (dropped.indexOf(c.name) >= 0 ? '' : `<tr>
        ${delCell(c)}<td class="strong"><span class="col-name" title="${esc(c.name)}">${esc(c.name)}</span>${c.key ? ` <span class="badge badge-info">${KEY_LABEL[c.key]}</span>` : ''}</td>
        <td><input class="input input-sm" value="${esc(c.semantic_name)}" aria-label="${esc(c.name)} 的语义名称" data-input="col" data-field="semantic_name" data-key="${esc(it.key)}" data-index="${i}">${semHintHtml(c)}</td>
        <td><select class="select select-sm" aria-label="${esc(c.name)} 的类型" data-change="col-type" data-key="${esc(it.key)}" data-index="${i}">${Object.keys(TYPE_LABEL).map((k) => `<option value="${k}" ${k === c.data_type ? 'selected' : ''}>${TYPE_LABEL[k]}</option>`).join('')}</select></td>
        <td><input class="input input-sm" value="${esc(c.description)}" aria-label="${esc(c.name)} 的字段说明" data-input="col" data-field="description" data-key="${esc(it.key)}" data-index="${i}"></td>
        <td>${enumCellHtml(it, c, i)}</td>
        <td><div class="sample-cell">${c.sample_values.slice(0, 2).map((v) => `<span title="${esc(v)}">${esc(v)}</span>`).join('') || '<span>-</span>'}</div></td>
      </tr>`)).join('')}</tbody></table></div>`;
  }

  function existingBoxHtml(it) {
    const diff = it.choice === 'update' ? `<div class="small muted">用最新结构覆盖字段和说明；可用智能体设置保持不变。</div>
        <div class="table-wrap" style="background:var(--bg-surface)"><table class="table diff-table"><thead><tr><th>字段</th><th style="width:110px">变化</th></tr></thead><tbody>${it.columns.map((c) => `<tr><td class="mono">${esc(c.name)}</td><td>${it.newColumns.indexOf(c.name) >= 0 ? '<span class="tag-new">+ 新增字段</span>' : ''}</td></tr>`).join('')}</tbody></table></div>` : '<div class="small muted">不会写入任何内容。</div>';
    return `<div class="existing-box"><span class="mark-corner">${mark(7, '跳过，或更新字段')}</span>
      <div><span class="strong">这张表已经注册过</span><span class="muted small">（${esc(it.existing.importedAt)} 导入，现有 ${esc(it.existing.registeredCols)} 个字段）。</span></div>
      ${it.existing.sourceMissing ? '<div class="small" style="color:var(--color-warning-700)">原来源文件已失效。选择「更新字段」后，来源会指向这次上传的文件。</div>' : ''}
      <div class="existing-options">
        <label><input type="radio" class="radio" name="existing-choice" ${it.choice === 'skip' ? 'checked' : ''} data-change="existing-choice" data-key="${esc(it.key)}" data-choice="skip">跳过，保留现有表</label>
        <label><input type="radio" class="radio" name="existing-choice" ${it.choice === 'update' ? 'checked' : ''} data-change="existing-choice" data-key="${esc(it.key)}" data-choice="update">更新字段</label>
      </div>${diff}</div>`;
  }

  function detailHtml(it) {
    const head = `<div class="review-detail-head"><span class="section-title">审核字段</span><span class="source">来源：${esc(sourceLabel(it))}</span></div>`;
    if (it.status === 'parsing') return `${head}<div class="review-empty"><div class="skeleton" style="width:38%"></div><div class="skeleton" style="width:92%"></div><div class="skeleton" style="width:70%"></div><div class="skeleton" style="width:84%"></div><div class="small muted">AI 正在读取字段说明和样例数据，推断语义名称和枚举值，通常需要几秒。已解析完成的表可以先审核。</div></div>`;
    if (it.status === 'stopped') return `${head}<div class="review-empty">这张表还没有解析。<button type="button" class="btn btn-secondary btn-sm" data-action="reparse-item" data-key="${esc(it.key)}">重新解析</button></div>`;
    if (it.status === 'skipped') return `${head}<div class="review-empty">已跳过，不会入库。<button type="button" class="btn btn-secondary btn-sm" data-action="skip-item" data-key="${esc(it.key)}">恢复此表</button></div>`;
    if (it.status === 'error') return `${head}<div class="err-box"><span class="strong">入库失败</span><div class="small">${esc(it.error)}</div><button type="button" class="btn btn-secondary btn-sm" data-action="retry-item" data-key="${esc(it.key)}">重试</button></div>`;
    if (it.status === 'done' || it.status === 'updated' || it.status === 'saving') return `${head}<div class="review-empty">${it.status === 'saving' ? '正在入库...' : (it.status === 'updated' ? '已更新：字段和说明已用最新结构覆盖，可用智能体设置未变。' : '已入库。')}<div class="small" style="margin-top:6px">${esc(itemMeta(it))}</div></div>`;
    const existingSkip = it.existing && it.choice === 'skip';
    const dropped = droppedOf(it);
    return `${head}
      ${it.existing ? existingBoxHtml(it) : ''}
      <div class="detail-grid">
        <div class="field field-mark"><label class="label">表名 <span class="required">*</span></label><input class="input" value="${esc(it.tableName)}" ${existingSkip ? 'readonly' : ''} data-input="edit-table-name" data-key="${esc(it.key)}" aria-label="表名">${mark(4, '表名必填校验')}</div>
        <div class="field"><label class="label">描述</label><input class="input" value="${esc(it.description)}" ${existingSkip ? 'readonly' : ''} data-input="edit-desc" data-key="${esc(it.key)}" aria-label="描述"></div>
      </div>
      ${existingSkip ? '' : `<div class="section-head"><span class="section-title">字段（${it.columns.length - dropped.length}）</span><span class="help">${reviewHelpHtml(it)}</span></div>${dropped.length ? `<div class="excluded-note"><div class="excluded-head"><span>已删除 ${dropped.length} 个字段，不会写入元数据。</span>${dropped.length > 1 ? '<button type="button" class="btn btn-link btn-sm" data-action="col-restore-all" data-key="' + esc(it.key) + '">全部恢复</button>' : ''}</div><div class="chip-list">${dropped.map((n) => `<span class="fchip"><s>${esc(n)}</s><button type="button" class="fchip-x" data-action="col-restore" data-key="${esc(it.key)}" data-col="${esc(n)}" aria-label="恢复字段 ${esc(n)}">撤销</button></span>`).join('')}</div></div>` : ''}${columnsTableHtml(it)}`}`;
  }

  function stepReviewHtml() {
    const it = state.batch.find((x) => x.key === state.activeKey) || state.batch[0];
    const parsing = state.batch.filter((x) => x.status === 'parsing').length;
    const stopped = state.batch.filter((x) => x.status === 'stopped').length;
    const existing = state.batch.filter((x) => x.existing && x.status === 'ready').length;
    const progressText = parsing ? `本批 ${state.batch.length} 张表 · 正在解析，剩余 ${parsing} 张` : stopped ? `本批 ${state.batch.length} 张表 · 已停止，${stopped} 张未解析` : `本批 ${state.batch.length} 张表 · 解析完成`;
    const progressAction = parsing
      ? `<span class="spacer"></span><button type="button" class="btn btn-link btn-sm" data-action="stop-parsing">停止解析</button>${mark(5, state.source === 'db' ? '逐表进度，可停止、可继续' : '边解析边审核')}`
      : stopped ? '<span class="spacer"></span><button type="button" class="btn btn-link btn-sm" data-action="reparse-all">继续解析</button>' : '';
    return `${scopeLabelHtml()}
      <div class="review">
        <div class="review-list">
          <div class="review-list-head small muted"><span>${progressText}</span>${mark(1, '本批全部表在一屏，一键入库')}${existing ? `<span>，${existing} 张已存在</span>${mark(6, '重复表在入库前就标出')}` : ''}${progressAction}</div>
          ${state.batch.map(reviewItemHtml).join('')}
        </div>
        <div class="review-detail">${it ? detailHtml(it) : '<div class="review-empty">没有可审核的表。</div>'}</div>
      </div>`;
  }

  function stepReviewFoot() {
    const active = state.batch.find((x) => x.key === state.activeKey);
    const n = state.batch.filter(isActiveItem).length;
    return `<button type="button" class="btn btn-secondary" data-action="w-back" ${state.saving ? 'disabled' : ''}>上一步</button><button type="button" class="btn btn-secondary" data-action="skip-item" ${state.saving || !active ? 'disabled' : ''}>${active && active.status === 'skipped' ? '恢复此表' : '跳过此表'}</button><button type="button" class="btn btn-primary" data-action="save-all" ${state.saving || n === 0 ? 'disabled' : ''}>${state.saving ? '正在入库...' : `确认入库（${n} 张）`}</button>`;
  }

  // ----- ④ 完成 -----
  function stepDoneHtml() {
    const count = (s) => state.batch.filter((x) => x.status === s).length;
    const failed = count('error');
    const fresh = count('done');
    const skipped = count('skipped') + count('stopped') + state.batch.filter((x) => x.existing && x.choice === 'skip' && x.status === 'ready').length;
    const rows = state.batch.map((it) => `<tr><td class="strong">${esc(it.tableName)}</td><td class="muted">${esc(it.origin)}${it.repaired ? '（已自动整理）' : ''}</td><td>${badgeFor(it)}${it.status === 'error' ? `<span class="small muted"> ${esc(it.error)}</span> <button type="button" class="btn btn-link btn-sm" data-action="retry-item" data-key="${esc(it.key)}">重试</button>` : ''}</td></tr>`).join('');
    const needRelations = state.batch.filter((x) => x.status === 'done' || x.status === 'updated').length >= 2;
    return `
      <div class="done-hero"><div class="done-icon">✓</div><div><div class="strong">${failed ? '导入完成，有失败项' : '导入完成'}</div>
        <div class="done-stats"><span><b>${fresh}</b>新入库</span><span><b>${count('updated')}</b>更新</span><span><b>${skipped}</b>跳过</span><span><b>${failed}</b>失败</span></div></div>${mark(1, '结果汇总，失败可重试')}</div>
      <div class="table-wrap"><table class="table"><thead><tr><th>表名</th><th>来源</th><th style="width:300px">结果</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="section-title" style="margin-top:4px">接下来</div>
      <div class="next-steps">
        <div class="next-step"><span class="entry-icon">${ICON.file}</span><div class="next-step-text"><div class="strong">设置可用智能体</div><div class="help">本批 ${fresh} 张新表当前对${state.scope.choice === 'all' ? '全部智能体' : '指定的智能体'}可用</div></div><button type="button" class="btn btn-secondary btn-sm" data-action="open-scope">设置</button>${mark(2, '下一步：可用智能体')}</div>
        ${needRelations ? `<div class="next-step"><span class="entry-icon">${ICON.db}</span><div class="next-step-text"><div class="strong">推断关联关系</div><div class="help">本批有多张表。让 AI 推断表之间的关联，确认后才会保存。</div></div><button type="button" class="btn btn-secondary btn-sm" data-action="done-relations">推断</button>${mark(3, '下一步：关联关系')}</div>` : ''}
      </div>`;
  }

  // ----- 可用智能体弹框（沿用现有交互） -----
  function scopeModalHtml() {
    const d = state.scopeDraft;
    const ids = d.ids;
    return `<div class="overlay is-nested"><div class="modal modal-lg" role="dialog" aria-modal="true" aria-label="设置本批新表可用智能体">
      <div class="modal-head"><h3 class="modal-title">设置本批新表可用智能体</h3><button type="button" class="modal-close" data-action="scope-cancel" aria-label="关闭">×</button></div>
      <div class="modal-body"><div class="form-section">
        <div class="choice-list">
          <label><input type="radio" class="radio" name="scope-choice" ${d.choice === 'all' ? 'checked' : ''} data-change="scope-choice" data-choice="all">全部智能体（默认）</label>
          <label><input type="radio" class="radio" name="scope-choice" ${d.choice === 'specified' ? 'checked' : ''} data-change="scope-choice" data-choice="specified">仅指定智能体</label>
        </div>
        <div class="agent-list">${AGENTS.map((a) => `<label><input type="checkbox" class="checkbox" ${ids.indexOf(a.id) >= 0 ? 'checked' : ''} data-change="scope-agent" value="${a.id}"><span>${esc(a.name)}</span></label>`).join('')}</div>
        ${d.choice === 'specified' && ids.length === 0 ? '<div class="small help-warning">请选择至少一个智能体，或选择全部智能体</div>' : ''}
        <div class="help">默认全部可用；指定后仅选中的智能体可用，对后续分析及尚未加载的数据生效。只作用于本批新表。</div>
      </div></div>
      <div class="modal-foot"><button type="button" class="btn btn-secondary" data-action="scope-cancel">取消</button><button type="button" class="btn btn-primary" data-action="scope-save" ${d.choice === 'specified' && !ids.length ? 'disabled' : ''}>保存</button></div>
    </div></div>`;
  }

  // ----- 新建连接器弹框 -----
  function connectorModalHtml() {
    const n = state.nc;
    const field = (id, label, extra) => `<div class="field"><label class="label" for="${id}">${label} <span class="required">*</span></label><input class="input" id="${id}" data-input="nc" data-field="${id.slice(3)}" value="${esc(n[id.slice(3)])}" ${extra || ''}></div>`;
    return `<div class="overlay is-nested"><div class="modal modal-lg" role="dialog" aria-modal="true" aria-label="新建连接器">
      <div class="modal-head"><h3 class="modal-title">新建连接器</h3><button type="button" class="modal-close" data-action="close-connector" aria-label="关闭">×</button></div>
      <div class="modal-body"><div class="form-section">
        ${field('nc-name', '名称', 'placeholder="如：订单库（生产只读）"')}
        <div class="form-grid-2">
          <div class="field"><label class="label" for="nc-db">数据库类型 <span class="required">*</span></label><select class="select" id="nc-db" data-change="nc-db"><option value="mysql" ${n.db === 'mysql' ? 'selected' : ''}>MySQL</option><option value="postgresql" ${n.db === 'postgresql' ? 'selected' : ''}>PostgreSQL</option></select></div>
          ${field('nc-database', '数据库名')}
        </div>
        <div class="form-grid-2">
          ${field('nc-host', '主机')}
          <div class="field"><label class="label" for="nc-port">端口 <span class="required">*</span></label><input class="input" id="nc-port" data-input="nc" data-field="port" value="${esc(n.port)}"></div>
        </div>
        <div class="form-grid-2">
          ${field('nc-user', '用户名')}
          <div class="field"><label class="label" for="nc-pass">密码 <span class="required">*</span></label><input class="input" id="nc-pass" type="password" data-input="nc" data-field="pass" value="${esc(n.pass)}"></div>
        </div>
        <div class="cell-flex"><button type="button" class="btn btn-secondary" data-action="test-connector" ${n.test === 'testing' ? 'disabled' : ''}>${n.test === 'testing' ? '测试中...' : '测试连接'}</button><span class="small" id="nc-result" style="${n.test === 'ok' ? 'color:var(--color-success-600)' : ''}">${n.test === 'ok' ? `连接成功: ${DB_LABEL[n.db]} ${n.db === 'mysql' ? '8.0.36' : '14.5'}` : ''}</span></div>
      </div></div>
      <div class="modal-foot"><button type="button" class="btn btn-secondary" data-action="close-connector">取消</button><button type="button" class="btn btn-primary" data-action="save-connector">保存</button></div>
    </div></div>`;
  }

  // ----- 关联关系 -----
  function registeredTables() {
    const names = [];
    LIST_ROWS.forEach((r) => { if (names.indexOf(r.name) < 0) names.push(r.name); });
    state.batch.forEach((it) => { if ((it.status === 'done' || it.status === 'updated') && names.indexOf(it.tableName) < 0) names.push(it.tableName); });
    return names;
  }

  function columnsOf(table) {
    const db = DB_TABLES.find((t) => t.name === table);
    if (db) return db.columns.map((c) => c.name);
    const schema = Object.keys(SCHEMAS).map((k) => SCHEMAS[k]).find((s) => s.table === table);
    if (schema) return schema.columns.map((c) => c.name);
    const it = state.batch.find((x) => x.tableName === table);
    return it ? it.columns.map((c) => c.name) : ['id', 'name', 'created_at'];
  }

  // 只保留两端都是已注册表的候选，且不与已保存的关联重复
  function isRegisteredRelation(c) {
    const names = registeredTables();
    const tableOf = (side) => side.split('.')[0];
    return names.indexOf(tableOf(c.from)) >= 0 && names.indexOf(tableOf(c.to)) >= 0
      && !state.relSaved.some((r) => r.from === c.from && r.to === c.to);
  }

  function relationsHtml() {
    const cands = state.relCandidates;
    const candRows = cands.map((c) => `<tr><td><input type="checkbox" class="checkbox" ${c.checked ? 'checked' : ''} data-change="rel-check" data-id="${c.id}" aria-label="选择关联"></td><td class="mono small">${esc(c.from)} <span class="muted">→</span> ${esc(c.to)}</td><td class="nowrap">${esc(c.type)}</td><td class="small muted">${esc(c.reason)}</td></tr>`).join('');
    const allChecked = cands.length > 0 && cands.every((c) => c.checked);
    const checkedCount = cands.filter((c) => c.checked).length;
    const savedRows = state.relSaved.map((r) => `<tr><td class="mono small">${esc(r.from)} <span class="muted">→</span> ${esc(r.to)}</td><td>${esc(r.type)}</td><td class="small muted">${esc(r.origin)}</td><td><div class="cell-actions"><button type="button" class="btn btn-danger-ghost btn-sm btn-xs-text" data-action="rel-delete" data-id="${esc(r.id)}">删除</button></div></td></tr>`).join('');
    const tables = registeredTables();
    const m = state.relManual;
    const fromTable = m.fromTable || tables[0] || '';
    const toTable = m.toTable || tables[1] || tables[0] || '';
    const fromCols = columnsOf(fromTable);
    const toCols = columnsOf(toTable);
    const select = (fieldLabel, options, current) => `<select class="select select-sm" data-change="manual" data-field="${fieldLabel}" aria-label="${fieldLabel}">${(options.length ? options : ['']).map((v) => `<option value="${esc(v)}" ${v === current ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>`;
    return `<div class="overlay"><div class="modal modal-xl" role="dialog" aria-modal="true" aria-label="关联关系管理">
      <div class="modal-head"><h3 class="modal-title">关联关系管理</h3><button type="button" class="modal-close" data-action="rel-close" aria-label="关闭">×</button></div>
      <div class="modal-body">
        <div class="section-head" style="margin-bottom:8px"><span class="section-title">待确认的推断结果（${cands.length}）</span><span class="help">${cands.length ? (state.relFromBatch ? '来自刚才导入的这一批表' : '来自已注册的表') + '；勾选后保存' : '点「自动推断关联」，AI 会分析已注册的表并给出候选'}</span>${mark(1, '推断结果先确认再保存')}</div>
        ${cands.length ? `<div class="table-wrap"><table class="table"><thead><tr><th style="width:40px"><input type="checkbox" class="checkbox" ${allChecked ? 'checked' : ''} data-change="rel-check-all" aria-label="全选"></th><th>关系（源字段 → 目标字段）</th><th style="width:90px">类型</th><th style="width:40%">依据</th></tr></thead><tbody>${candRows}</tbody></table></div>
          <div style="display:flex;justify-content:flex-end;margin-top:8px"><button type="button" class="btn btn-primary btn-sm" data-action="rel-save-candidates" ${checkedCount ? '' : 'disabled'}>保存选中的关联（${checkedCount}）</button></div>`
        : '<div class="review-empty" style="border:1px dashed var(--border-default)">暂无待确认的推断结果。</div>'}
        <div class="section-head" style="margin-top:20px"><span class="section-title">已保存的关联（${state.relSaved.length}）</span><span class="spacer"></span><button type="button" class="btn btn-secondary btn-sm" data-action="rel-infer" ${state.relInferring ? 'disabled' : ''}>${state.relInferring ? '推断中...' : '自动推断关联'}</button></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>关系（源字段 → 目标字段）</th><th style="width:110px">类型</th><th style="width:220px">来源</th><th style="width:90px">操作</th></tr></thead><tbody>${savedRows || '<tr><td colspan="4" class="muted center" style="padding:20px">暂无关联关系</td></tr>'}</tbody></table></div>
        <div class="section-title" style="margin-top:20px">手动添加 ${mark(2, '手动添加改为下拉选择')}</div>
        <div class="manual-add">
          ${select('fromTable', tables, fromTable)}${select('fromCol', fromCols, m.fromCol && fromCols.indexOf(m.fromCol) >= 0 ? m.fromCol : fromCols[0])}<span class="muted">→</span>${select('toTable', tables, toTable)}${select('toCol', toCols, m.toCol && toCols.indexOf(m.toCol) >= 0 ? m.toCol : toCols[0])}
          <select class="select select-sm" data-change="manual" data-field="type" aria-label="类型">${['多对一', '一对多', '一对一', '多对多'].map((t) => `<option ${t === (m.type || '多对一') ? 'selected' : ''}>${t}</option>`).join('')}</select>
          <button type="button" class="btn btn-secondary btn-sm" data-action="rel-add" ${tables.length < 2 ? 'disabled' : ''}>添加</button>
        </div>
      </div>
      <div class="modal-foot"><button type="button" class="btn btn-secondary" data-action="rel-close">关闭</button></div>
    </div></div>`;
  }

  function renderRelations() { $('#app-overlay').innerHTML = relationsHtml(); }

  // ===== 场景与视图切换 =====
  function renderScene() {
    clearTimers();
    state.runId += 1;
    const id = state.scene;
    $('#app-overlay').innerHTML = '';
    state.enumDraft = null;
    if (id === 'compare') { renderCompare(); renderNotes('compare', NOTES.compare); return; }
    renderNotes(id, NOTES[id] || []);
    if (id === 'list-empty') { $('#app-content').innerHTML = pageHtml('empty'); return; }
    $('#app-content').innerHTML = pageHtml('list');
    if (id === 'list') return;
    if (id === 'relations') {
      Object.assign(state, { relCandidates: [], relSaved: REL_SAVED_INIT.slice(), relInferring: false, relFromBatch: false, relManual: {}, batch: [] });
      renderRelations();
      return;
    }
    initWizardScene(id);
    renderWizard();
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll('.proto-switch button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.view === view)));
    $('#compare').hidden = view !== 'compare';
    $('#demo').hidden = view !== 'demo';
    $('#scene-field').hidden = view !== 'demo';
    $('#lang-field').hidden = view !== 'demo';
    if (view === 'demo') {
      state.scene = $('#scene').value || SCENES[0].id;
      renderScene();
    } else if (state.scene !== 'compare') {
      // 流程对比图保留已渲染的结果，这里只把说明面板切回来
      state.scene = 'compare';
      renderNotes('compare', NOTES.compare);
    }
  }

  function buildSceneSelect() {
    const select = $('#scene');
    let group = '';
    SCENES.forEach((s) => {
      if (s.group !== group) {
        const opt = new Option(s.group, s.group);
        opt.disabled = true;
        select.add(opt);
        group = s.group;
      }
      select.add(new Option(s.label, s.id));
    });
  }

  // ===== 入库模拟 =====
  function saveAll() {
    const items = state.batch.filter(isActiveItem);
    const bad = items.find((it) => !String(it.tableName || '').trim());
    if (bad) {
      state.activeKey = bad.key;
      renderWizard();
      const input = $(`#wizard-overlay [data-input="edit-table-name"][data-key="${bad.key}"]`);
      if (input) { input.style.borderColor = 'var(--color-danger-500)'; input.style.boxShadow = '0 0 0 2px var(--color-danger-100)'; input.focus(); }
      toast('表名不能为空');
      return;
    }
    state.saving = true;
    const queue = items.slice();
    const run = state.runId;
    renderWizard();
    const next = () => {
      if (run !== state.runId) return;
      const it = queue.shift();
      if (!it) { state.saving = false; state.step = 4; state.activeKey = null; renderWizard(); return; }
      it.status = 'saving';
      state.activeKey = it.key;
      renderWizard();
      later(() => {
        if (run !== state.runId) return;
        it.status = it.existing ? 'updated' : 'done';
        renderWizard();
        later(next, 180);
      }, 520);
    };
    next();
  }

  function retryItem(key) {
    const it = state.batch.find((x) => x.key === key);
    if (!it) return;
    const run = state.runId;
    it.status = 'saving'; it.error = '';
    renderWizard();
    later(() => {
      if (run !== state.runId) return;
      it.status = it.existing ? 'updated' : 'done';
      renderWizard();
      toast('重试成功');
    }, 700);
  }

  function closeWizard() {
    state.scene = 'list';
    $('#scene').value = 'list';
    renderScene();
  }

  // ===== 事件 =====
  function onClick(e) {
    if (e.target.closest('[data-mark]')) {
      const n = e.target.closest('[data-mark]').dataset.mark;
      const note = $(`.note[data-note="${n}"]`, $('#notes-body'));
      if (note) {
        document.querySelectorAll('.note.active').forEach((x) => x.classList.remove('active'));
        note.classList.add('active');
        note.scrollIntoView({ block: 'nearest' });
      }
      return;
    }
    if (e.target.closest('[data-goto]')) { switchView('compare'); return; }

    const el = e.target.closest('[data-action]');
    if (!el) return;
    const act = el.dataset.action;
    const it = () => state.batch.find((x) => x.key === (el.dataset.key || state.activeKey));

    switch (act) {
      case 'open-wizard': resetWizard(); state.source = el.dataset.source || null; renderWizard(); return;
      case 'w-close': closeWizard(); return;
      case 'done-finish': closeWizard(); return;
      case 'open-relations':
        Object.assign(state, { relCandidates: [], relSaved: REL_SAVED_INIT.slice(), relInferring: false, relFromBatch: false, relManual: {} });
        renderRelations();
        return;
      case 'rel-close':
        // 从向导完成页进来时，关闭后回到向导，而不是把向导一起清掉
        if (state.relFromWizard) {
          state.relFromWizard = false;
          state.scene = wizardSceneId();
          $('#scene').value = state.scene;
          renderNotes(state.scene, NOTES[state.scene]);
          renderWizard();
        } else {
          $('#app-overlay').innerHTML = '';
        }
        return;
      case 'rel-infer': {
        state.relInferring = true; renderRelations();
        const run = state.runId;
        later(() => {
          if (run !== state.runId) return;
          state.relCandidates = REL_CANDIDATE_POOL.filter((c) => isRegisteredRelation(c)).map((c, i) => ({ id: `c${Date.now() + i}`, from: c.from, to: c.to, type: c.type, reason: c.reason, checked: false }));
          state.relInferring = false;
          renderRelations();
          toast(`AI 找到 ${state.relCandidates.length} 条可能的关联，请确认`);
        }, 900);
        return;
      }
      case 'rel-save-candidates': {
        const chosen = state.relCandidates.filter((c) => c.checked);
        chosen.forEach((c) => state.relSaved.push({ id: `r${state.relNextId++}`, from: c.from, to: c.to, type: c.type, origin: '自动推断 · 刚刚' }));
        state.relCandidates = state.relCandidates.filter((c) => !c.checked);
        renderRelations();
        toast(`已保存 ${chosen.length} 条关联`);
        return;
      }
      case 'rel-delete': state.relSaved = state.relSaved.filter((r) => r.id !== el.dataset.id); renderRelations(); return;
      case 'rel-add': {
        const m = state.relManual; const tables = registeredTables();
        const ft = m.fromTable || tables[0]; const tt = m.toTable || tables[1];
        const fc = m.fromCol || columnsOf(ft)[0]; const tc = m.toCol || columnsOf(tt)[0];
        state.relSaved.push({ id: `r${state.relNextId++}`, from: `${ft}.${fc}`, to: `${tt}.${tc}`, type: m.type || '多对一', origin: '手动添加' });
        renderRelations(); toast('关联已添加');
        return;
      }
      case 'done-relations': {
        // 只推断本批刚入库的表；已在「已保存」里的不重复出现
        const names = state.batch.filter((x) => x.status === 'done' || x.status === 'updated').map((x) => x.tableName);
        const saved = state.relSaved.map((r) => `${r.from}|${r.to}`);
        state.relCandidates = REL_CANDIDATE_POOL.filter((c) => names.some((n) => c.from.indexOf(`${n}.`) === 0) && saved.indexOf(`${c.from}|${c.to}`) < 0)
          .map((c, i) => ({ id: `b${Date.now() + i}`, from: c.from, to: c.to, type: c.type, reason: c.reason, checked: false }));
        state.relFromBatch = true; state.relInferring = false; state.relFromWizard = true;
        state.scene = 'relations';
        $('#scene').value = 'relations';
        renderNotes('relations', NOTES.relations);
        renderRelations();
        toast(`已根据本批的表推断出 ${state.relCandidates.length} 条可能的关联，请确认`);
        return;
      }
      default: break;
    }

    if (act === 'pick-source') { state.source = el.dataset.source; renderWizard(); return; }
    // 「源已失效」行内修复：带着这张表的上下文重新上传，解析后判为已存在
    if (act === 'reupload') { resetWizard(); useFile('repair'); renderWizard(); toast('这张表之前从「供应商三季度报价.xls」导入，请选择同一文件'); return; }
    // 审核页字段表最前面的删除图标：删掉的字段不写入元数据，列在字段表上方，可以撤销
    if (act === 'col-delete') {
      const target = state.batch.find((x) => x.key === el.dataset.key);
      if (!target) return;
      const list = state.excluded[target.origin] || [];
      if (list.indexOf(el.dataset.col) < 0) list.push(el.dataset.col);
      state.excluded[target.origin] = list;
      renderWizard(); return;
    }
    if (act === 'col-restore') {
      const target = state.batch.find((x) => x.key === el.dataset.key);
      if (target) state.excluded[target.origin] = (state.excluded[target.origin] || []).filter((n) => n !== el.dataset.col);
      renderWizard(); return;
    }
    if (act === 'col-restore-all') {
      const target = state.batch.find((x) => x.key === el.dataset.key);
      if (target) state.excluded[target.origin] = [];
      renderWizard(); return;
    }
    // 枚举值在小弹窗里逐行填写：一行一个，值和含义分开，保存时才写回字段
    if (act === 'enum-edit') {
      const col = state.batch.find((x) => x.key === el.dataset.key).columns[Number(el.dataset.index)];
      const rows = col.enum_values.map(enumParts);
      state.enumDraft = { key: el.dataset.key, index: Number(el.dataset.index), rows: rows.length ? rows : [{ value: '', label: '' }], error: '', errorRow: -1, focus: 'value', focusRow: 0 };
      renderWizard(); return;
    }
    if (act === 'enum-row-add') {
      const d = state.enumDraft;
      d.rows.push({ value: '', label: '' });
      d.focus = 'value'; d.focusRow = d.rows.length - 1;
      renderWizard(); return;
    }
    if (act === 'enum-row-delete') {
      const d = state.enumDraft;
      d.rows.splice(Number(el.dataset.row), 1);
      // 删光了也留一个空行，弹窗不会看起来是坏的
      if (!d.rows.length) { d.rows.push({ value: '', label: '' }); d.focus = 'value'; d.focusRow = 0; }
      renderWizard(); return;
    }
    if (act === 'enum-cancel') { state.enumDraft = null; renderWizard(); return; }
    if (act === 'enum-save') {
      const d = state.enumDraft;
      d.rows.forEach((r) => { r.value = r.value.trim(); r.label = r.label.trim(); });
      // 填了含义却没填值的行存不下来，指出来让人补
      const bad = d.rows.findIndex((r) => !r.value && r.label);
      if (bad >= 0) { d.error = `第 ${bad + 1} 个枚举值填了含义，但没有填值`; d.errorRow = bad; d.focus = 'value'; d.focusRow = bad; renderWizard(); return; }
      const col = state.batch.find((x) => x.key === d.key).columns[d.index];
      col.enum_values = d.rows.filter((r) => r.value).map((r) => (r.label ? `${r.value}=${r.label}` : r.value));
      state.enumDraft = null;
      renderWizard();
      toast(col.enum_values.length ? `已保存 ${col.enum_values.length} 个枚举值` : '已清空枚举值');
      return;
    }
    if (act === 'toggle-sample-menu') { state.sampleMenuOpen = !state.sampleMenuOpen; renderWizard(); return; }
    if (act === 'choose-file') { useFile(el.dataset.file); renderWizard(); return; }
    if (act === 'clear-file' || act === 'rechoose-file') { state.file = null; state.batch = []; state.step = 1; state.sampleMenuOpen = true; renderWizard(); return; }
    if (act === 'toggle-fmt') { state.fmtOpen = !state.fmtOpen; renderWizard(); return; }
    if (act === 'open-connector-modal') { state.nc = { db: 'postgresql', name: '', database: '', host: '', port: DEFAULT_PORT.postgresql, user: '', pass: '', test: '' }; state.connectorModal = true; renderWizard(); return; }
    if (act === 'close-connector') { state.connectorModal = false; state.nc = null; renderWizard(); return; }
    if (act === 'test-connector') {
      state.nc.test = 'testing'; renderWizard();
      const run = state.runId;
      later(() => { if (run !== state.runId || !state.nc) return; state.nc.test = 'ok'; renderWizard(); }, 700);
      return;
    }
    if (act === 'save-connector') {
      const n = state.nc;
      if (!n.name.trim() || !n.database.trim() || !n.host.trim()) { toast('请填写名称、数据库名和主机'); return; }
      const id = `c${Date.now()}`;
      state.connectors.push({ id, name: n.name.trim(), db: n.db, host: n.host.trim(), port: Number(n.port) || 0, database: n.database.trim() });
      state.connectorId = id;
      state.connectorModal = false; state.nc = null; state.source = 'db';
      renderWizard(); toast('连接器已保存');
      return;
    }
    if (act === 'w-next') {
      if (state.step === 1) {
        if (state.source === 'db') { state.step = 2; renderWizard(); }
        else if (state.file) {
          const allOk = state.file.sheets.every((s) => s.verdict === 'ok');
          state.step = allOk ? 3 : 2;
          if (allOk) buildBatch();
          renderWizard();
        }
      } else if (state.step === 2 && selectedCount()) {
        state.step = 3; buildBatch(); renderWizard();
      }
      return;
    }
    if (act === 'w-back') {
      if (state.step === 3) state.step = 2;
      else if (state.step === 2) state.step = 1;
      renderWizard();
      return;
    }
    if (act === 'toggle-open-sheet') { state.sheetOpen[el.dataset.sheet] = !state.sheetOpen[el.dataset.sheet]; renderWizard(); return; }
    if (act === 'set-header-row') {
      state.headerRow[el.dataset.sheet] = Number(el.dataset.row);
      renderWizard();
      return;
    }
    if (act === 'pick-item') { state.activeKey = el.dataset.key; renderWizard(); return; }
    if (act === 'skip-item') {
      const target = it();
      if (!target || target.status !== 'ready' && target.status !== 'skipped') return;
      target.status = target.status === 'skipped' ? 'ready' : 'skipped';
      renderWizard();
      return;
    }
    if (act === 'reparse-item') {
      const target = it();
      target.status = 'parsing'; startParsing([target]); renderWizard();
      return;
    }
    if (act === 'stop-parsing') {
      state.batch.forEach((x) => { if (x.status === 'parsing') x.status = 'stopped'; });
      renderWizard(); toast('已停止解析，已完成的表可以继续审核');
      return;
    }
    if (act === 'reparse-all') {
      // 从停下的地方继续：只重新提交未解析的表，已解析的不动
      const pending = state.batch.filter((x) => x.status === 'stopped');
      pending.forEach((x) => { x.status = 'parsing'; });
      startParsing(pending); renderWizard();
      return;
    }
    if (act === 'open-scope') { state.scopeDraft = { choice: state.scope.choice, ids: state.scope.ids.slice() }; state.scopeModal = true; renderWizard(); return; }
    if (act === 'scope-cancel') { state.scopeModal = false; state.scopeDraft = null; renderWizard(); return; }
    if (act === 'scope-save') {
      state.scope = { choice: state.scopeDraft.choice, ids: state.scopeDraft.ids.slice() };
      state.scopeModal = false; state.scopeDraft = null;
      renderWizard(); toast('已更新本批新表的可用智能体，入库时生效');
      return;
    }
    if (act === 'save-all') { saveAll(); return; }
    if (act === 'retry-item') { retryItem(el.dataset.key); return; }
  }

  function onChange(e) {
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const kind = el.dataset.change;
    const item = state.batch.find((x) => x.key === el.dataset.key);
    if (kind === 'pick-connector') { state.connectorId = el.value; renderWizard(); return; }
    if (kind === 'nc-db') { state.nc.db = el.value; state.nc.port = DEFAULT_PORT[el.value]; state.nc.test = ''; renderWizard(); return; }
    if (kind === 'toggle-sheet') { state.sheetSel[el.dataset.sheet] = el.checked; renderWizard(); return; }
    if (kind === 'toggle-table') {
      const name = el.dataset.name;
      // 已导入的表不可选择（复选框已禁用，这里兜底）
      const t = DB_TABLES.find((x) => x.name === name);
      if (!t || t.importedAt) return;
      if (el.checked && state.picked.indexOf(name) < 0) state.picked.push(name);
      if (!el.checked) state.picked = state.picked.filter((n) => n !== name);
      renderWizard(); return;
    }
    if (kind === 'select-all-unimported') {
      const fresh = visibleTables().filter((t) => !t.importedAt).map((t) => t.name);
      state.picked = el.checked ? state.picked.concat(fresh.filter((n) => state.picked.indexOf(n) < 0)) : state.picked.filter((n) => fresh.indexOf(n) < 0);
      renderWizard(); return;
    }
    if (kind === 'existing-choice' && item) { item.choice = el.dataset.choice; renderWizard(); return; }
    if (kind === 'scope-choice') { state.scopeDraft.choice = el.dataset.choice; if (el.dataset.choice === 'all') state.scopeDraft.ids = []; renderWizard(); return; }
    if (kind === 'scope-agent') {
      const ids = state.scopeDraft.ids;
      if (el.checked && ids.indexOf(el.value) < 0) ids.push(el.value);
      if (!el.checked) state.scopeDraft.ids = ids.filter((x) => x !== el.value);
      state.scopeDraft.choice = 'specified';
      renderWizard(); return;
    }
    if (kind === 'rel-check') {
      const c = state.relCandidates.find((x) => x.id === el.dataset.id);
      if (c) c.checked = el.checked;
      renderRelations(); return;
    }
    if (kind === 'rel-check-all') { state.relCandidates.forEach((c) => { c.checked = el.checked; }); renderRelations(); return; }
    if (kind === 'manual') {
      state.relManual[el.dataset.field] = el.value;
      if (el.dataset.field === 'fromTable' || el.dataset.field === 'toTable') state.relManual[el.dataset.field === 'fromTable' ? 'fromCol' : 'toCol'] = null;
      renderRelations(); return;
    }
    if (kind === 'col-type' && item) { item.columns[Number(el.dataset.index)].data_type = el.value; return; }
  }

  function onInput(e) {
    const el = e.target.closest('[data-input]');
    if (!el) return;
    const kind = el.dataset.input;
    if (kind === 'pick-query') { state.pickQuery = el.value; renderWizard(); return; }
    if (kind === 'nc') { state.nc[el.dataset.field] = el.value; return; }
    if (kind === 'enum-row') {
      const d = state.enumDraft;
      d.rows[Number(el.dataset.row)][el.dataset.field] = el.value;
      // 改过出错的行就去掉红框和提示；不整体重绘，否则输入会被打断
      if (d.errorRow === Number(el.dataset.row)) {
        d.errorRow = -1; d.error = '';
        el.closest('.enum-row').classList.remove('is-error');
        const err = document.querySelector('.modal-sm .foot-left');
        if (err) err.textContent = '';
      }
      return;
    }
    const item = state.batch.find((x) => x.key === el.dataset.key);
    if (!item) return;
    if (kind === 'col') {
      const col = item.columns[Number(el.dataset.index)];
      col[el.dataset.field] = el.value;
      // 用户改过的语义名称不再标来源
      if (el.dataset.field === 'semantic_name') {
        col.sem_source = 'user';
        const hint = el.parentElement.querySelector('.sem-hint');
        if (hint) hint.remove();
      }
      return;
    }
    if (kind === 'edit-table-name') {
      item.tableName = el.value;
      el.style.borderColor = ''; el.style.boxShadow = '';
      const listName = $(`.review-item[data-key="${item.key}"] .strong`);
      if (listName) listName.textContent = item.tableName || '（未命名）';
      return;
    }
    if (kind === 'edit-desc') item.description = el.value;
  }

  function onKey(e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const el = e.target.closest('[role="button"][data-action]');
    if (!el) return;
    e.preventDefault();
    el.click();
  }

  // 枚举值小弹窗：在「值」里回车跳到同一行的「含义」，在「含义」里回车新增一行；Esc 不保存关闭
  // 输入法组字时的按键不算（中文输入法用回车选词）
  function onKeydown(e) {
    if (!state.enumDraft || e.isComposing) return;
    if (e.key === 'Escape') { e.preventDefault(); state.enumDraft = null; renderWizard(); return; }
    const el = e.target.closest('[data-input="enum-row"]');
    if (!el || e.key !== 'Enter') return;
    e.preventDefault();
    if (el.dataset.field === 'value') {
      el.closest('.enum-row').querySelector('[data-field="label"]').focus();
      return;
    }
    state.enumDraft.rows.push({ value: '', label: '' });
    state.enumDraft.focus = 'value'; state.enumDraft.focusRow = state.enumDraft.rows.length - 1;
    renderWizard();
  }

  // ===== 启动 =====
  buildSceneSelect();
  $('#scene').addEventListener('change', (e) => { state.scene = e.target.value; renderScene(); });
  document.querySelectorAll('.proto-switch button').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));
  // 模拟租户的默认语言：切换后重新加载当前场景（AI 生成的文字随之变化，原始数据不变）
  document.querySelectorAll('#lang-field button').forEach((b) => b.addEventListener('click', () => {
    if (state.lang === b.dataset.lang) return;
    state.lang = b.dataset.lang;
    document.querySelectorAll('#lang-field button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    renderScene();
  }));
  $('#notes-toggle').addEventListener('click', (e) => {
    const hidden = document.body.classList.toggle('notes-hidden');
    e.currentTarget.textContent = hidden ? '显示设计说明' : '隐藏设计说明';
    e.currentTarget.setAttribute('aria-pressed', String(!hidden));
  });
  document.addEventListener('click', onClick);
  document.addEventListener('click', (e) => {
    // 点击空白处收起示例文件菜单
    if (!state.sampleMenuOpen || $('#demo').hidden) return;
    if (e.target.closest('.sample-menu') || e.target.closest('[data-action="toggle-sample-menu"]')) return;
    state.sampleMenuOpen = false;
    if ($('#wizard-overlay')) renderWizard();
  });
  document.addEventListener('change', onChange);
  document.addEventListener('input', onInput);
  document.addEventListener('keydown', onKey);
  document.addEventListener('keydown', onKeydown);
  renderScene();
  switchView('compare');
})();
