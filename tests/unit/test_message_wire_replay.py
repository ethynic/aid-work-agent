"""实发形态重放（wire replay）回归测试 — 2026-12-21 跨轮前缀缓存失配修复。

背景：Runner 每轮批任务都是新执行，历史从消息表重建。实发 prompt 与入库
原文的系统性差异（时间戳前缀 48 字符、prompt_augmentations 独立 user 消息、
附件注入）导致重建前缀失配，DeepSeek 缓存从上一轮用户消息起全失效
（企微代理监控会话实测轮首命中被压在 71~91%，叠加服务端 0% 命中时单笔
13~16 积分）。修复链路：

1. context_assembler 记录 state.resources['wire_user']
2. write_history 写进主 user 消息 metadata（wire_content/wire_augmentations/
   wire_injection）
3. 重建读出口 replay_wire_group 重放 + wire_group 标记
4. reorder_history P0-3 对标记组豁免，出口剥标记

本文件覆盖 3/4 的纯函数逻辑与端到端 parity 模拟（1/2 属装配/落库集成路径，
由 write_history 与 context_assembler 的既有测试域覆盖，此处以 parity 模拟
替代）。
"""

import json

import pytest

from src.core.agent_engine.context import reorder_history
from src.core.message_wire_replay import replay_wire_group

pytestmark = pytest.mark.unit


TS_PREFIX = "[当前时间: 2026年12月21日 10:40:18, Monday, 今年是2026年]\n\n"
AUG_1 = "本次为企业微信代理任务批次执行，无法向网页用户提问……执行纪律：1……"
AUG_2 = '4. 最终输出必须是且仅是一个合法 JSON……{"batch_id":1}……'


class TestReplayWireGroup:
    def test_full_group(self):
        """wire 三字段齐全：主消息替换为 wire_content，附加消息按实发顺序。"""
        meta = {
            "wire_content": TS_PREFIX + "目标会话：ws1.xxx",
            "wire_augmentations": [AUG_1, AUG_2],
            "wire_injection": "[会话文件清单] ...",
        }
        main, extras = replay_wire_group("user", "目标会话：ws1.xxx", meta)
        assert main == {"role": "user", "content": TS_PREFIX + "目标会话：ws1.xxx", "wire_group": True}
        assert extras == [
            {"role": "user", "content": AUG_1, "wire_group": True},
            {"role": "user", "content": AUG_2, "wire_group": True},
            {"role": "user", "content": "[会话文件清单] ...", "wire_group": True},
        ]

    def test_legacy_row_untouched(self):
        """旧数据无 wire 字段：原样返回，零变化（graceful）。"""
        main, extras = replay_wire_group("user", "原文", {"accepted_at": "x"})
        assert main == {"role": "user", "content": "原文"}
        assert extras == []

    def test_non_user_untouched(self):
        """非 user 消息不重放（wire 字段只在主 user 行）。"""
        main, extras = replay_wire_group("assistant", "回复", {"wire_content": "x"})
        assert main == {"role": "assistant", "content": "回复"}
        assert extras == []

    def test_metadata_not_dict(self):
        """metadata 异常形态（str/None）防御。"""
        main, extras = replay_wire_group("user", "原文", "not-a-dict")
        assert main == {"role": "user", "content": "原文"}
        assert extras == []
        main, extras = replay_wire_group("user", "原文", None)
        assert main == {"role": "user", "content": "原文"}

    def test_empty_wire_values_filtered(self):
        """空串 augmentations / injection 过滤；wire_content 空串不替换。"""
        meta = {"wire_content": "", "wire_augmentations": ["", AUG_1], "wire_injection": ""}
        main, extras = replay_wire_group("user", "原文", meta)
        assert main == {"role": "user", "content": "原文", "wire_group": True}
        assert extras == [{"role": "user", "content": AUG_1, "wire_group": True}]


