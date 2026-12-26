# 安装与复原

[快速开始 / Quick start](QUICKSTART.md) · [Windows 11](WINDOWS.md) · [文档导航](README.md)

## 1. 支持范围

本文命令针对 Ubuntu 22.04/24.04 x86_64。原生 Windows 11 x64 使用独立的 [Windows 部署指南](WINDOWS.md)；macOS 和 ARM 尚未验证。项目没有官方容器镜像或完整 GPU 容器兼容性承诺，但 Linux 前台模式可作为 rootless 或 rootful OCI 容器的服务入口。CPU 可运行全部能力。默认推荐的 full 配置在提交时默认选择 GPU，也允许显式选择 CPU；开发者主动选择的 CPU-only 配置默认 CPU，并禁用 GPU 推理选项。

建议资源：16 GB RAM 起步、32 GB RAM 推荐。默认 full 配置的 0.6B/1.7B 全部模型、隔离运行时和安装缓存约占 43 GiB，因此至少预留 55 GiB、建议 70 GiB 可用磁盘，为任务数据、升级和默认 5 GiB 准入保护留出空间。已验证的 4 GiB RTX A1000 可运行 0.6B GPU 路径；1.7B GPU 路径需要 8 GiB 档设备并另行实机验收。安装脚本固定 Python 3.12 和受控的模型 revision；full 配置固定 PyTorch 2.11.0 CUDA 13.0 wheel，CPU-only 配置固定官方 CPU wheel。

