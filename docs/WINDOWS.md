# Windows 11 原生部署

[快速开始 / Quick start](QUICKSTART.md) · [Ubuntu](INSTALL.md) · [文档导航](README.md)

本文只适用于 **Windows 11 x64 原生环境**，不使用 WSL 或 Docker。项目提供 PowerShell 一键安装和运维脚本；模型、Python、缓存、日志、数据库和生成结果默认保存在仓库目录内，也可通过环境变量覆盖运行目录。

Windows 自动化会在 GitHub 的 Windows runner 上验证依赖解析、后端测试、前端构建和 mock 全链路。当前尚未在 Windows NVIDIA 实机上完成真实模型推理验收，因此不要把 CI 通过理解为 Windows GPU 性能或真实推理结果保证。

## 1. 机器与软件要求

- Windows 11 x64，建议完成 Windows Update。
- 16 GB 内存起步，32 GB 推荐；默认 full 配置的 0.6B/1.7B 全部模型、隔离运行时和安装缓存约占 43 GiB，至少预留 55 GiB、建议 70 GiB。Windows 无法使用符号链接时缓存还可能额外占用空间。
- 本地 NTFS 磁盘，建议克隆到短路径，例如 `C:\ai\audio-intel`。避免 OneDrive、网络盘和移动盘。
- Git for Windows、Node.js 24 LTS（最低 22.20）。安装器优先使用 Corepack，找不到时通过 npm 随附的 npx 运行。Python 3.12 和 uv 由项目安装到 `.runtime\`。
- GPU 可选。GPU 模式需要 NVIDIA 显卡、可用的 `nvidia-smi` 和 **580 或更高版本驱动**。安装器使用官方 PyTorch 2.11 CUDA 13.0 wheel，通常不需要另装完整 CUDA Toolkit。

官方参考：[PyTorch Windows 安装](https://pytorch.org/get-started/locally/)、[CUDA 驱动兼容矩阵](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)、[uv Windows 安装](https://docs.astral.sh/uv/getting-started/installation/)。

## 2. 全新安装

在 PowerShell 中逐行执行，命令失败时停止。下例只用于新克隆的仓库。已有安装请按[升级指南](UPGRADE.md)操作。服务默认监听 `0.0.0.0`，未启用鉴权。示例新建 `.env`，将访问范围限制在本机。启动前确认 `doctor` 报告的 `listener.host` 为 `127.0.0.1`，安装前显示缺少模型和运行时是正常现象。只需 CPU 时，将安装命令替换为 `.\service.cmd setup all --profile cpu`。

```powershell
New-Item -ItemType Directory -Path C:\ai -Force | Out-Null
Set-Location C:\ai
git clone https://github.com/wlf186/audio-intel.git
Set-Location audio-intel
New-Item -Path .env -ItemType File -Value 'AUDIO_INTEL_HOST=127.0.0.1'

.\service.cmd doctor
.\service.cmd setup all
.\service.cmd start all

