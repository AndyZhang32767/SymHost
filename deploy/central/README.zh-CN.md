# SymHost Linux 中心化部署（实验版）

中心 Linux 只承担控制面、认证、任务队列、报告及多机硬件数据聚合；Windows/macOS/Linux 工作站在自己的账户、工作区和沙箱中执行 AI 客户端。各节点可独立登录 AI 账号。此版本不将显存合并，也不会将主机上的 GUI/Codex 桌面会话传到中心；执行的是安装在节点上的 Agent CLI。

## 1. Linux 中心端

需要 Linux、Git、Python 3.10+（配置脚本）、Docker Engine 及 Docker Compose v2；Linux 应能访问各工作节点的 SSH（推荐同一个 WireGuard/Tailscale 私网）。不要求 GPU，也不要求 Linux 中安装 Codex。建议先使用测试工作节点。

```bash
git clone -b feature/distributed-dispatch https://github.com/AndyZhang32767/SymHost.git
cd SymHost/deploy/central
python3 configure.py init
bash start.sh
docker compose ps
docker compose logs --tail=100 symhost
```

如需改变 Linux 主机的网页端口，在首次初始化时执行 `python3 configure.py init --port 18886`。如已经初始化，编辑本地 .env 中的 SYMHOST_PORT，再由 Compose 重建。程序内部端口不变。

初次登录口令保存在 runtime/state/gateway/password.txt（仅文件所有者可读；不要把它贴到公共渠道）。初始化不会覆盖现有口令、节点配置或密钥。中心默认没有注册任何计算节点，直到你明确添加。启动后默认显示真实模式而不是演示数据。

Linux 主机仅监听 127.0.0.1:8886。建议在 Mac/Windows 上通过加密 SSH 隧道连接（把 USER、LINUX_HOST 换成实际值）：

```bash
ssh -N -L 8886:127.0.0.1:8886 USER@LINUX_HOST
```

在发起隧道的设备浏览器打开 http://127.0.0.1:8886 。网关要求登录，包括回环连接。不要直接公开 8880、8800、8805、工作节点的 18801 或 Docker Socket。如果以后需要真正从手机访问，使用受认证的私网 HTTPS 反代；反代必须能到达 Linux 主机的回环监听（例如主机上的反代或受控的专用网络转发），并保留登录、限制来源。不要把未加密 HTTP 直接暴露给互联网。本版仅准备中心端与既有 Web 工作台，不负责设置域名、证书或公网反代。

## 2. 工作节点准备

每台机器需要独立配置 OpenSSH Server、可用的专用非管理员 SSH 用户、受限的代码工作区、已安装并验证登录的 Agent CLI（如 Codex CLI）。保持 Agent 默认沙箱和权限审批。Codex 桌面端已登录并不保证 SSH CLI 可用。Windows PowerShell 上先克隆项目并启动只读 Fleet 探针：

```powershell
git clone -b feature/distributed-dispatch https://github.com/AndyZhang32767/SymHost.git
cd SymHost
python ai-town/fleet/fleet_agent.py windows-gpu --bind 127.0.0.1 --port 18801
```

Windows 推荐安装 Python 的 psutil（用于补足硬件采样），NVIDIA GPU 需能在节点执行 nvidia-smi。macOS/Linux 同样可执行：

```bash
python3 ai-town/fleet/fleet_agent.py mac-worker --bind 127.0.0.1 --port 18801
```

探针以普通用户执行，暂时在终端前台运行；若要常驻，可以由你的本地 Codex 配置计划任务或用户级 LaunchAgent/systemd 服务。本包不自行安装或开放 SSH 服务，也不更改工作节点防火墙。中心通过 SSH 本地端口转发读取探针，因此工作节点的 18801 不需要对外监听，节点 SSH 用户需要允许该回环端口转发。

## 3. 接入工作节点（在 Linux 中心）

以下是示例，替换实际节点地址、账号、工作区。先生成或放置一把**专用**密钥在 runtime/ssh/（私钥不应提交到 Git）。如果使用无人值守的专用密钥，务必将其限制在专用用户、可信私网和有限工作区中。只把公钥授权到各工作节点；不要复制个人主 SSH 密钥或 AI API Token 到中心。先独立核验 SSH 服务端公钥指纹，再写入 runtime/ssh/known_hosts；不得关闭 StrictHostKeyChecking。文件运行 UID/GID 应与 .env 一致，私钥权限 600，目录权限 700。示例：如果 Linux 部署用户 UID 是 1000，则可直接运行 ssh-keygen -t ed25519 -f runtime/ssh/id_symhost 并按自身安全策略配置无人值守认证。

以 Windows 的 Codex CLI 为例（示例假定 Windows SSH 默认 cmd，已准备项目目录，并且 codex 在该 SSH 用户的 PATH 上）：

