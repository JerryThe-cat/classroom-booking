# AI 摄像头客户端（ai-camera）

教室本地运行的人员/人头计数与占用率上报客户端。它只把 **人数、占用率、采集时间、序号** 等数字发给业务后端，原始画面始终留在本机内存，**不保存、不上传、不做人脸识别**。

本目录是“AI 摄像头”分工的完整交付物，和 `classroom-booking-main` 现有 `/api/v1/ai/*` 接口配套使用。

---

## 1. 完成内容

| 需求 | 实现 |
|---|---|
| 摄像头按固定间隔抽帧 | `CameraRunner` 按 `inference_interval_seconds` 抽帧，失败自动重连 |
| 使用 YOLO 检测人员/人头 | `OnnxYoloDetector`（ONNX Runtime）/ `OpenCvDnnYoloDetector`（OpenCV DNN）/ `UltralyticsYoloDetector`，只取人员类别 |
| 统计当前在场人数 | `IouCenterTracker` 做 IoU + 中心点距离跟踪，统计已确认活跃轨迹 |
| 按座位总数计算占用率 | 从 `GET /api/v1/ai/config` 读取 `seatCount`，按 `headCount / seatCount * 100` 保留两位小数 |
| 上报教室、人数、占用率、采集时间 | `POST /api/v1/ai/occupancy/report`，字段与 `docs/api-v1.md` 完全一致 |
| 前端展示实时占用率 | 后端更新 `classroom.current_*`，现有前端自动读取；本模块不直接改前端 |
| 摄像头故障不影响预约 | 客户端只在本地重连，不伪造 `headCount=0`，预约服务无耦合 |
| 不做人脸识别、不识别身份 | 无 SFace、无 embedding、无身份比对、无姓名/学号字段 |
| 不存储原始画面 | 无 `imwrite` / `VideoWriter` / 截图；CSV 只有三列数字 |
| 本地推理，服务器只收数字 | 推理在本机，HTTP 请求体只有数字 JSON |

> 说明：正式需求写的是“检测人头”。通用 YOLO COCO 模型检测的是 `person`（人员整体框）。
> 这比人脸检测更符合需求，但在远距离、密集遮挡的教室俯视角下仍有漏计。
> 若拿到课堂人头标注数据，可将 `person_classes` 指向微调后的“人头”类别，协议不变。

---

## 2. 快速开始

### 2.1 服务器端开通设备

摄像头接口不是公开写入的，必须先在部署服务器 `.env` 中配置设备：

```dotenv
CAMERA_DEVICE_ID=cam-A101-01
CAMERA_DEVICE_TOKEN=<一段随机长字符串>
CAMERA_CLASSROOM_ID=4
CAMERA_REPORT_INTERVAL_SECONDS=30
```

`CAMERA_CLASSROOM_ID` 是数据库 `classroom.id`。当前演示数据中 A101 的 ID 是 `4`。
修改后重启应用：

```bash
docker compose up -d app
```

不要使用默认弱 Token，不要把 Token 提交到 Git。

### 2.2 安装依赖

```bash
cd classroom-booking-main/ai-camera
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux
source .venv/bin/activate

pip install -r requirements.txt
pip install -e .          # 让 python -m ai_camera 可直接使用
```

如果不想安装为包，也可以在运行时设置 `PYTHONPATH=src`；`run-camera.ps1` / `.sh` 已经自动设置。

Linux 无桌面环境时，把 `opencv-python` 换成 `opencv-python-headless`，并保持 `preview=false`。

### 2.3 准备模型

本次交付目录已经附带 `models/yolov8n.onnx`（COCO person，约 12.8 MB），可以直接跳到 2.4。
如果要替换成自训练的人头模型，再执行：

```bash
pip install ultralytics
yolo export model=yolov8n.pt format=onnx imgsz=640 opset=12
# 把 yolov8n.onnx 复制到 models/ 目录
```

详见 [models/README.md](models/README.md)。

### 2.4 配置设备凭据

```bash
cp config.example.json config.json
cp .env.example .env
# 编辑 .env，填入与服务器一致的 AI_CAMERA_DEVICE_ID / AI_CAMERA_DEVICE_TOKEN
```

也可以只改 `config.json` 的 `device_id`，Token 仍建议只放 `.env`。

### 2.5 检查与启动

```bash
# 只检查配置、模型文件、运行依赖和后端设备凭据，不打开摄像头
python -m ai_camera check --config config.json

# 正式运行
python -m ai_camera run --config config.json

# Windows 也可以
.\run-camera.ps1
```

