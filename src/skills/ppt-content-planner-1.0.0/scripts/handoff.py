#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hand a validated content.json to the sibling pptx-vi-gen skill and produce the deck + previews.

Usage:
    python handoff.py <content.json> <output.pptx> [--template <template.pptx>] [--skip-validate]

Runs only AFTER the user confirms the plan. Locates the pptx-vi-gen skill deployed
alongside this skill (src/skills/ppt-vi-gen-*/), then invokes its generate.py CLI.

Template policy:
  --template given -> customer-uploaded template (highest priority)
  no --template    -> NO template file; visuals come from content top-level
                      theme/master/colors (missing ones fall back to library
                      defaults with a loud warning - a planning failure).

Path resolution (ext_package is a staging area and never ships to servers):
  1. env PPTX_VI_GEN_DIR if set
  2. sibling directory of this skill inside the repo (src/skills/pptx-vi-gen-*)
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
from pathlib import Path


def find_pptx_vi_gen() -> Path:
    env_dir = os.environ.get("PPTX_VI_GEN_DIR")
    if env_dir:
        p = Path(env_dir)
        if (p / "scripts" / "generate.py").is_file():
            return p
        raise RuntimeError(f"PPTX_VI_GEN_DIR 指向的目录缺少 scripts/generate.py: {p}")
    # 本技能部署在 src/skills/<name>-<ver>/，pptx-vi-gen 与之同级
    skills_root = Path(__file__).resolve().parents[2]
    candidates = sorted(glob.glob(str(skills_root / "pptx-vi-gen-*")))
    for c in candidates:
        if (Path(c) / "scripts" / "generate.py").is_file():
            return Path(c)
    raise RuntimeError(
        f"未找到 pptx-vi-gen 技能（在 {skills_root} 下无 pptx-vi-gen-*/scripts/generate.py）。"
        "可用环境变量 PPTX_VI_GEN_DIR 显式指定。"
    )


def run_validate(content_path: Path, no_template: bool) -> None:
    validator = Path(__file__).with_name("validate_content.py")
    cmd = [sys.executable, str(validator), str(content_path)]
    if no_template:
        cmd.append("--no-template")
    result = subprocess.run(cmd, check=False)
    if result.returncode != 0:
        raise RuntimeError("content 校验未通过，先修正 ERROR 再出片")


def main() -> int:
    ap = argparse.ArgumentParser(description="Hand off a plan to pptx-vi-gen")
    ap.add_argument("content", help="path to validated content.json")
    ap.add_argument("output", help="output .pptx path")
    ap.add_argument("--template", help="optional customer template .pptx")
    ap.add_argument("--skip-validate", action="store_true")
    args = ap.parse_args()

    content_path = Path(args.content).resolve()
    output_path = Path(args.output).resolve()
    if not content_path.is_file():
        print(f"ERROR: content file not found: {content_path}", file=sys.stderr)
        return 2

    if not args.skip_validate:
        try:
            run_validate(content_path, no_template=not args.template)
        except RuntimeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    try:
        vi_gen_dir = find_pptx_vi_gen()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    source_label = (
        f"客户上传模板 -> {args.template}" if args.template
        else "无模板（视觉由 content 顶层 theme/master/colors 决定）"
    )
    print(f"TEMPLATE: {source_label}")

    if not args.template:
        try:
            content = json.loads(content_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: 读取 content 失败: {exc}", file=sys.stderr)
            return 2
        missing = [k for k in ("theme", "master", "colors") if not content.get(k)]
        if missing:
            print(
                "WARNING: 无模板但 content 缺 " + ", ".join(missing)
                + "；视觉将降级为库默认值。这是策划阶段失职，回到策划补齐三项。",
                file=sys.stderr,
            )

    cmd = [
        sys.executable, str(vi_gen_dir / "scripts" / "generate.py"),
        "--content", str(content_path),
        # generate.py 只接受文件名（防路径穿越），产物写在其 cwd，
        # 因此以输出目录为 cwd、只传文件名
        "--output", output_path.name,
    ]
    if args.template:
        cmd += ["--template", str(Path(args.template).resolve())]
    cmd += ["--preview"]

    try:
        result = subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=600,
            cwd=str(output_path.parent),
        )
    except subprocess.TimeoutExpired:
        print("ERROR: pptx-vi-gen generate.py 超时（600s）", file=sys.stderr)
        return 1
    if result.returncode != 0:
        print("ERROR: pptx-vi-gen 生成失败：", file=sys.stderr)
        print(result.stderr or result.stdout, file=sys.stderr)
        return 1
    if result.stdout.strip():
        print(result.stdout.strip())

    # generate.py 返回 stdout JSON：{success, pptx, slides, preview_dir, ...}
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = {}
    if payload.get("success") is False:
        print(f"ERROR: pptx-vi-gen 生成失败：{payload.get('error')}", file=sys.stderr)
        return 1
    pptx_path = payload.get("pptx", str(output_path))
    preview_dir = payload.get("preview_dir")
    print(f"DECK: {pptx_path} ({payload.get('slides', '?')} slides)")
    if preview_dir:
        print(f"PREVIEWS: {preview_dir}")
        print("QA: 用预览图检查空白页/溢出/截断，发现问题回到策划阶段修改后重跑。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