Invoke-RestMethod http://127.0.0.1:20810/api/v1/health
```

上述 full 配置是默认推荐方案。CPU-only 保留全部模型和功能，省去 CUDA、NVIDIA、Triton 运行时。Linux 实测的模型与项目运行时核心占用约 29 GiB，下载/安装缓存和任务数据另计。Windows 因缓存与无符号链接可能更大，建议至少预留 50 GiB。后续 setup/升级会沿用所选配置。切换前先停止提交，等待任务结束或取消完成，再执行 `.\service.cmd stop all`。确认完整进程树退出后，运行 `.\service.cmd setup all --profile cpu` 或 `.\service.cmd setup all --profile full`，成功后执行 `.\service.cmd start all`。

在浏览器打开 [Web 工作台](http://127.0.0.1:20810)，按[第一次转写](QUICKSTART.md#完成第一次转写)验证。交互式 [API 文档](http://127.0.0.1:20810/docs)由同一服务提供。Swagger 的 JavaScript、CSS、图标和接口定义全部由本机服务提供，运行期不依赖 CDN 或在线校验器。

## 局域网 HTTPS

通过局域网访问或使用远程浏览器麦克风前，先等任务结束，执行 `.\service.cmd stop all`。在 `.env` 设置强随机 `AUDIO_INTEL_API_KEY`，把 `AUDIO_INTEL_HOST` 改为受信任的局域网接口地址。安装 `mkcert` 或把离线 `mkcert.exe` 放入 `PATH`，启用项目专用证书成功后再启动服务。

```powershell
.\service.cmd tls enable
.\service.cmd start all
```

命令自动把 localhost、主机名和活动网卡地址加入证书，并保留旧证书已有的 SAN；可用 `--host 192.168.1.20` 追加容器无法发现的宿主机/VPN 地址。模式保存在 `<AUDIO_INTEL_DATA_DIR>\tls\service-profile.json`（默认是 `data\tls\service-profile.json`），新开 PowerShell 后普通的 `start` 和 `restart` 会继续使用 HTTPS。若覆盖数据目录，执行 `tls enable` 和后续启停命令时必须保持相同的 `AUDIO_INTEL_DATA_DIR`。`.\service.cmd tls status` 可同时查看保存配置、证书信息和实际运行协议。

浏览器访问 `https://192.168.1.20:20810`。从登录页下载 `.cer`，核对 `.\service.cmd tls fingerprint` 的 SHA-256 指纹后，打开证书并安装到“受信任的根证书颁发机构”（当前用户或本地计算机），再重启 Chrome/Edge。若客户端还无法打开首次自签名连接，可通过可信文件传输复制服务端的 `data\tls\audio-intel-root-ca.cer`。管理员在服务端项目目录也可使用：

```powershell
certutil -addstore -f Root .\data\tls\audio-intel-root-ca.cer
```

IP 变化时重新运行 `.\service.cmd tls enable`；根 CA 保持不变，已安装客户端无需重新安装。启用和禁用默认只保存下次启动配置，`--restart` 才会立即应用；`tls enable --restart` 和 `tls disable --restart` 都会执行 `restart all`，重启 API、ASR 和 TTS。后者切回 HTTP，但证书不会删除。显式设置的 `AUDIO_INTEL_PROTOCOL` 和 TLS 文件环境变量仍优先于 profile，适合外部证书配置。启用 HTTPS 后配置的监听端口（默认 20810）仅接受 HTTPS，不同时提供 HTTP。不要分发 `data\tls\server-key.pem` 或 `data\tls\ca\rootCA-key.pem`。

### 只部署一条推理管线

首次安装时，保留本机监听设置，将 `setup all` 和 `start all` 换为以下命令。只需合成时将两处 `asr` 改为 `tts`。不要在 `.env` 的 `AUDIO_INTEL_SERVICES` 中填写未启动的服务。一次性克隆参考的自动转写需要 ASR。

```powershell
.\service.cmd setup api
.\service.cmd setup asr
.\service.cmd start asr
.\service.cmd status
```

查看诊断、日志及停服的命令可按需单独执行。

```powershell
.\service.cmd diagnostics api --json
.\service.cmd logs all
.\service.cmd stop all
```

`start asr` 和 `start tts` 都会同时确保 API 已启动。启动命令会等待 API 健康检查和对应 worker 注册完成后才返回；失败时清理本次新建的进程。`restart all` 使用相同的就绪检查。关闭 PowerShell 窗口不会主动停止后台进程，Windows 不提供也不需要 Linux 的 `run` 前台动作。

`stop` 会先校验 PID 对应的命令身份，再清理 supervisor、executor 和阶段子进程组成的完整进程树。陈旧或已经复用的 PID 不会被误杀；若仍有进程无法退出，命令返回非零而不会假报成功。

