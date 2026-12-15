# 批量多来源名录抓取 · 闭环法人手机（规模化扩量）

> 适用：目标市场 CN、只挖 `mobile`（加微信/发短信场景）、且需要**大批量**（数百~数千家/轮）。
> 与 `cn-directory-mobile-playbook.md` 的单家/小批打法互补：后者逐家核验，本 playbook 按列表页批量闭环，两者共用同一套「同页姓名一致闭环」证据标准。

## 1. 来源站全景（2026-12 实测）

| 来源站 | 列表页格式 | 闭环字段 | 闭环率 | 批量能力 | 反爬敏感度 |
|---|---|---|---|---|---|
| **b2b168.com（八方资源网）** | `https://www.b2b168.com/<省>-<市>-<行业>/` | 移动电话 + 法人代表或负责人/法定代表人 | ~80% | ★★★ 每页 10-80 家 | 中（delay≥0.12s，每轮 ≤40 页） |
| **qiyeku.cn（企业库）** | `https://www.qiyeku.cn/huangye/<省>_<行业>_<分页>.html` 或 b2b 商铺页 | 联系人+手机+法定代表人 / 法人+在线联系 | ~90% | ★★ 每页约 20 家 | 高（列表页连抓 >5 页触发 503，冷却 60s+） |
| **likuso.com（利酷搜）** | 详情页 `https://www.likuso.com/city<N>/<id>.html` | 法定代表人 + 企业相关手机号 | 中 | 列表页动态加载，需搜索发现 URL | 低 |
| yunhuangye.com（云黄页） | `b2b/<id>.html` | 联系人+手机+法定代表人 | 高 | 曾有，当前 404 | 低 |
| 11467.com（顺企网） | 列表页 | 联系人+电话+法人 | 中 | 429 限流严重 | 高 |

**已排除**：qyml.curtao.com（手机号打码 1386***2510）、mingluji.com（详情页无手机号）、企查查/天眼查/爱企查（需登录付费）。

**待验证候选**：huangye88.com、makepolo.com、worlduc.com、qygxhy.cn、xizhi.com、yellowurl.cn——接入前先验证详情页是否含「法人+手机」闭环。

## 2. b2b168 省-市-行业列表页

URL 规律：`https://www.b2b168.com/<省拼音>-<市拼音>-<行业拼音>/`

已验证有效组合示例：
- 直辖市：`shanghai-jixie` / `shanghai-wujin` / `shanghai-dianzi` / `shanghai-dianqi` / `shanghai-suliao` / `shanghai-baozhuang` / `shanghai-yinshua` / `shanghai-shicai` / `shanghai-jiaju` / `shanghai-yiliao` / `shanghai-huagong` / `shanghai-wanju` / `shanghai-fushi` / `shanghai-shipin`；`beijing-jixie/wujin/dianzi/dianqi/suliao/baozhuang/jiaju/yinshua/fushi`；`tianjin-jixie/wujin/dianzi/dianqi/suliao/baozhuang/yinshua/shipin`；`chongqing-jixie/wujin/dianzi/dianqi/suliao/shipin/jiaju/baozhuang`
- 省-市-行业：`jiangsu-suzhou-jixie` / `jiangsu-wuxi-wujin` / `jiangsu-changzhou-dianzi` / `zhejiang-wenzhou-jixie` / `zhejiang-jinhua-wujin` / `shandong-qingdao-jixie` / `hunan-changsha-jixie` / `sichuan-chengdu-wujin` / `fujian-xiamen-dianzi` / `liaoning-dalian-jixie` / `hebei-baoding-jixie` / `hebei-shijiazhuang-jixie`

注意：格式是「省-市-行业」三段的才有效（`jiangsu-suzhou-jixie`），两段 `suzhou-jixie` 无效；广东 `guangdong-dongguan-wujin` 无效（广东格式不同）。

**如何扩充新列表页**：WebSearch `b2b168.com <省> <市> <行业> 黄页` 或直接试 `https://www.b2b168.com/<省>-<市>-<行业>/`，用 `curl` 验证页面含 `c168-` 详情链接即有效。

## 3. qiyeku 列表页编码

URL：`https://www.qiyeku.cn/huangye/<省编码>_<行业编码>_<分页>.html`

