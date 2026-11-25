#!/usr/bin/env python3
"""无摄像头、无模型、无云服务器的一键联调演示。

使用 MockDetector 生成人员框，使用 MockAiBackend 模拟后端，
完整走一遍：配置 -> 检测 -> 跟踪 -> 占用率 -> 序号 -> 上报 -> CSV。

产物写入 demo-run/（已被 .gitignore 忽略，可手动保留作为证据）。
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ai_camera.detector import MockDetector, scenario_from_counts  # noqa: E402
from ai_camera.mock_backend import MockAiBackend  # noqa: E402
from ai_camera.runner import CameraRunner  # noqa: E402
from ai_camera.settings import load_settings  # noqa: E402
from ai_camera.timeutil import APP_TZ  # noqa: E402
from ai_camera.video import SyntheticFrameSource  # noqa: E402


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def clock(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += max(0.0, seconds)

    def wall(self) -> datetime:
        return datetime(2026, 11, 24, 10, 0, 0, tzinfo=APP_TZ) + timedelta(seconds=self.value)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    output = root / "demo-run"
    output.mkdir(parents=True, exist_ok=True)
    for stale in ("logs", "state"):
        target = output / stale
        if target.exists():
            import shutil

            shutil.rmtree(target, ignore_errors=True)

    server = MockAiBackend(
        device_id="cam-demo-01",
        device_token="demo-token-not-for-production",
        classroom_id=4,
        room_no="A101",
        seat_count=96,
    ).start()
    try:
        settings = load_settings(
            env={
                "AI_CAMERA_BACKEND_URL": server.base_url,
                "AI_CAMERA_DEVICE_ID": "cam-demo-01",
                "AI_CAMERA_DEVICE_TOKEN": "demo-token-not-for-production",
                "AI_CAMERA_DETECTOR": "mock",
                "AI_CAMERA_SOURCE_MODE": "SIMULATED",
                "AI_CAMERA_INFERENCE_INTERVAL_SECONDS": "0.5",
                "AI_CAMERA_REPORT_INTERVAL_SECONDS": "0.5",
                "AI_CAMERA_MIN_HITS_TO_CONFIRM": "1",
                "AI_CAMERA_TRACK_TIMEOUT_SECONDS": "0.4",
                "AI_CAMERA_CSV_LOG": str(output / "logs" / "occupancy.csv"),
                "AI_CAMERA_STATE_FILE": str(output / "state" / "camera-state.json"),
                "AI_CAMERA_LOG_LEVEL": "INFO",
            },
            cwd=output,
        )
        clock = FakeClock()
        runner = CameraRunner(
            settings,
            detector=MockDetector(scenario_from_counts([1, 2, 2, 1, 1, 2])),
            source=SyntheticFrameSource(fps=100),
            clock=clock.clock,
            wall_clock=clock.wall,
            sleeper=clock.sleep,
            max_frames=6,
        )
        started = time.monotonic()
        code = runner.run()
        elapsed = time.monotonic() - started
    finally:
        server.stop()

    summary = {
        "exitCode": code,
        "elapsedSeconds": round(elapsed, 3),
        "records": server.records,
        "recordCount": len(server.records),
        "outputDir": "demo-run",
        "csv": "demo-run/logs/occupancy.csv",
        "state": "demo-run/state/camera-state.json",
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n=== 演示结果 ===")
    for record in server.records:
        print(
            f"sequence={record['sequence']} headCount={record['headCount']} "
            f"occupancyRate={record['occupancyRate']} collectedAt={record['collectedAt']} "
            f"recordId={record['recordId']}"
        )
    print(f"共 {len(server.records)} 条上报，CSV：{summary['csv']}")
    print(f"汇总：{output / 'summary.json'}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
