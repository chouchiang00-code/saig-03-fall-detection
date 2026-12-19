# SAIG 03 · 倒地识别工作台

[SQLite 数据库版启动与数据说明](DATABASE.md)

从人体框与关节姿态判断是否出现疑似倒地。单张图只显示姿态候选。连续图组默认持续超过 10 秒才提示，间隔超过 2 秒重新计时。

## 在本机运行

使用 64 位 Python 3.12，推荐在独立虚拟环境中执行。程序在 CPU 上进行推理，通过浏览器访问本机服务。

```shell
python -m pip install -r requirements.txt
python main.py
```

按终端打印的地址打开页面，默认使用 `127.0.0.1:8003`。按 Ctrl+C 停止服务。仓库仅提供源码与构建说明，不含案例图片、运行环境或权重。未配置模型时可以打开页面，分析功能需等所有必需文件通过校验后使用。程序不会联网获取模型。

## 准备模型

在仓库根目录创建 `models/`。按照[模型文件与校验值](licenses/weights-provenance.json)所列固定版本准备本地文件，完成后重启服务。第三方许可文本见 [licenses](licenses/)。

1. [YOLOX-S](https://huggingface.co/opencv/object_detection_yolox/tree/78c368f74ce73ee28fc7a1be418a598c71b58b52) 的 `object_detection_yolox_2022nov.onnx` 改名为 `yolox_s.onnx`。
2. 从 [RTMPose-m](https://huggingface.co/Tau-J/RTMPose/tree/cd4d7095f5cfc9cfc4f46289bee91ea4a1e1d9fd/rtmposev1/onnx_sdk) 的 `rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504.zip` 取出 `end2end.onnx`，改名为 `rtmpose-m.onnx`。

### 可选的联合分析

核心模式不需要 YOLO26m。可选适配器 [shared_yolo.py](shared_yolo.py) 仅接受摘要匹配的 `models/falldown.onnx`。其[原始权重](https://github.com/newtv-ai/falldown-cascade/tree/7d99b142ab29b32cf3ab5cdc0b681671ace5680f) 标注 AGPL-3.0，未随仓库分发。重新导出的文件可能因元数据不同无法通过校验。
启动时未检测到该文件将自动使用姿态模式。

## 使用与隐私

使用「换图 / 导入图组」选择图片。图组用 UTF-8 CSV 提供序号、图名、带时区时间及点位，时间来源填写 `captured` 或 `simulated`。导入窗口支持下载表头。完成复核后可用 `python scripts/verify_event.py` 在本机只读核对最近一条提示。

仅使用已获许可的非监控静态图片。禁止导入真实监控画面、视频及截帧。所有提示均须人工核实，不用于身份识别、自动报警或处置。请勿根据提示推断个人意图或健康状况。

图像副本和复核记录保存在本机 `local/`，数据库未另行加密。请使用受保护的本地目录，避免云同步。导出文件和历史记录按授权期限单独清理，勿提交到版本库。

## 开源许可

本项目原创代码采用 [MIT 许可证](LICENSE)。第三方组件、模型和素材遵循各自许可。

## 本机数据库检查

启动后自动创建 `local/fall03.sqlite3`。准备好上述运行环境后，在仓库根目录运行 `python check_database.py`，用临时库检查业务读写和 SQLite 完整性。测试不会写入正式数据目录。
