"""Safe Python wrapper around the Node/PptxGenJS renderer."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from src.services.ppt.ppt_capabilities import NODE_RENDERER_DIR
from src.services.ppt.spec import SlideDeckSpec


class PptRendererError(RuntimeError):
    """A sanitized renderer error suitable for orchestration handling."""


class NodePptRenderer:
    def __init__(self, renderer_dir: Path | None = None, timeout: int = 60):
        self.renderer_dir = renderer_dir or NODE_RENDERER_DIR
        self.timeout = timeout

    def render(self, spec: SlideDeckSpec, output_path: str | Path) -> dict:
        output = Path(output_path).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        renderer_dir = self.renderer_dir.resolve()
        entrypoint = renderer_dir / "dist" / "render.js"
        if not entrypoint.is_file():
            raise PptRendererError("Node PPT renderer is not built")

        with tempfile.TemporaryDirectory(prefix="ppt-render-") as temp_dir:
            spec_path = Path(temp_dir) / "spec.json"
            qa_path = Path(temp_dir) / "layout.json"
            rendered_path = Path(temp_dir) / "output.pptx"
            payload = spec.model_dump(mode="json")
            for slide in payload["slides"]:
                for node in slide["nodes"]:
                    if node["type"] in {"image", "raster"}:
                        node["path"] = str(Path(node["path"]).resolve())
            spec_path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            command = [
                "node", str(entrypoint), "--spec", str(spec_path),
                "--out", str(rendered_path), "--qa-json", str(qa_path),
            ]
            try:
                completed = subprocess.run(
                    command,
                    cwd=renderer_dir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                raise PptRendererError("Node PPT renderer unavailable or timed out") from exc
            if completed.returncode != 0:
                raise PptRendererError("Node PPT renderer failed")
            if not rendered_path.is_file() or rendered_path.stat().st_size == 0:
                raise PptRendererError("Node PPT renderer produced no output")
            if not qa_path.is_file():
                raise PptRendererError("Node PPT renderer produced no QA output")
            try:
                qa = json.loads(qa_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise PptRendererError("Node PPT renderer QA output is invalid") from exc
            self._enrich_image_qa(qa, spec)
            self._validate_qa(qa, spec)
            published_layout = Path(temp_dir) / "published-layout.json"
            published_layout.write_text(
                json.dumps(qa, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            # 发布产物：TMPDIR（容器层）与输出目录（如 bind mount 的 storage）
            # 可能不在同一文件系统，os.replace 跨设备会抛 EXDEV（Errno 18）；
            # shutil.move 同设备时仍是原子 rename，跨设备时退化为拷贝后删除
            shutil.move(str(rendered_path), output)
            shutil.move(str(published_layout), str(output.with_suffix(".layout.json")))
        return {"file_path": str(output), "qa": qa}

    @staticmethod
    def _enrich_image_qa(qa: dict, spec: SlideDeckSpec) -> None:
        for slide_report, slide in zip(qa.get("slides", []), spec.slides):
            objects = slide_report.get("objects", [])
            for object_report, node in zip(objects, slide.nodes):
                if node.type not in {"image", "raster"}:
                    continue
                path = Path(node.path)
                object_report["source_size_bytes"] = (
                    path.stat().st_size if path.is_file() else 0
                )
                try:
                    with Image.open(path) as image:
                        image.verify()
                    object_report["readable"] = path.stat().st_size > 0
                except (OSError, ValueError):
                    object_report["readable"] = False

    @staticmethod
    def _validate_qa(qa: object, spec: SlideDeckSpec) -> None:
        expected_nodes = sum(len(slide.nodes) for slide in spec.slides)
        if (
            not isinstance(qa, dict)
            or qa.get("version") != "1.0"
            or qa.get("slide_count") != len(spec.slides)
            or qa.get("node_count") != expected_nodes
            or not isinstance(qa.get("slides"), list)
            or len(qa["slides"]) != len(spec.slides)
        ):
            raise PptRendererError("Node PPT renderer QA output is invalid")