看到以下日志说明已接通：

```text
设备配置：教室=A101(4) 座位数=96 建议上报间隔=30.0s ...
上报成功 sequence=... headCount=... recordId=...
```

---

## 3. 常用命令

```bash
# 指定摄像头编号（0 通常是内置/第一个 USB 摄像头）
python -m ai_camera run --source 0

# 指定 RTSP
python -m ai_camera run --source "rtsp://user:pass@10.0.0.10/stream"

# 指定视频文件做离线回归（读完自动退出）
python -m ai_camera run --source samples/classroom.mp4

# 只打印报文，不写后端
python -m ai_camera run --dry-run

# 本地预览（窗口只存在于内存，不录屏、不截图）
python -m ai_camera run --preview

# 只检查 USB 摄像头 + YOLO + 跟踪，不连后端、不保存画面
python tools/camera_check.py --camera 0 --detector opencv --frames 24

# 无摄像头、无模型、无云服务器的完整联调演示
python tools/demo.py
```

`tools/demo.py` 会启动一个本地 Mock 后端，跑完“检测→跟踪→占用率→上报→CSV”，
结果写入 `demo-run/`，用于开发联调和答辩演示。

---

## 4. 配置项

优先级：**默认值 < `config.json` < `.env` < 环境变量 < 命令行参数**。

| 配置 | 环境变量 | 默认 | 说明 |
|---|---|---|---|
| `backend_url` | `AI_CAMERA_BACKEND_URL` | `http://43.143.4.4` | 后端地址 |
| `device_id` | `AI_CAMERA_DEVICE_ID` | 无 | 必填，与服务器一致 |
| `device_token` | `AI_CAMERA_DEVICE_TOKEN` | 无 | 必填，日志自动脱敏 |
| `source` | `AI_CAMERA_SOURCE` | `0` | 摄像头编号/路径/RTSP |
| `detector` | `AI_CAMERA_DETECTOR` | `onnx` | `onnx` / `opencv` / `ultralytics` / `mock`；只装了 OpenCV 时用 `opencv` |
| `model_path` | `AI_CAMERA_MODEL_PATH` | `models/yolov8n.onnx` | 模型文件 |
| `person_classes` | `AI_CAMERA_PERSON_CLASSES` | `0` | 人员/人头类别编号，逗号分隔 |
| `source_mode` | `AI_CAMERA_SOURCE_MODE` | `REAL` | `REAL` 或 `SIMULATED` |
| `inference_interval_seconds` | `AI_CAMERA_INFERENCE_INTERVAL_SECONDS` | `2.0` | 抽帧/推理间隔 |
| `report_interval_seconds` | `AI_CAMERA_REPORT_INTERVAL_SECONDS` | `0` | `0` 表示用服务器返回的间隔 |
| `confidence_threshold` | `AI_CAMERA_CONFIDENCE_THRESHOLD` | `0.35` | 检测置信度 |
| `nms_iou_threshold` | `AI_CAMERA_NMS_IOU_THRESHOLD` | `0.45` | NMS IoU |
| `track_iou_threshold` | `AI_CAMERA_TRACK_IOU_THRESHOLD` | `0.30` | 跟踪 IoU 门槛 |
| `track_center_distance_ratio` | `AI_CAMERA_TRACK_CENTER_DISTANCE_RATIO` | `0.25` | 中心点距离兜底关联 |
| `track_timeout_seconds` | `AI_CAMERA_TRACK_TIMEOUT_SECONDS` | `8.0` | 超过多久未出现才确认离开 |
| `min_hits_to_confirm` | `AI_CAMERA_MIN_HITS_TO_CONFIRM` | `2` | 连续命中多少次才计入 |
| `report_retry_max` | `AI_CAMERA_REPORT_RETRY_MAX` | `5` | 单条结果最多尝试次数 |
| `report_backoff_seconds` | `AI_CAMERA_REPORT_BACKOFF_SECONDS` | `1.0` | 指数退避基数 |
| `report_queue_limit` | `AI_CAMERA_REPORT_QUEUE_LIMIT` | `60` | 待发送队列上限 |
| `csv_log` | `AI_CAMERA_CSV_LOG` | `logs/occupancy.csv` | 本地三列数字日志 |
| `state_file` | `AI_CAMERA_STATE_FILE` | `state/camera-state.json` | 序号持久化 |
| `preview` | `AI_CAMERA_PREVIEW` | `false` | 本地预览窗口 |
| `dry_run` | `AI_CAMERA_DRY_RUN` | `false` | 不写后端 |

