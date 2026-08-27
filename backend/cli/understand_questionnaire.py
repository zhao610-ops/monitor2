"""运行：python -m cli.understand_questionnaire 问卷.docx --force-ai。"""
import argparse
from pathlib import Path
import sys

from app.services.questionnaire_pipeline import run_pipeline
from app.services.questionnaire_pipeline_types import PipelineOptions


def main(argv=None):
    parser = argparse.ArgumentParser(description="独立问卷理解：读取、两遍AI提取、校验与市场上下文")
    parser.add_argument("inputs", nargs="+", help="一个或多个问卷/配额文件")
    parser.add_argument("--output-dir", default=str(Path(__file__).resolve().parents[1] / "uploads/questionnaire_runs"))
    parser.add_argument("--language", choices=["zh", "en"], default="zh")
    parser.add_argument("--strategy", choices=["auto", "ai", "template"], default="auto")
    parser.add_argument("--force-ai", action="store_true", help="强制通用AI，绕过结果缓存")
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--max-calls", type=int, default=80)
    parser.add_argument("--max-input-chars", type=int, default=24000)
    parser.add_argument("--max-output-tokens", type=int, default=12000)
    parser.add_argument("--request-timeout", type=float, default=60)
    parser.add_argument("--total-timeout", type=float, default=900)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    names = PipelineOptions.model_fields
    try:
        options = PipelineOptions(**{name: getattr(args, name) for name in names})
        def progress(event):
            labels = {"read": "读取文档", "structure": "第一遍结构识别", "extract": "第二遍完整提取", "unit_validation_failed": "单元完整性未通过", "global_repair": "全局校验定点修复", "market_context": "生成市场上下文", "cache_hit": "读取校验过的缓存", "complete": "处理结束"}
            print(f"{labels.get(event['stage'], event['stage'])} {event.get('target', '')}", file=sys.stderr, flush=True)
        result, directory = run_pipeline(args.inputs, args.output_dir, options=options, progress=progress)
        print(f"状态：{result.validation.status}；退出码：{result.exit_code}\n产物目录：{directory}")
        return result.exit_code
    except (ValueError, OSError):
        print("参数或输出目录无效，请检查输入与权限。", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
