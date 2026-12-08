# 模型目录说明

仓库直接跟踪本客户端使用的 `yolov8n.onnx`，克隆后即可使用；其他 ONNX、PT 和引擎文件仍默认忽略。
默认期望路径：

```text
models/yolov8n.onnx
```

本次交付目录已附带一份可直接测试的 `yolov8n.onnx`（COCO 预训练，类别 0 = person，
约 12.8 MB，SHA256 `E97DF4E336AB724B22B4513FF39040A08770428E54628ABD31B642E7BABF75E5`）。
来源为 Ultralytics YOLOv8 的公开权重，遵循其 AGPL-3.0 许可；课程项目使用请保留来源说明。
如果只需要提交代码，可在打包时排除该文件，按下方步骤自行导出。

## 导出 YOLOv8n COCO 人员检测 ONNX

在装有 ultralytics 的机器上执行：

```bash
pip install ultralytics
yolo export model=yolov8n.pt format=onnx imgsz=640 opset=12
```

把生成的 `yolov8n.onnx` 复制到本目录。

COCO 预训练模型的类别 0 是 `person`。教室俯视角下，通用 person 模型可用，但远距离、
密集遮挡场景建议使用课堂视角数据微调的人头检测模型，并保持 `person_classes` 指向
“人员/人头”类别。不要使用人脸检测或人脸识别模型。

## 校验模型

```bash
python -m ai_camera check --config config.json
```

`check` 只检查模型文件是否存在、设备凭据是否有效，不会打开摄像头，也不会保存任何画面。
