"""命令行入口。

用法：
  python -m ai_camera check --config config.json
  python -m ai_camera run --config config.json
  python -m ai_camera run --source rtsp://... --preview
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .api import ApiError, BackendClient, DeviceAuthError, TransportError, ValidationError
from .detector import DetectorError
from .runner import CameraRunner, FatalCameraError
from .settings import Settings, SettingsError, load_settings


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="JSON 配置文件路径，默认读取工作目录 config.json")
    parser.add_argument("--backend-url", help="后端地址，例如 http://43.143.4.4")
    parser.add_argument("--device-id", help="设备 ID，对应服务器 CAMERA_DEVICE_ID")
    parser.add_argument("--device-token", help="设备 Token（建议改用 AI_CAMERA_DEVICE_TOKEN 环境变量）")
    parser.add_argument("--source", help="摄像头编号、视频文件或 RTSP 地址")
    parser.add_argument("--detector", choices=["onnx", "opencv", "ultralytics", "mock"], help="检测器后端")
    parser.add_argument("--model", dest="model_path", help="YOLO 模型路径")
    parser.add_argument("--interval", dest="inference_interval_seconds", type=float, help="抽帧/推理间隔（秒）")
    parser.add_argument("--report-interval", dest="report_interval_seconds", type=float, help="上报间隔（秒），0 表示使用服务器配置")
    parser.add_argument("--preview", dest="preview", action="store_true", default=None, help="显示本地预览窗口")
    parser.add_argument("--no-preview", dest="preview", action="store_false", help="关闭本地预览")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true", default=None, help="只打印上报报文，不写后端")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="日志级别")


def _overrides(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "backend_url": args.backend_url,
        "device_id": args.device_id,
        "device_token": args.device_token,
        "source": args.source,
        "detector": args.detector,
        "model_path": args.model_path,
        "inference_interval_seconds": args.inference_interval_seconds,
        "report_interval_seconds": args.report_interval_seconds,
        "preview": args.preview,
        "dry_run": args.dry_run,
        "log_level": args.log_level,
    }


def _settings_from_args(args: argparse.Namespace, *, require_credentials: bool = True) -> Settings:
    return load_settings(
        args.config,
        overrides=_overrides(args),
        require_credentials=require_credentials,
    )


def cmd_check(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    print("配置摘要：")
    print(json.dumps(settings.public_summary(), ensure_ascii=False, indent=2))
    if settings.model_path is not None and settings.detector != "mock":
        exists = settings.model_path.exists()
        print(f"模型文件：{settings.model_path} ({'存在' if exists else '不存在'})")
        if not exists:
            print("提示：请先将 YOLO 模型导出为 ONNX 并放入 models/ 目录。", file=sys.stderr)
            return 3
        if settings.detector in {"onnx", "ultralytics"}:
            module_name = "onnxruntime" if settings.detector == "onnx" else "ultralytics"
            try:
                __import__(module_name)
            except ImportError:
                print(f"缺少运行依赖 {module_name}，请执行：pip install -r requirements.txt", file=sys.stderr)
                return 3
    if settings.detector != "mock":
        try:
            __import__("cv2")
        except ImportError:
            print("缺少 opencv-python，无法读取摄像头；请安装 requirements.txt 或改用 headless 版本。", file=sys.stderr)
            return 3

    client = BackendClient(
        settings.backend_url,
        settings.device_id,
        settings.device_token,
        timeout_seconds=settings.request_timeout_seconds,
    )
    try:
        config = client.get_config()
    except DeviceAuthError as exc:
        print(f"设备鉴权失败：{exc}", file=sys.stderr)
        print("请在服务器 .env 中配置 CAMERA_DEVICE_ID / CAMERA_DEVICE_TOKEN / CAMERA_CLASSROOM_ID 并重启应用。", file=sys.stderr)
        return 2
    except (TransportError, ValidationError, ApiError) as exc:
        print(f"获取设备配置失败：{exc}", file=sys.stderr)
        return 2
    print("后端设备配置：")
    print(json.dumps(config.public_summary(), ensure_ascii=False, indent=2))
    print("检查通过：设备凭据有效，可以启动摄像头客户端。")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    runner = CameraRunner(settings)
    try:
        return runner.run()
    except DeviceAuthError as exc:
        print(f"设备鉴权失败：{exc}", file=sys.stderr)
        return 2
    except (ValidationError, ApiError) as exc:
        print(f"设备接口返回错误：{exc}", file=sys.stderr)
        return 2
    except FatalCameraError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 3
    except (DetectorError, RuntimeError) as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        return 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-camera",
        description="教室 AI 摄像头客户端：YOLO 人员/人头计数 + 占用率上报（不保存画面）",
    )
    parser.add_argument("--version", action="version", version=f"ai-camera {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="检查配置、模型文件和后端设备凭据")
    _add_common(check)
    check.set_defaults(func=cmd_check)

    run = sub.add_parser("run", help="启动摄像头计数与上报")
    _add_common(run)
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SettingsError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