CPU 转写还要看任务开始时的可用内存。除系统预留（总内存的 10%，至少 1 GiB）外，0.6B 预计需 8 GiB，1.7B 预计需 15 GiB。16 GB 内存的机器可优先选 0.6B。参见[内存预算与排查](TROUBLESHOOTING.md#asr-resource-budgets--asr-资源预算)。

## 2. 系统前提

```bash
sudo apt-get update
sudo apt-get install -y git curl jq tar coreutils python3

node --version       # 需要 22.20 或更高，推荐 24 LTS
corepack --version
nvidia-smi           # 仅 GPU 模式需要
```

`jq` 仅供 `/docs` 中可复制的 Bash API 示例解析 JSON；服务安装和运行本身不依赖它。仅在需要项目自带的局域网 HTTPS 证书助手时安装 `mkcert`，也可把离线 `mkcert` 二进制放入 `PATH`；普通 HTTP 和外部反向代理 TLS 不依赖它。

如果发行版没有合适的 Node.js，请从 <https://nodejs.org/> 安装 Node 24 LTS 并启用 Corepack。Node 20 已结束维护，不再属于本项目支持基线。

## 3. 全新安装

以下命令用于新克隆的仓库，请逐行执行，报错时停止。已有部署请按[升级指南](UPGRADE.md)操作。服务默认监听 `0.0.0.0`，未启用鉴权。示例新建仅允许本机访问的 `.env`，不会覆盖已有文件。启动前确认 `doctor` 的 `listener.host` 为 `127.0.0.1`，安装前显示缺少模型和运行时是正常现象。仅需 CPU 时，将下方安装命令替换为 `./service.sh setup all --profile cpu`。

```bash
git clone https://github.com/wlf186/audio-intel.git
cd audio-intel
(set -C; printf '%s\n' 'AUDIO_INTEL_HOST=127.0.0.1' > .env)
./service.sh doctor
./service.sh setup all
./service.sh start all
curl -fsS http://127.0.0.1:20810/api/v1/health
```

打开 [Web 工作台](http://127.0.0.1:20810)，按[第一次转写](QUICKSTART.md#完成第一次转写)验证。交互式 [API 文档](http://127.0.0.1:20810/docs)由同一服务提供。

`setup all` 创建 `.runtime/api`、`.runtime/asr`、`.runtime/tts` 和 `.runtime/aligner`，构建 `frontend/dist`，并将模型下载到 `models/`。`setup asr/all` 下载固定 revision 的 Qwen3-ASR 0.6B／1.7B，以及 CPU 音频增强的 GTCRN-DNS3 和实验性 UL-UNAS-DNS3；`setup tts/all` 下载 Qwen3-TTS 0.6B/1.7B 的 Base、CustomVoice，以及 1.7B VoiceDesign。TTS 与 Qwen ASR 要求互斥的 Transformers 版本，因此默认截取及手动声纹区间所需的按需对齐使用独立 aligner 环境；不要把两个 Qwen 包装进同一环境。所有缓存和临时文件也留在仓库目录中。下载完成后，`service.sh start` 默认设置 Hugging Face 与 Transformers 离线模式。

### 可选 CPU-only 精简配置

默认并推荐 `setup all` 的 full 配置，以便同一安装随时使用 CPU 或 NVIDIA GPU。仅需要 CPU 的开发者可自行选择：

```bash
./service.sh setup all --profile cpu
```

此配置仍下载全部 0.6B/1.7B 模型并保留 ASR、TTS、克隆、VoiceDesign、声纹和热词功能，但三套推理环境改装 PyTorch CPU wheel，不安装 CUDA、NVIDIA 或 Triton 包。当前 Linux 实测的模型与项目运行时核心占用约 29 GiB，下载/安装缓存和任务数据另计；至少预留 40 GiB，建议 50 GiB。推理固定为 CPU FP32，可能明显更慢。

配置写入 `.runtime/deployment-profile`，后续不带 `--profile` 的 setup/升级会自动沿用。切换前先停止提交，等待任务完成或取消并确认没有 queued/running/cancelling 任务，再执行 `./service.sh stop all`。确认全部进程退出后，执行 `./service.sh setup all --profile cpu` 或 `./service.sh setup all --profile full`，成功后再 `./service.sh start all`。启动时会校验 ASR、TTS 与 aligner 环境和配置一致，防止混合运行时。`doctor` 和 `status` 会报告当前配置。

### 局域网与服务运行方式

本机可直接使用 HTTP。若要从局域网访问或使用远程浏览器麦克风，先等待任务结束并停止后台服务，安装 `mkcert`，在 `.env` 设置强随机 `AUDIO_INTEL_API_KEY`，把 `AUDIO_INTEL_HOST` 改为受信任的局域网接口地址。保持服务停止，直到启用项目本地 CA 和 HTTPS 成功后再启动。

```bash
./service.sh tls enable
./service.sh start all
```

`tls enable` 自动收集 localhost、主机名和活动网卡地址，并保留旧证书已有的 SAN；也可通过重复的 `--host` 追加容器无法发现的宿主机/VPN 地址。模式保存在 `<AUDIO_INTEL_DATA_DIR>/tls/service-profile.json`（默认是 `data/tls/service-profile.json`），新终端中的普通 `start`、`restart` 和 `run` 会自动沿用。地址变化后重新执行 `tls enable`；需要立即应用到后台服务时加 `--restart`。`tls enable --restart` 和 `tls disable --restart` 都会执行 `restart all`，重启 API、ASR 和 TTS；后者切回 HTTP 但不删除证书。配置的监听端口（默认 20810）在 HTTPS 模式下只接受 HTTPS，不提供同端口 HTTP，也不自动重定向。客户端安装根证书、核对指纹和私钥保护步骤见[局域网 HTTPS 指南](HTTPS.md)。

`start` 是后台模式；各组件在独立会话和进程组中运行，API 和 worker 真正就绪后命令才返回。关闭普通终端、调用脚本退出或上游仅清理启动命令所在进程组，不会停止这些后台组件。将服务作为容器主进程运行、需要前台监督，或所在执行器会在命令返回后清理整个 cgroup 时，使用：

```bash
./service.sh run all
```

`run` 会保持前台并转发停止信号，无需 systemd 或其他守护程序。构建容器时应先完成 `.runtime`、前端和模型准备，运行时为当前 UID 提供可写的数据、临时、缓存、日志和 `run` 目录；这些位置可用 `.env.example` 已有的 `AUDIO_INTEL_*_DIR` 变量指向挂载卷。默认端口为非特权的 `20810`，可通过配置修改，rootless 不需要额外脚本分支。

后台 API 默认启用限次自动恢复。配置和排障见[后台 API 退出与恢复](TROUBLESHOOTING.md#后台-api-退出与恢复)。

后台模式通过 `./service.sh restart all` 重启。重启会先完成运行时和模型预检，再停止目标的完整进程树；若任一组件未能完整停止，命令返回非零且不会启动新实例。前台模式应向当前 `run all` 进程发送 `SIGTERM`（交互终端可按 `Ctrl+C`），等待它清理完成后再执行 `./service.sh run all`；容器中直接使用 Docker、Podman 或编排器的重启操作。不要在另一个 shell 中对前台实例执行 `restart all`，也不要让容器的 `CMD` 使用后台 `start all`。独立会话不会逃逸容器或 systemd 的 cgroup，容器重启策略仍由运行时负责。

full 配置中的 ASR 与 TTS GPU 能力均按所选模型判断：0.6B/1.7B 使用 `nvidia-smi` 报告的总显存门槛 3840/7936 MiB，而不是当前空闲显存。可从受保护的 `GET /api/v1/capabilities` 读取 `deployment`、`asr.models[].compute_devices` 和 `tts.model_capabilities[].compute_devices`；例如报告 8151 MiB 的 8 GiB 显卡可通过 1.7B 准入。准入门槛不排除其他 GPU 程序导致运行期 OOM，无 GPU 或显存不足时可显式选择 `compute_device=cpu`。CPU-only 配置不安装 GPU 推理运行时，即使系统能探测到物理显卡，显式 GPU 请求也会返回 `503 gpu_runtime_not_installed`。

安装使用 `requirements-lock/linux/` 中带哈希的锁文件。uv 固定为 0.13.4，安装器会在解压前校验 SHA-256。模型 `.complete` 的内容必须等于清单中的固定 revision，空文件或错误 revision 会触发修复下载。

### 只部署一条推理管线

首次安装时，保留上面的本机监听配置，将 `setup all` 和 `start all` 换为以下命令。只需合成时将两处 `asr` 改为 `tts`。不要在 `.env` 中指定未启动的 `AUDIO_INTEL_SERVICES`。一次性克隆参考的自动转写需要 ASR。

```bash
./service.sh setup api
./service.sh setup asr
./service.sh start asr
```

## 4. 代理与配置

```bash
export HTTP_PROXY=http://127.0.0.1:7890
export HTTPS_PROXY=$HTTP_PROXY
./service.sh setup all
```

首次安装已有 `.env` 时，参照 `.env.example` 按需补充变量。没有配置文件时，可先创建副本，再编辑监听地址、端口和密钥。保留原文件，不要提交密钥。以下命令适用于已停止的服务。

```bash
test -e .env || cp .env.example .env
# 编辑 .env，仅在本机使用时将 AUDIO_INTEL_HOST 设为 127.0.0.1
./service.sh start all
./service.sh status
```

`service.sh` 和 `service.cmd` 的所有运维命令自动读取**仓库根目录**的 `.env`，与当前工作目录无关；文件不存在时使用默认配置。先加载配置，再解析数据、日志和 PID 目录，因此新终端中的 `start`、`stop`、`restart`、`status` 和 `logs` 使用同一套路径。只自动读取 `.env`；`.env.local-deploy` 是按需显式加载的维护快照，不会覆盖日常配置。

优先级为 **外部已导出的环境变量 > `.env` > 默认值**，外部明确设置的空值也不会被文件覆盖；各配置项原有的空值/默认值规则仍然适用。临时覆盖可用 `AUDIO_INTEL_PORT=20816 ./service.sh start all`。旧终端中已导出的同名变量（包括 `PATH`）仍优先；修改文件后可清除旧变量或使用新终端。脚本只设置自身及子进程环境，不会把变量导出回调用者的 shell。

配置文件是 UTF-8 键值数据，支持 BOM、LF/CRLF、空行、`#` 注释、可选的 `export` 和单/双引号。未加引号的值在空白后的 `#` 开始注释；包含空格或特殊字符的值建议用引号。单引号中的内容完全保留；双引号和未加引号的值支持 `$VAR` / `${VAR}`，引用外部环境或前面已生效的赋值，未定义引用为空，同名文件赋值以后者为准。双引号内支持 `\\`、`\"`、`\$`，其他反斜杠保留；Windows 路径建议使用单引号。多行值、命令替换、Shell 控制语句和 `${VAR:-fallback}` 等表达式不受支持。格式错误会报告文件和行号，不打印配置值，也不会静默按默认端口启动。

在调用环境设置 `AUDIO_INTEL_LOAD_ENV=0` 可跳过 `.env`，适用于隔离测试、容器注入及配置损坏后的排查，不能把该开关写进 `.env`。跳过后，若停止自定义目录中的实例，仍须显式传入原来的 `AUDIO_INTEL_RUN_DIR`。修改数据或 PID 目录前，应先用原配置停止服务。修改端口或鉴权密钥后，待任务结束使用 `restart all`，重复 `start all` 不会刷新正在运行的配置。

`status` 显示实际运行端点、下次配置的监听地址和配置来源。`doctor` 的 `listener` 对象报告有效 `host`、`port` 和端口检查 `status`。其中模型及前端检查使用仓库的 `models/` 与 `frontend/dist/`。若自定义了这些目录，另行核对实际路径及运行中的服务状态。

`tls enable` 保存到当前 `AUDIO_INTEL_DATA_DIR` 下的专用 HTTPS profile 仍会自动加载。环境或 `.env` 中非空的 `AUDIO_INTEL_PROTOCOL` / TLS 文件变量作为显式覆盖，优先于该 profile；使用项目管理的 HTTPS 时应移除这些覆盖。`tls enable/disable --restart` 在本次重启应用刚保存的模式，保留端口和目录配置，并跳过二次加载旧 TLS 覆盖；下次独立启动仍遵循文件和环境的优先级。

文档中的 `20810` 是默认端口；例如 `.env` 设置 `AUDIO_INTEL_PORT=20815` 后，访问实际的 `http://127.0.0.1:20815`（HTTPS 部署使用 `https://`）。API 客户端另外设置 `AUDIO_INTEL_BASE_URL` 和需要的 `AUDIO_INTEL_API_KEY`；服务自动加载文件不等于客户端已获得这些变量。

默认最多分别保留 5 个排队中的 ASR/TTS 任务、同时持久化 2 个提交，并为数据卷保留至少 5 GiB 空闲空间。通过 `AUDIO_INTEL_MAX_QUEUED_ASR`、`AUDIO_INTEL_MAX_QUEUED_TTS`、`AUDIO_INTEL_MAX_CONCURRENT_SUBMISSIONS` 和 `AUDIO_INTEL_MIN_FREE_DISK_BYTES` 调整；完整默认值见 `.env.example`。达到限制时提交返回 `429`，不会丢弃既有任务。

对不可信网络开放前，至少设置强随机 `AUDIO_INTEL_API_KEY`，并使用项目本地 CA 直连 HTTPS 或在外层反向代理配置 TLS。普通 HTTP 下远程浏览器可能拒绝麦克风权限；项目本地 CA 适合受控局域网，不应替代公网受信 CA。

## 5. 数据与升级

模型、数据库、任务输入输出、声纹样本和声音档案默认保留。升级前检查当前版本到目标版本之间的全部变更，按[升级备份范围](UPGRADE.md#upgrade-backup-scope)选择备份：明确无数据迁移时无需额外备份，仅迁移数据库时创建 SQLite 快照，涉及文件时备份数据库及受影响文件，范围广泛或不明时完整备份实际数据目录。记录并加载原配置，停止全部服务，完成所需备份后执行：

```bash
set -e
git pull --ff-only
./service.sh setup all
# 自动读取 .env；维护期间显式导出的原配置仍优先。
./service.sh restart all
```

上例的 `restart all` 适用于后台模式。若部署入口为 `run all`，应让当前前台进程退出，再由终端或容器运行时重新启动它。

升级备份只覆盖必要范围，schema 变化不等于全量复制媒体；完整部署验收通过后务必及时清理本次临时备份及同次失败副本，具体命令和验收依据见[升级指南](UPGRADE.md#upgrade-backup-scope)。

不要复制 `.runtime/` 到另一台机器；在目标机器重新运行 setup。任务数据可按需要单独迁移。

数据库会在启动时自动迁移到当前版本。首次迁移到转写导读时，按[升级指南](UPGRADE.md#转写导读二级目录sqlite-v31)备份 SQLite。该次迁移会清理被取代的旧表达优化稿或早期平级导读，并保留原始转写和媒体。历史上，仅从 v18 或更早版本跨入 v19 时才触发 v19 的旧稿清理。既有任务、旧声音档案与声纹样本保持可读。v10 支持“姓名＋备注”组合唯一及样本重命名，既有样本保留升级前的编号名称。v9 保留完整姓名系统词表的稳定 ID，并增加可独立选择的去姓人名系统词表。完整兼容性说明见 [升级指南](UPGRADE.md)。

音视频上传分别使用 `AUDIO_INTEL_MAX_UPLOAD_BYTES`（默认 4 GiB）与 `AUDIO_INTEL_MAX_VIDEO_UPLOAD_BYTES`（默认 25 GiB）。视频入口采用 32 MiB 顺序分片，反向代理需允许分片请求和正常超时；格式、实际大小及续传规则以 [音视频转写指南](VIDEO_TRANSCRIPTION.md) 和能力接口为准。

## 音频增强模型下载 / Enhancement model download

`setup asr/all` 按 manifest 下载 GTCRN-DNS3 和实验性 UL-UNAS-DNS3，固定上游 GitHub
commit、checkpoint 与 SHA-256。两者均从 `raw.githubusercontent.com` 完整下载并校验，
代理需覆盖该域名；中断或校验失败后重新下载，不复用 Qwen／ModelScope 的续传缓存。
不要手工创建 `.complete`。下载实验模型不代表启用：日常默认仍为 GTCRN 50% 混合。
UL-UNAS 的 100% 和 75% 配置未通过公开样本的识别准确率验证，仅供管理员实验。

模型在运行期只从本地加载，不向下载源发送录音；使用现有 ASR 环境，不增加依赖或环境。
缺少降噪模型不禁用基础 ASR，策略 6 仍会尝试人声增益，并分别记录两项状态；只有没有
可用增强输出时才使用原音回退。详见[音频增强](ASR_ENHANCEMENT.md)。

`setup asr/all` downloads both GTCRN-DNS3 and the experimental UL-UNAS-DNS3 using
manifest-pinned GitHub commits and SHA-256. Allow `raw.githubusercontent.com` in
proxy/network access. Downloads verify complete files and restart after interruption
or checksum failure, separately from the resumable Qwen/ModelScope cache. Do not
create `.complete` manually. Downloading the candidate does not activate it: the
default remains GTCRN 50%; UL-UNAS 100%/75% failed public CER validation.

Runtime stays offline and never sends recordings to model hosts. Both models use
the existing ASR Torch/NumPy environment. Missing denoising weights leave base ASR
usable; policy 6 can still apply speech gain and reports per-operation outcomes.
Only no usable enhanced output falls back to the original audio.

## ASR I/O configuration / ASR I/O 配置

The root `.env.example` documents `AUDIO_INTEL_ASR_CHUNK_INPUT=range|wav`; missing/empty uses `range`. Copy only the intended setting to your deployment configuration and restart through the [maintenance workflow](UPGRADE.md#local-development-and-deployment). Exported variables still take precedence. This setting is independent of the float-cache capacity; see [configuration and diagnostics](TROUBLESHOOTING.md#asr-chunk-input--asr-分块输入).

中文：根目录配置示例新增分块输入模式，未设置或空值默认 `range`，`wav` 为旧路径回退；其他值启动报错。仅同步所需设置，保留部署配置及环境变量优先级，按维护流程重启。它与浮点缓存容量独立，详见上述排障说明。