- 省份编码：128=广东、289=江苏、426=浙江、737=山东、907=河北、1109=河南、1403=湖北、1309=福建、530=四川、1816=湖南、1967=辽宁、2082=天津
- 行业编码：104=金属制品业、105=通用设备、100=橡胶塑料、85=食品、84=农副食品、88=纺织、89=服饰、93=造纸、92=家具、90=化工、94=印刷、3=制造业大类
- 反爬：列表页连续抓 >5 页触发 503「服务不可用」，冷却 60s+ 恢复；详情页（`m.qiyeku.cn/hy<id>`）较稳。被封时降低频率或换通道。

## 4. 脚本与命令

```bash
# A. 多来源批量抓取（列表页 → 详情页并发 → 闭环 → 自动导入）
python scripts/multi_source_crawl.py --lists <列表页清单.txt> --campaign <campaign> \
    --out-dir /tmp/msc --workers 8 --target <本轮目标> \
    --exclude-values /tmp/known_values.txt --max-lists 40 --max-per-list 60

# B. 每小时执行器（automation 用；自动递增 rotate 轮转、b2b168+qiyeku 双通道）
python scripts/hourly_b2b_crawl.py --campaign <campaign> --max-lists 40 --max-per-list 60 --delay 0.12

# C. qiyeku b2b 商铺页 URL 批量导入（搜索通道，绕过 done.txt）
python scripts/b2b_urls_import.py --urls <urls.txt> --campaign <campaign> --delay 0.4
python scripts/qy_import_fresh.py --urls <urls.txt> --campaign <campaign> --delay 0.4

# D. 旧版 qiyeku 黄页列表批量（反爬冷却后）
python scripts/qiyeku_mass_crawl.py --lists <qiyeku列表.txt> --industry <行业> --city <城市> \
    --campaign <campaign> --out-dir /tmp/qy --delay 0.4
```

全部脚本幂等：`done.txt` 断点去重 + `import_closed_loop.py` 幂等导入（dup_company/dup_phone 自动跳过）。

## 5. 执行流程（批量模式）

1. **准备清单**：维护 `<campaign>/sources/b2b168_lists.txt`（+`qiyeku_lists.txt`），每行一个列表页 URL，去重排序。
2. **选子集**：每轮取 40 页（轮转偏移递增，保证覆盖全部清单），qiyeku 补 8 页。
3. **抓取导入**：`multi_source_crawl.py` 详情页并发抓取（`--workers 8~24`，默认 8）；先 `lead_scout_db.py known-values --channel call --out /tmp/known_values.txt` 导出已库号码并传 `--exclude-values`（抓取前预排除，重跑不浪费抓取）；目标明确时传 `--target N` 达标即停；反爬页跳过不标 done（下轮可重试）。
4. **新增量监控**：若一轮新增 <120 家（重复率过高）→ 扩充清单（WebSearch 新行业词组合）或换搜索通道；连续出现「无法人字段模板页」说明该源被高并发限流 → 换数据源，不硬刷（workbuddy 2026-12-04 实证教训）。
5. **质检**：`contact_pack.py build` + `validate` 确认 0 issues；导出 mobile。
6. **日志**：结果追加 `<campaign>/sources/hourly_log.md`。

## 6. 反爬纪律

- b2b168：详情页并发 `--workers 8~12`（2026-12-02 workbuddy 实测 8-12 worker 抓 3000+ 页通过）；每轮 ≤40 列表页；列表页被限流（返回非 UTF-8/429）时换 qiyeku 或搜索通道，不硬抓。
- 单源时长：单源单轮连续抓取 ≤10 分钟（2026-12-15 生产 trace 实证：19 分钟连续高频抓取把 b2b168 打进限流，后半程列表页大量 len=0）；单轮内连续多页 len=0 立即换源轮转（`hourly_b2b_crawl.py` 双通道已内置），不硬刷。
- 代理纪律：`AID_SCRAPE_PROXY` 已配置时严禁命令行内联清空（`AID_SCRAPE_PROXY= python ...`）转直连；discover 报「主机不可达 http=000」时换出口无效（源站主机死亡），唯一出路是换数据源或传 `--lists`。
- qiyeku：详情页并发可到 24（2026-12-04 workbuddy 实测 24 worker 连抓 6 万页通过）；列表页温和（≤12 并发或串行，连抓异常时冷却 60s）；出现无「法人」字段模板页 = 该源被限流信号，换数据源不硬刷。
- 所有导入必须过 `import_closed_loop.py`：E.164 校验、`1[3-9]\d{9}` 手机闸门、闭环三要素校验。不编造、不猜号。