```bash
python3 configure.py add-node \
  --id windows-gpu --name "Windows GPU" --kind gpu \
  --host WINDOWS_VPN_IP --user WINDOWS_SSH_USER \
  --identity id_symhost --tunnel-port 20001 \
  --agent codex --command 'cd /d C:\SymHostProjects && codex exec -'
```

若 SSH 默认 PowerShell，则将可信固定命令换为适配 PowerShell 的命令，例如 Set-Location 到明确工作区后调用 codex exec -；不要在配置中使用管理员或禁用沙箱参数。提交的任务文本通过 stdin 传递，不进入命令字符串。验证 CLI 能非交互读取 stdin、退出码正确。

添加 Mac 节点示例：

```bash
python3 configure.py add-node \
  --id mac-worker --name "MacBook" --kind mac \
  --host MAC_VPN_IP --user MAC_SSH_USER \
  --identity id_symhost --tunnel-port 20002 \
  --agent codex --command 'cd "$HOME/Projects" && codex exec -'
```

可以为同一节点重复注册不同 Agent（沿用相同连接配置/隧道端口），如 --agent claude --command 'cd "$HOME/Projects" && claude -p'。Gemini 等其他 CLI 也可配置，但命令必须已在该节点验证可从 stdin 接收任务，实际语法取决于安装版本。重复修改既有 Agent/连接时明确使用 --replace。节点在不同任务中可选择不同 Agent 类型；本版不自动选择模型，也不合并不同 AI 的上下文。

节点保存后，先用容器的专用 SSH 配置验证实际连接，然后重启中心。若已有运行任务，等待任务结束再重启。

```bash
docker compose exec -T symhost ssh -T symhost-windows-gpu "whoami"
docker compose restart symhost
docker compose logs --tail=100 symhost
```

同一容器中有四个核心服务：Gateway 8886、Console 8880、Fleet 8800、Dispatch 8805。每个节点分配一个中心容器回环端口（20000–29999）用于访问该节点的 18801，只读探针测量实际工作节点；中心显示的是容器内看到的资源，不代表完整物理 Linux 主机的统计。SSH 隧道失败会按 30 秒左右间隔尝试重连，不阻止中心启动。工作节点断电或 VPN 不通时不会凭空产生成功结果。中心根据隧道返回的节点 ID 和新鲜遥测标记在线状态；自动选择会跳过已配置遥测但尚未验证在线的节点。指定节点的执行仍以真实 SSH 退出状态为准。节点系统时间应同步。

## 4. 验证 / 运维

- 将状态保存在 runtime/state；配置与专用 SSH 密钥位于 runtime/config 与 runtime/ssh，均由本地 .gitignore 排除。
- 用 Compose ps 检查健康状态；健康检查需要四个服务可达，并验证无认证请求无法读取任务状态。
- 在中心 Web 控制台选择真实模式/派活中枢，指定机器与 Agent 对应任务类型（codex/claude/gemini/general），提交低风险、可核验的小任务。例如“打印工作目录，并列出当前项目文件名，不要修改内容”。检查是否由目标主机真实完成、报告和退出状态是否正确。
- Linux 配置变更后执行 docker compose restart symhost；升级镜像使用 docker compose up -d --build。重启时任务不会自动重跑，确认远端进程是否仍在运行后再进行重试。
- 备份 runtime（包含私密 token/密钥/口令，应加密并限制访问）；docker compose down 不会删除绑定目录。
- 旧的本机内置队列与外置调度队列不是同一数据文件。外置 hub 停止时，旧内置服务拒绝无执行器的任务，不会自动迁移历史队列。
- 取消任务终止中心 SSH 客户端，不保证目标端所有子进程都停止；需要人工核查。支持任务类型和空闲判断，尚不支持按实时 VRAM/CPU 负载的自动负载均衡、实时日志流、跨机文件自动同步或远程桌面 GUI。
- Docker 镜像构建需要访问容器镜像仓库与 Debian apt 源；代理请在 Linux Docker Engine 中按现有网络策略设置。本环境无 Docker daemon，已做原生 Linux 四服务集成验收，首次真实部署时仍须验证容器构建、工作站 SSH 和 AI CLI。不要将实验版本直接用于生产或司法鉴定原始文件，先复制到独立工作区。

## 5. 文件结构

- compose.yaml：集中式运行及持久化
- Dockerfile：非 root 镜像，内置 Python、Node.js、OpenSSH 客户端
- configure.py：初始化、生成 SSH 别名、注册节点与多个 Agent 的固定命令
- supervise.py：启动全栈服务，监督进程和遥测隧道
- healthcheck.py：四服务健康及鉴权状态
- smoke_test.py / test_configure.py：本机集成与配置测试
- start.sh：初始化并运行中心服务
