# -*- coding: utf-8 -*-
"""实景配图槽位：列计划 / 查缺图 / 回填（Q164）。

photo 版式（image_grid / image_text）的图槽只放真实场景照片。本脚本把
"要出哪些图、什么比例、存到哪个文件名"打印出来，出图器（Agent 图像生成
工具或文生图 API）按 prompt 出图后存到给定路径即可；再跑一次构建就会自动
按 prompt 哈希回填，不需要手工改 content.json。

用法：
    python tools/gen_scene.py plan  <content.json> [scene_dir]
    python tools/gen_scene.py check <content.json> [scene_dir]

scene_dir 缺省为 content.json 同级的 assets_scene/。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pptx_gen.scene_images import ensure, plan, report_lines  # noqa: E402


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, content_path = argv[1], argv[2]
    scene_dir = argv[3] if len(argv) > 3 else os.path.join(
        os.path.dirname(os.path.abspath(content_path)), "assets_scene")
    content = _load(content_path)
    if cmd == "plan":
        slots = plan(content, scene_dir)
        print("共 %d 个实景图槽，缓存目录 %s" % (len(slots), scene_dir))
        for s in slots:
            mark = "已就绪" if os.path.exists(s["path"]) else "待出图"
            print("\n[%s] 第 %d 页 · 图 %d · %s:%s · 比例 %.2f"
                  % (mark, s["page"], s["index"] + 1, s["role"], s["variant"],
                     s["aspect"]))
            print("  prompt : %s" % s["prompt"])
            print("  保存为 : %s" % s["path"])
        return 0
    if cmd == "check":
        missing = ensure(content, scene_dir)
        if not missing:
            print("全部 %d 个实景图槽已就绪" % len(plan(content, scene_dir)))
            return 0
        print("缺图 %d 个：" % len(missing))
        for line in report_lines(missing):
            print("  " + line)
        return 1
    print("未知命令 %r" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