后台 API 的限次恢复和退出状态码见[后台 API 退出与恢复](TROUBLESHOOTING.md#后台-api-退出与恢复)。

启动、重启或查看状态时，如果 Windows 正在替换 `run\api-supervisor.json`，控制命令遇到短暂的访问冲突会每隔 20 毫秒重新读取，最多等待 200 毫秒。持续拒绝访问时命令返回失败。请检查运行目录的访问权限和文件占用，解除后再执行 `.\service.cmd status` 核对实际进程。保留原有状态文件和 PID 文件。

## 3. 代理与配置

代理变量必须在执行 setup 的同一个 PowerShell 中设置：

```powershell
$env:HTTP_PROXY = 'http://127.0.0.1:7890'
$env:HTTPS_PROXY = $env:HTTP_PROXY
.\service.cmd setup all
```

企业代理使用自签 CA 时，优先导出组织提供的 PEM 证书，不要关闭 TLS 校验：

```powershell
$env:UV_SYSTEM_CERTS = '1'
$env:REQUESTS_CA_BUNDLE = 'C:\certs\company-ca.pem'
```

`service.cmd` 的所有运维命令自动读取仓库根目录 `.env`，首次安装前也无需系统 Python。参照 `.env.example` 补充端口、目录和 API Key，保留已有配置。修改端口或密钥后，待任务结束执行 `.\service.cmd restart all`，重复 `start all` 不会更新正在运行的配置。修改数据或 PID 目录前，先用原配置停服。

只自动读取 `.env`，`.env.local-deploy` 不自动加载。优先级为 **外部环境变量 > `.env` > 默认值**，下例演示服务停止时的临时覆盖。文件使用 UTF-8 键值格式，兼容 BOM、CRLF、注释和引号。Windows 路径建议用单引号，变量引用写成 `$VAR` / `${VAR}`，不执行 Bash 或 PowerShell 命令。完整语法见[配置约定](INSTALL.md#4-代理与配置)。

`$env:AUDIO_INTEL_LOAD_ENV = '0'` 可跳过文件，之后用 `Remove-Item Env:AUDIO_INTEL_LOAD_ENV` 恢复自动加载。旧终端中的同名环境变量仍优先于文件；服务不会向父 PowerShell 导出配置，API 客户端需要另设访问地址和凭据。`tls enable` 保存的 HTTPS profile 自动加载，环境或 `.env` 中的显式 TLS 配置优先：

```powershell
$env:AUDIO_INTEL_PORT = '20810'
$env:AUDIO_INTEL_API_KEY = 'replace-with-a-long-random-value'
.\service.cmd start all
```

数据、临时文件、缓存、日志、PID、模型和前端目录可使用 `.env.example` 中已有的变量覆盖，相对路径按仓库根目录解析。`doctor` 的模型和前端检查使用仓库的 `models\` 与 `frontend\dist\`，自定义路径需另行核对。下例在服务停止时运行。

```powershell
$env:AUDIO_INTEL_DATA_DIR = 'D:\audio-intel-data'
$env:AUDIO_INTEL_LOG_DIR = 'D:\audio-intel-state\logs'
$env:AUDIO_INTEL_RUN_DIR = 'D:\audio-intel-state\run'
.\service.cmd start all
```

ASR 与 TTS 在 full 配置中默认选择 GPU，在 CPU-only 配置中默认选择 CPU；两种配置都默认开启单任务加速。full 配置无可用 NVIDIA GPU 时，应在页面选择 CPU，或由 API 显式传入 `compute_device=cpu`。默认准入限制为每类 5 个排队任务、2 个并行提交持久化和至少 5 GiB 数据卷空闲空间，可按需设置：

```powershell
$env:AUDIO_INTEL_MAX_QUEUED_ASR = '5'
$env:AUDIO_INTEL_MAX_QUEUED_TTS = '5'
$env:AUDIO_INTEL_MAX_CONCURRENT_SUBMISSIONS = '2'
$env:AUDIO_INTEL_MIN_FREE_DISK_BYTES = '5368709120'
```

## 4. full 配置 GPU 验证

```powershell
nvidia-smi
.\.runtime\asr\Scripts\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU only')"
```

本节只适用于 full 配置；CPU-only 配置中 `torch.version.cuda` 为空且 `torch.cuda.is_available()` 为 `False` 是预期结果，即使系统仍能通过 `nvidia-smi` 探测到物理显卡。驱动低于 580 时先从 NVIDIA 官方渠道更新。ASR 与 TTS 0.6B/1.7B 都按 `nvidia-smi` 报告的总显存使用 3840/7936 MiB 门槛，而不是当前空闲显存；因此报告 8151 MiB 的 8 GiB 显卡可选择 1.7B。可查询受保护的 `GET /api/v1/capabilities`，以 `deployment`、`asr.models[].compute_devices` 和 `tts.model_capabilities[].compute_devices` 判断具体模型。门槛只是准入条件，RTX 笔记本的 WDDM、桌面和浏览器仍可能占用显存并造成运行期 OOM；此时关闭其他 GPU 程序后重试，或为任务选择 CPU。服务不会把显式 API GPU 任务静默回退到 CPU；CPU-only 配置中的显式 GPU 请求返回 `503 gpu_runtime_not_installed`。当前 Windows NVIDIA 真实推理仍未实机验收。

## 5. 常见问题

### ASR 推理出现 `PermissionError: [WinError 5]`

旧版本的 ASR 子进程会反复替换父进程正在轮询的同一个进度 JSON；Windows 上的文件占用规则可能使 `os.replace` 失败，并连带中止本来正常的推理。升级后进度改为一次性发布、读取后清理的不可变编号快照，不再覆盖父进程可能正在读取的文件。该修复不改变识别结果、进度更新频率或任务 API，也不会让 TTS 进度改用文件通信。

### PowerShell 拒绝运行脚本

优先通过 `service.cmd` 调用，它只为当前进程使用 `ExecutionPolicy Bypass`，不会更改用户或系统策略。若组织组策略仍然阻止执行，请联系管理员，不要把系统策略永久改成 `Unrestricted`。

### 路径过长或模型解压失败

将仓库移动到 `C:\ai\audio-intel` 等短路径。必要时以管理员身份启用 Windows 长路径并重启：

```powershell
New-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' `
  -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
```

该设置并不能修复所有旧程序，因此短路径仍是首选。参见 [Microsoft MAX_PATH 文档](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)。

### Hugging Face 提示无法创建符号链接

下载仍可继续，但可能重复占用磁盘。可在 Windows 设置中启用“开发人员模式”，或以管理员身份安装；不要仅为了隐藏问题而关闭所有警告。参见 [Hugging Face 缓存限制](https://huggingface.co/docs/huggingface_hub/guides/manage-cache)。

### 下载很慢或中断

```powershell
Get-ChildItem Env: | Where-Object Name -Match 'proxy'
Invoke-WebRequest -Method Head https://huggingface.co
Invoke-WebRequest -Method Head https://modelscope.cn
Invoke-WebRequest -Method Head https://raw.githubusercontent.com/Xiaobin-Rong/gtcrn/502ebfab64da7c4a9af78dcb9c6ceef1ebb01c73/LICENSE
.\service.cmd setup all
```

Hugging Face／ModelScope 大模型下载支持续传。GTCRN-DNS3 经 GitHub 原始文件域名完整下载并校验 SHA-256，中断或校验失败后重新下载，不续传。只有下载和校验成功才写入匹配 revision 的 `.complete`。不要手工创建该文件。避免把仓库放在实时同步目录；杀毒软件扫描大型权重时也可能显著拖慢下载和加载，仅在确认代码与模型来源可信后才考虑对项目的 `models`、`cache`、`.runtime` 做最小范围排除。

`.complete` 的内容必须等于项目模型清单中的 revision。空文件和旧 revision 都会被 doctor 标记，重新运行对应的 `setup asr` 或 `setup tts` 会校验并修复。

### 端口或防火墙问题

```powershell
Get-NetTCPConnection -LocalPort 20810 -ErrorAction SilentlyContinue
.\service.cmd status
.\service.cmd logs all
```

本机访问不需要新增防火墙规则。局域网访问只应允许“专用网络”，并应配置 `AUDIO_INTEL_API_KEY`；不要把 20810 直接暴露到公网。远程页面在普通 HTTP 下可能无法获得麦克风权限，可按上面的“局域网 HTTPS”启用项目本地 CA，或继续使用文件上传。

如果 `start` 或 `restart` 返回失败，先查看 `logs\<组件>.log` 和 `logs\<组件>.error.log`。脚本只有在健康检查和 worker 注册成功后才报告启动完成；端口占用、运行时异常或 worker 未注册都会返回非零，并回滚本次新启动且没有既有服务依赖的组件。

### 内存不足、任务暂停或文件被占用

保留 Windows 的系统管理分页文件，长时间 TTS/ASR 时连接电源并禁用自动睡眠。升级、移动 `.runtime` 或删除模型前先执行 `.\service.cmd stop all`。执行中任务通过界面取消时，worker 会终止该任务的完整 Windows 进程树，确认退出后才开放删除；若任务因强制关机中断，重启服务会先清理已记录的遗留执行进程，再恢复过期任务。

同类队列排空后，ASR/TTS 执行器默认保留 60 秒热窗口，再连同完整 Windows 进程树安全重建并归还内存；窗口内的新任务会继续复用。可在启动服务前设置 `AUDIO_INTEL_EXECUTOR_IDLE_SECONDS`，`0` 表示队列排空后立即回收。执行器重建不会重启 API 或使浏览器会话失效。

## 6. 升级与验证

先检查当前版本到目标版本之间的全部变更，按[升级备份范围](UPGRADE.md#upgrade-backup-scope)选择备份。明确无数据迁移时无需额外备份；仅迁移数据库时创建 SQLite 快照；涉及文件时同时备份受影响文件；范围广泛或不明时完整备份实际数据目录。沿用原环境配置，确认没有未完成任务或导入；命令失败时停止后续步骤。

```powershell
.\service.cmd stop all
# 确认完整进程树退出；需要备份时在此执行，成功后再继续。
git pull --ff-only
.\service.cmd setup all
# .env 和保存的 HTTPS profile 会自动加载；外部环境变量优先于 .env。
.\service.cmd start all
.\service.cmd status
```

按[升级验收](UPGRADE.md#local-development-and-deployment)核对实际端点、进程和任务。下列冒烟脚本适合隔离的 mock 实例，会创建 ASR、TTS 任务并保留记录。它使用客户端变量 `AUDIO_INTEL_URL`，请改为测试实例的实际地址。启用鉴权时还须单独设置客户端 `AUDIO_INTEL_API_KEY`，服务的 `.env` 不会导出到当前 PowerShell。

```powershell
$env:AUDIO_INTEL_URL = 'http://127.0.0.1:20910'
.\.runtime\api\Scripts\python.exe scripts\smoke_test.py
```

需要备份时必须在新版本首次启动前完成，示例支持现有 Windows API Python。API 启动时会迁移旧数据库。首次升级到转写导读前，按[导读迁移说明](UPGRADE.md#转写导读二级目录sqlite-v31)备份 SQLite。历史上，仅从 v18 或更早版本跨入 v19 时才触发 v19 的旧稿清理。完整的 API 变更和迁移见 [升级指南](UPGRADE.md)。在目标机器重新 setup 以建立 `.runtime\`。复制模型目录时，每个模型的 `.complete` 内容必须与项目固定的 revision 一致。

`setup tts` 同时维护独立的 `.runtime\aligner`，这是默认参考截取与手动声纹区间按需对齐所需的内部运行时，不是额外服务。更多版本与锁文件说明见 [依赖维护](DEPENDENCIES.md)。

音频默认 4 GiB，视频默认 25 GiB，分别由 `AUDIO_INTEL_MAX_UPLOAD_BYTES` 和 `AUDIO_INTEL_MAX_VIDEO_UPLOAD_BYTES` 控制。Windows 视频客户端使用 `.runtime\api\Scripts\python.exe scripts\submit_video.py`，其 UTF-8 续传记录兼容跨次运行，PDF 临时文件关闭后才原子替换。完整格式、命令和恢复说明见 [音视频转写指南](VIDEO_TRANSCRIPTION.md)。

### 本地人声增强 / Local speech enhancement

`service.cmd setup asr` 同时准备 GTCRN-DNS3，沿用现有 ASR 环境并在 CPU FP32 运行，
full 与 CPU-only 均支持，不安装额外服务或 Python 包。新音频／视频转写默认自动增强，
可在界面关闭或传 `audio_enhancement=off`。权重可用性、旁路和回退按任务详情记录，
原音保留；详见[人声增强指南](ASR_ENHANCEMENT.md)。

`service.cmd setup asr` also prepares the pinned GTCRN-DNS3 model in the existing
ASR runtime. Enhancement runs on CPU in both profiles, with no extra service or
package. New transcriptions default to automatic enhancement with an opt-out;
original audio and actual bypass/fallback outcomes remain available.