场景标定建议：

- 2 秒抽帧、30 秒上报时，`track_timeout_seconds` 取 6–10 秒；
- `min_hits_to_confirm=2` 可以过滤单帧误检，但会让新人晚约 2 秒计入；
- 人多、遮挡严重时优先提高 `confidence_threshold` 减少误检，再评估漏计；
- 不要把未经现场测试的参数写成“验收通过”。

---

## 5. 目录结构

```text
ai-camera/
├── src/ai_camera/
│   ├── cli.py              # check / run 命令
│   ├── runner.py           # 主循环、重连、配置刷新
│   ├── detector.py         # YOLO ONNX / OpenCV DNN / ultralytics
│   ├── tracking.py         # IoU + 中心点一对一跟踪
│   ├── pipeline.py         # 检测 -> 跟踪 -> 占用率
│   ├── occupancy.py        # 占用率公式与报文
│   ├── api.py              # 设备接口客户端
│   ├── reporter.py         # 异步上报、重试、队列上限
│   ├── sequence_store.py   # 单调递增序号持久化
│   ├── csv_log.py          # 三列数字 CSV
│   ├── video.py            # 摄像头/文件/合成帧
│   ├── settings.py         # 配置合并与校验
│   └── mock_backend.py     # 仅开发用的 Mock 后端
├── tests/                  # 41 个标准库 unittest
├── tools/                  # 摄像头体检 / demo / mock server / 部署探测 / 隐私扫描
├── docs/                   # 设计、部署、测试、答辩、隐私
├── models/                 # 模型放置说明（权重不入库）
├── config.example.json
├── requirements.txt
└── run-camera.ps1 / .sh
```

---

## 6. 隐私与安全

- 原始帧只在进程内存中存在，函数返回后由 Python 回收；
- 不调用 OpenCV 的图片/视频写入接口，不产生截图、录像；
- 不使用 SFace、face_recognition、insightface、facenet；
- 不保存人脸 embedding，不做身份比对、去重、姓名/学号关联；
- CSV 只有 `collected_at,head_count,occupancy_rate` 三列；
- 设备 Token 只从 `.env`/环境变量读取，日志过滤器会把 Token 替换为 `***`；
- RTSP URL 中的账号密码在日志中脱敏；
- 网络请求体只有数字和采集元数据；
- `source=SIMULATED` 必须显式配置，演示数据不能当作验收数据。

静态检查：

```bash
python tools/privacy_scan.py
```

详细威胁模型见 [docs/隐私与安全.md](docs/隐私与安全.md)。

---

## 7. 已验证与未验证

已在当前环境验证：

- 41 个自动化测试全部通过（检测后处理、跟踪、占用率、序号、重试、队列上限、鉴权、幂等、乱序、端到端）；
- 本地 Mock 后端完整联调 6 条上报；
- 真实 USB 摄像头（640×480，DirectShow）+ YOLOv8n ONNX 实拍：16 帧平均推理 80.8 ms，确认人数 1–2，最高置信度 0.876；
- 真实 USB 摄像头 + 本地 Mock 后端端到端：4 条 `source=REAL` 上报，人数 0→1，占用率 0.00→1.04，CSV 仅三列；
- 部署服务器 `http://43.143.4.4` 健康检查 200；匿名访问 `/api/v1/ai/config` 返回 401；
- 隐私静态扫描通过；
- 日志与 CSV 不含 Token / 设备 ID / 图像。

尚未验证（需要教室现场条件）：

- 目标教室真实场景（多人、座位遮挡、远距离）的检测精度；
- 单人进出、多人同时、背对、低头、遮挡、门口路过等场景的误计/漏计；
- 夜间/逆光/远距离小目标；
- 长时间运行稳定性与设备断电恢复；
- 部署服务器上的设备 Token 开通（当前服务器未提供可用的摄像头设备凭据，因此未向云端写入占用率）。

现场验收步骤见 [docs/测试报告.md](docs/测试报告.md)。

---

## 8. 相关文档

- [设计说明](docs/设计说明.md)
- [部署与接入](docs/部署与接入.md)
- [测试报告](docs/测试报告.md)
- [隐私与安全](docs/隐私与安全.md)
- [答辩提纲](docs/答辩提纲.md)
- 项目接口契约：`../docs/api-v1.md`
- 摄像头整改约束：`../docs/摄像头方案说明与整改约束.md`