class TestReorderWireGroup:
    def test_unmarked_consecutive_users_still_cleaned(self):
        """P0-3 原语义保持：未标记连续 user 仍丢弃较早的（历史脏数据防线）。"""
        history = [
            {"role": "user", "content": "旧问题"},
            {"role": "user", "content": "新问题"},
            {"role": "assistant", "content": "回复"},
        ]
        result = reorder_history(history)
        assert [(m["role"], m["content"]) for m in result] == [
            ("user", "新问题"), ("assistant", "回复"),
        ]

    def test_wire_group_preserved_and_markers_stripped(self):
        """重放组（user+aug+inj）过 reorder 原样保留，出口剥 wire_group 标记。"""
        history = [
            {"role": "user", "content": "更早问题"},  # 窗口起始对齐 user（裁剪边界）
            {"role": "assistant", "content": "上轮回复"},
            {"role": "user", "content": TS_PREFIX + "本批消息", "wire_group": True},
            {"role": "user", "content": AUG_1, "wire_group": True},
            {"role": "user", "content": AUG_2, "wire_group": True},
            {"role": "assistant", "content": "本轮回复"},
        ]
        result = reorder_history(history)
        assert result == [
            {"role": "user", "content": "更早问题"},
            {"role": "assistant", "content": "上轮回复"},
            {"role": "user", "content": TS_PREFIX + "本批消息"},
            {"role": "user", "content": AUG_1},
            {"role": "user", "content": AUG_2},
            {"role": "assistant", "content": "本轮回复"},
        ]

    def test_next_real_user_after_wire_group_kept(self):
        """实发序列 user→aug→aug→(无 assistant/tool)→下一轮 user 也存在：
        下一轮 incoming 紧跟标记组时两侧均保留（与实发逐字节一致）。"""
        history = [
            {"role": "user", "content": TS_PREFIX + "本批消息", "wire_group": True},
            {"role": "user", "content": AUG_1, "wire_group": True},
            {"role": "user", "content": "下一轮新消息"},  # 无标记的真实 incoming
        ]
        result = reorder_history(history)
        assert [(m["role"], m["content"]) for m in result] == [
            ("user", TS_PREFIX + "本批消息"),
            ("user", AUG_1),
            ("user", "下一轮新消息"),
        ]
        assert all("wire_group" not in m for m in result)

    def test_dirty_user_adjacent_to_wire_group_kept(self):
        """脏数据 user 紧邻标记组：任一侧带标记即豁免（实发形态优先）。"""
        history = [
            {"role": "user", "content": "重复消息"},
            {"role": "user", "content": TS_PREFIX + "本批消息", "wire_group": True},
        ]
        result = reorder_history(history)
        assert [(m["role"], m["content"]) for m in result] == [
            ("user", "重复消息"),
            ("user", TS_PREFIX + "本批消息"),
        ]


