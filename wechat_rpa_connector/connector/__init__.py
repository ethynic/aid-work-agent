"""wechat_rpa_connector——微信 RPA 连接器（aid-work-agent 渠道接入，独立于平台 src/）。

硬边界（设计 §3.2）：禁止 import 平台仓库 src/ 下任何模块；
依赖面 = stdlib + httpx + cryptography，无 DB、无 Redis、无 LLM。
"""

VERSION = "1.0.0"
