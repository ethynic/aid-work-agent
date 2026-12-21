"""实发形态重放 helper（2026-12-21 跨轮前缀缓存失配修复）。

背景：Runner 每轮批任务都是新执行，历史从消息表重建。实发 prompt 与入库
原文存在三类系统差异（见 docs/incidents/llm-prefix-cache-mismatch-credit-
investigation-20261217.md 与 2026-12-21 企微代理会话排查）：

1. context_assembler 给当前轮用户消息加 ``[当前时间: ...]\n\n`` 前缀（48 字符），
   入库存的是无前缀原文；
2. prompt_augmentations（任务指令快照、回复纪律等）作为独立 user 消息拼进
   实发请求，但不落库；
3. 附件注入消息（attachments.prepare 返回的 injection）同为实发独有。

每轮重建时上一轮尾部因此失配，DeepSeek 前缀缓存从该消息起全部失效，
150k 上下文单轮首调多付 2~5 积分；叠加服务端 0% 命中时 13~16 积分。

修复：write_history 把实发形态（wire_content / wire_augmentations /
wire_injection）存进主 user 消息 metadata；重建读出口（chat_messages /
channel_messages 两个分支）用本 helper 重放，并给整组消息打 ``wire_group``
标记，由 reorder_history 的 P0-3 清洗豁免（实发本就允许连续 user），
出口统一剥标记。

旧数据无 wire_* 字段时行为与修复前完全一致（graceful）。
"""

from typing import Any, Dict, List

WIRE_GROUP_KEY = "wire_group"


def replay_wire_group(role: str, content: str, meta: Any) -> "tuple[Dict[str, Any], List[Dict[str, Any]]]":
    """按 user 消息 metadata 中的实发形态重放一组消息。

    返回 (主消息 dict, 附加重放消息列表)：
    - 主消息：wire_content 存在且为非空 str 时用其替换 content（复现实发
      时间戳前缀/附件增强后的最终文本），并带 wire_group 标记；
    - 附加：wire_augmentations 逐条 + wire_injection，顺序与实发一致
      （user -> augmentations -> injection），均带 wire_group 标记。
    - 非 user 消息 / 无 wire 字段：原样返回，不产生附加（旧数据零变化）。
    """
    if role != "user" or not isinstance(meta, dict):
        return {"role": role, "content": content}, []
    extras: List[Dict[str, Any]] = []
    for aug in meta.get("wire_augmentations") or []:
        if isinstance(aug, str) and aug:
            extras.append({"role": "user", "content": aug, WIRE_GROUP_KEY: True})
    inj = meta.get("wire_injection")
    if isinstance(inj, str) and inj:
        extras.append({"role": "user", "content": inj, WIRE_GROUP_KEY: True})
    wire_content = meta.get("wire_content")
    if isinstance(wire_content, str) and wire_content:
        main = {"role": "user", "content": wire_content}
        main[WIRE_GROUP_KEY] = True
        return main, extras
    if extras:
        # 无 wire_content 但有附加（理论不出现，防御）：content 保持原文
        return {"role": "user", "content": content, WIRE_GROUP_KEY: True}, extras
    return {"role": "user", "content": content}, []