class TestRoundParity:
    """端到端 parity：轮 N 实发序列 = 轮 N+1 重建序列的前缀（核心不变量）。

    模拟完整链路（无 DB）：装配（reorder 后追加 incoming/augmentations）
    -> 落库（content 存原文、wire 形态存 metadata）-> 下一轮重建（replay +
    reorder）。若 parity 成立，DeepSeek 前缀缓存跨轮可复用。
    """

    @staticmethod
    def _assemble_live_round(prev_history, raw_text, augmentations):
        """模拟 context_assembler：reorder(历史) + [incoming(时间戳前缀), *augs]。"""
        rebuilt = reorder_history(prev_history)
        messages = list(rebuilt)
        incoming = {"role": "user", "content": TS_PREFIX + raw_text}
        messages.append(incoming)
        messages.extend({"role": "user", "content": a} for a in augmentations)
        return messages

    @staticmethod
    def _rebuild_history(prev_history, raw_text_n, meta_n):
        """模拟重建读出口：历史行 + replay(主 user 行) -> reorder。"""
        replayed = [dict(msg) for msg in prev_history]
        main, extras = replay_wire_group("user", raw_text_n, meta_n)
        replayed.append(main)
        replayed.extend(extras)
        return reorder_history(replayed)

    def test_rebuild_reproduces_live_prefix(self):
        # 历史（轮 N-1 已持久化的行，重建后的 LLM 形态）
        prev_history = [
            {"role": "user", "content": "早期问题"},
            {"role": "assistant", "content": "早期回复"},
        ]
        raw_text_n = "目标会话：ws1.xxx\n本批新消息 2 条……"
        augs_n = [AUG_1, AUG_2]

        # 轮 N 实发（llm_call 看到的 messages）
        live_n = self._assemble_live_round(prev_history, raw_text_n, augs_n)

        # 轮 N 落库：主 user 行存原文，wire 形态进 metadata（模拟 write_history）
        meta_n = {
            "wire_content": TS_PREFIX + raw_text_n,
            "wire_augmentations": augs_n,
        }

        # 轮 N+1 重建（模拟 _reload_memory_from_db + context_assembler 历史段）
        rebuilt_prefix = self._rebuild_history(prev_history, raw_text_n, meta_n)

        live_n1 = list(rebuilt_prefix)
        live_n1.append({"role": "user", "content": TS_PREFIX + "目标会话：ws1.yyy"})
        live_n1.extend({"role": "user", "content": a} for a in augs_n)

        # 不变量：轮 N+1 重建前缀 == 轮 N 实发全量
        assert rebuilt_prefix == live_n
        # 且轮 N+1 实发序列构成正确（重建前缀 + 新轮消息）
        assert live_n1[:len(live_n)] == live_n
        assert len(live_n1) == len(live_n) + 3

    def test_rebuild_without_wire_meta_matches_old_behavior(self):
        """旧数据（无 wire 字段）重建行为与修复前一致：原文进历史。"""
        prev_history = [{"role": "user", "content": "早期问题"},
                        {"role": "assistant", "content": "早期回复"}]
        meta_n = {"accepted_at": "2026-12-21T10:40:18"}
        main, extras = replay_wire_group("user", "原始文本", meta_n)
        assert main == {"role": "user", "content": "原始文本"}
        assert extras == []
        rebuilt = reorder_history(prev_history + [main])
        assert rebuilt == [{"role": "user", "content": "早期问题"},
                           {"role": "assistant", "content": "早期回复"},
                           {"role": "user", "content": "原始文本"}]


class TestChainFingerprintParity:
    """指纹 chain 口径回归：重放后相邻两轮 chain 必须逐位一致。

    用 _llm_prefix_fingerprint 的哈希逻辑（json.dumps 整 dict）模拟：
    只要 rebuilt_prefix == live_n（上一测试的不变量），chain 自动对齐；
    此用例防未来有人改动 reorder/replay 破坏 dict 级等价而单测仍过
    （例如引入 timestamp 差异）。
    """

    def test_chain_prefix_stable_across_rebuild(self):
        from src.core.trace_collector import _short_hash

        def chain(messages):
            out, prev = [], ""
            for m in messages:
                h = _short_hash(json.dumps(m, ensure_ascii=False, sort_keys=True, default=str))
                prev = _short_hash(prev + h)
                out.append(prev)
            return out

        live_n = [
            {"role": "user", "content": "早期问题"},
            {"role": "assistant", "content": "早期回复"},
            {"role": "user", "content": TS_PREFIX + "本批消息"},
            {"role": "user", "content": AUG_1},
            {"role": "user", "content": AUG_2},
        ]
        # 轮 N+1 重建出的同段历史
        rebuilt = reorder_history([
            {"role": "user", "content": "早期问题"},
            {"role": "assistant", "content": "早期回复"},
            {"role": "user", "content": TS_PREFIX + "本批消息", "wire_group": True},
            {"role": "user", "content": AUG_1, "wire_group": True},
            {"role": "user", "content": AUG_2, "wire_group": True},
        ])
        assert chain(rebuilt) == chain(live_n)
