# BlendCap 开源版一键依赖安装器

本目录补齐了公开源码仓库中**刻意未提供**的一键依赖安装脚本。它的行为与付费版安装器对齐，但只使用公开可得的资源，不内嵌任何凭据或付费组件。

## 它能做什么

1. 自动下载 `uv`（快速 Python 包管理器），并通过 uv  provision 托管的 **CPython 3.12**（开源版 requirements 指定 3.12）。
2. 在依赖目录创建 `venv/`，按检测到的显卡选择对应的 torch / onnxruntime 组合：
   - NVIDIA → CUDA 12.8（覆盖 RTX 20~50 系）
   - AMD / Intel（Windows）→ DirectML
   - AMD（Linux）→ ROCm 7.1
   - 无可用显卡 → CPU only
3. 安装 `requirements.txt` 的全部 Python 包，并做一次导入自检。
4. 下载模型（支持**断点续传**与镜像回退）：
   - 公开：YOLO11m-pose、MoGe-2、可选 ONNX 导出包
   - **门控（gated）**：Meta SAM 3D Body —— 需要你本人的 HuggingFace 账号先接受协议
5. 写出 `install_marker.json` 与依赖版本戳，让插件正确显示"Dependencies installed"。

## 两种用法

### A. 从 Blender 里点按钮（推荐）

1. 先把本仓库作为扩展安装到 Blender 5.2.2（见下方"安装插件"）。
2. 在插件 **Setup** 面板点 **Install Dependencies**。Blender 会带环境变量启动 `install.bat`。
3. 按终端提示操作。门控模型那一步按提示授权后重跑即可续传。

### B. 手动运行

```bat
cd installer
install.bat
```

可用环境变量（可选）：

| 变量 | 作用 |
| --- | --- |
| `BLENDCAP_DEPS_DIR` | 依赖安装目录，建议放在空间充足的盘，如 `Z:\BlendCap\deps` |
| `BLENDCAP_GPU_PROFILE` | 强制后端：`cuda128` / `dml` / `cpu` / `rocm71` |
| `BLENDCAP_PYTHON_TAG` | venv 的 Python 版本，默认 `3.12` |
| `BLENDCAP_SKIP_MODELS` | 设为 `1` 只装 Python 环境，不下模型 |
| `BLENDCAP_SKIP_ONNX` | 设为 `1` 跳过可选 ONNX 导出包 |
| `BLENDCAP_REINSTALL` | 设为 `1` 删除并重建 venv |
| `BLENDCAP_HF_ENDPOINT` | HF 镜像，默认 `https://hf-mirror.com` |
| `HF_TOKEN` | 门控 SAM 模型的 HuggingFace 读 token |

Linux / macOS 用 `./install.sh`，环境变量同名。

## 安装插件到 Blender 5.2.2

本仓库根目录就是一个合法扩展（含 `blender_manifest.toml`）。命令行一步安装：

```bat
"M:\online_game\blender\blender.exe" --background --command extension build --source-dir <仓库根> --output-dir <输出目录>
"M:\online_game\blender\blender.exe" --background --command extension install-file -r user_default -e <生成的zip>
```

或在 Blender 里：**Edit ▸ Preferences ▸ Get Extensions ▸ Install from Disk**，选择构建出的 zip。

## 关于 gated 模型（重要）

SAM 3D Body 是 Meta 的受控模型。任何安装器都无法绕过你本人账号的授权：

1. 注册/登录 https://huggingface.co
2. 打开 https://huggingface.co/facebook/sam-3d-body-dinov3 ，接受 Meta SAM License
3. 在 https://huggingface.co/settings/tokens 创建一个 read token
4. 设置 `HF_TOKEN` 后重跑安装器，下载会自动续传

脚本在没有 token 时**不会**写入虚假的 success 标记，而是明确报告未完成，避免你以为装好了却在捕捉时失败。

## 磁盘占用

第一次安装约下载 11 GB 模型 + 数 GB Python 依赖，官方建议预留约 32 GB 空间。依赖目录可通过 `BLENDCAP_DEPS_DIR` 放到容量更大的盘；Capture 阶段完全离线。
