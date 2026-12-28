# PCB 传感器局域网监控（PCB Sensor Monitor）

一个可在局域网内直接访问的 PCB 传感器监控系统：

- **Linux 采集机** 通过网口读取 PCB 传感器数据（支持 TCP 客户端、UDP 监听和内置模拟器），在本机提供 HTTP 接口输出数据，并定时把心跳和数据上报到局域网内的 Django 服务。
- **Django 后端** 自动注册设备、记录传感器读数、计算 Linux 主机在线状态（默认 15 秒无心跳即离线），提供只读 JSON 接口。
- **Web 看板** 首页只显示设备编号和一个小终端窗口样式的 Linux 主机在线/离线状态；点击设备后查看实时传感器数据、趋势图和最近记录。页面每 2 秒自动刷新，无需登录，无任何 CDN 或前端构建依赖。
- **PCB 测试管理页**（`/testing/`）：提供工单表、设备状态表、测试结果表、客户/用户基础资料表，以及“下发工单 / 上内存确认 / 开始 / 中止”控制；测试机台通过网口上报 `pos / no / cells` 状态、按内存条上传测试结果并轮询控制指令。详见第 13 节。

采集端上报接口、测试机台状态/结果/控制回执接口使用令牌鉴权（`X-Ingest-Token` 或 `Authorization: Bearer`）；页面和只读接口面向同一局域网公开。

---

## 1. 架构与数据流

```text
PCB 传感器（网口 / 串口服务器）
        │  TCP 行数据 / UDP 数据包 / 模拟数据
        ▼
Linux 采集机：agent/pcb_agent.py
        │  ├─ 本机 HTTP 接口 :8081  (/health  /api/status  /api/latest)
        │  └─ 每 2 秒上报心跳 + 最新数据
        │       POST http://<服务器IP>:8000/api/v1/telemetry/ingest/
        │       Header: X-Ingest-Token: <PCB_INGEST_TOKEN>
        ▼
Django + DRF + SQLite（服务器电脑）
        │  只读 JSON API：/api/v1/devices/  /api/v1/devices/<device_id>/
        ▼
Web 看板（同局域网任意电脑/手机浏览器）
   页面每 2 秒轮询后端 → 更新设备在线状态、实时数据、趋势图和记录
```

**在线判定规则**

- 采集机每次上报（心跳或数据）都会刷新服务端记录的 `last_seen`。
- 服务端在 `PCB_DEVICE_OFFLINE_SECONDS`（默认 15 秒）内收到过该设备的上报，并且设备处于启用状态，则判定 `online=true`（在线）；超过则离线。
- 采集机在没有新传感器数据时仍会按 `PCB_PUSH_INTERVAL`（默认 2 秒）发送纯心跳，所以“主机在线”只代表 Linux 采集程序和后端链路正常。
- 在 Django Admin 中取消设备“是否启用”（`is_active`）后，设备显示为“已停用”（`status=disabled`）。

---

## 2. 目录结构

```text
PCB-Management/
├─ agent/
│  ├─ pcb_agent.py                 Linux 传感器采集代理（仅 Python 3 标准库，无需 pip 安装依赖）
│  ├─ pcb_tester_sim.py            测试机台模拟器（上报状态、响应控制、按内存条上传结果）
│  └─ test_pcb_agent.py            采集代理单元测试（解析、TCP/UDP 读取、本机 HTTP、上报载荷）
├─ backend/
│  ├─ apps/telemetry/              传感器监控 app：Device / SensorReading / API / 页面 / 清理命令
│  ├─ apps/pcbtest/                测试管理 app：TestDevice / TestResult / ControlCommand / API / 页面
│  ├─ apps/workorders/             工单模型（已扩展状态、下发设备、时间节点）
│  ├─ apps/customers/              客户模型（客户编号可自动生成）
│  ├─ config/                      settings.py、urls.py
│  ├─ requirements.txt             Django、DRF、waitress、whitenoise 等
│  ├─ manage.py
│  ├─ db.sqlite3                   已执行全部迁移（telemetry / pcbtest / workorders / customers）
│  └─ .venv/                       本项目现有虚拟环境（Python 3.12）
├─ frontend/
│  ├─ templates/telemetry/         base.html、dashboard.html、device_detail.html、testing.html
│  └─ static/telemetry/            css/app.css、js/dashboard.js、js/device.js、js/testing.js、favicon.svg
├─ deployment/
│  ├─ server.env.example           后端环境变量示例
│  ├─ agent.env.example            采集端环境变量示例
│  ├─ pcb-server.service           后端 systemd 服务（waitress，监听 0.0.0.0:8000）
│  ├─ pcb-agent.service            采集端 systemd 服务
│  ├─ start_server.ps1             Windows 本地启动脚本（自动 migrate + collectstatic + waitress）
│  └─ start_server.sh              Linux / macOS 启动脚本
└─ README.md
```

---

## 3. 快速开始（Windows 本地演示）

> 需要 Python 3.10+。仓库中已有 `backend/.venv`；如果换机器或新克隆的目录里没有 `.venv`，按下面命令创建。

### 3.1 启动后端（服务器）

```powershell
cd C:\myself\okn-iot\okn-iot\PCB-Management\backend

# 仅当 backend\.venv 不存在时需要创建虚拟环境：
python -m venv .venv

# 安装/更新依赖；执行数据库迁移
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
cd ..
powershell -ExecutionPolicy Bypass -File .\deployment\start_server.ps1
```

`start_server.ps1` 会依次执行数据库迁移、`collectstatic`，然后用 waitress 监听 `0.0.0.0:8000`。

- 本机浏览器打开：<http://127.0.0.1:8000/>
- 同一局域网其他电脑/手机打开：`http://<服务器电脑的局域网IP>:8000/`（在服务器上执行 `ipconfig` 查看 IPv4 地址）。
- 首次访问时 Windows 防火墙可能弹窗，请允许“专用网络”；或手动放行 TCP 8000：

```powershell
New-NetFirewallRule -DisplayName "PCB Sensor Monitor (TCP 8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

**配置方式（可选）**

```powershell
Copy-Item .\deployment\server.env.example .\deployment\server.env
notepad .\deployment\server.env
```

`deployment\server.env` 存在时启动脚本会自动加载；不创建也能以默认值运行（默认令牌 `pcb-local-dev-token-2026`、离线阈值 15 秒、允许所有 Host）。改完配置需重启脚本。

开发调试也可用：

```powershell
.\deployment\start_server.ps1 -Dev
# 等价于：cd backend; .\.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000 --noreload
```

### 3.2 启动采集端（同一台电脑先跑通模拟器）

另开一个 PowerShell 窗口：

```powershell
cd C:\myself\okn-iot\okn-iot\PCB-Management\agent
..\backend\.venv\Scripts\python.exe pcb_agent.py `
  --device-id PCB-LINUX-01 `
  --backend-url http://127.0.0.1:8000 `
  --sensor-mode simulate
```

约 2 秒后刷新首页，会出现设备卡片 **PCB-LINUX-01** 和“Linux 主机在线”小窗口；点击卡片查看实时传感器数据（温度/湿度/气压/电压/电流）、趋势图和最近记录。按 `Ctrl+C` 停止采集端，约 15 秒后页面会自动变为“Linux 主机离线”。

Windows 下如果需要在命令行传中文名称/位置，建议用环境变量（避免控制台编码问题）：

```powershell
$env:PCB_DEVICE_NAME = "一号测试台"
$env:PCB_LOCATION = "A 车间 3 号工位"
..\backend\.venv\Scripts\python.exe pcb_agent.py --device-id PCB-LINUX-01 --backend-url http://127.0.0.1:8000 --sensor-mode simulate
```

> 正式在 Linux 采集机上使用时，`--backend-url` 要改成运行后端电脑的局域网 IP，例如 `http://192.168.1.10:8000`，并确保两台机器在同一局域网、后端端口已放行。

### 3.3 测试管理仿真（工单 / 设备状态 / 测试结果 / 控制）

保持后端运行，再开一个 PowerShell 窗口启动测试机台模拟器（仅标准库）：

```powershell
cd C:\myself\okn-iot\okn-iot\PCB-Management\agent
..\backend\.venv\Scripts\python.exe pcb_tester_sim.py `
  --backend-url http://127.0.0.1:8000 `
  --device-id SIM-TESTER-01 --pos SZ --cabinet-no WH-01 --platform SIM-PCB --no 123
```

1. 浏览器打开 <http://127.0.0.1:8000/testing/>，设备状态表大约 2 秒内出现 `SIM-TESTER-01`。
2. 在页面“基础资料”中展开“新增客户”“新增用户”，再填写“新增工单”，创建一条工单。
3. 在“测试控制”选择测试设备和工单，依次点击 **下发工单 → 上内存确认 → 开始**；模拟器轮询到指令后回执，状态变为运行中，并在几秒后按内存条上传测试结果，测试结果表随之出现记录。
4. 点击 **中止** 后工单变为已中止，设备恢复空闲；再次下发同一工单可重新开始。也可以直接调用第 13 节的 HTTP 接口进行联调。

---

## 4. Linux 采集机部署

采集代理 `agent/pcb_agent.py` 只使用 Python 3 标准库（要求 Python 3.8+），把 `agent/` 复制到采集机即可运行，不需要安装任何第三方包。

### 4.1 传感器数据格式

代理会把网口收到的每一行/每个数据包解析成扁平指标字典，支持以下两种常见格式：

- **JSON**（一行一个对象）：

  ```json
  {"temperature": 36.5, "humidity": 55.2, "voltage": 3.31, "current": 0.86}
  ```

  也支持外包一层 `metrics`：

  ```json
  {"metrics": {"temperature": 36.5, "humidity": 55.2}}
  ```

- **键值对文本**（分隔符可为逗号、分号或空格）：

  ```text
  temperature=36.5, humidity=55.2, voltage=3.31, current=0.86
  ```

指标值支持数字、文本、布尔值和 `null`；嵌套对象和数组会被忽略；未知指标名会原样保存并以原始 key 展示（已内置常见指标的中文名和单位，见第 8 节）。

### 4.2 三种采集模式

| 模式 | `PCB_SENSOR_MODE` | 适用场景 | 关键配置 |
| --- | --- | --- | --- |
| 模拟器 | `simulate` | 没有真实传感器时联调/演示 | 无需额外配置，默认生成温度、湿度、气压、电压、电流 |
| TCP 客户端 | `tcp` | 传感器或串口服务器作为 TCP Server，持续按行输出（以 `\n` 结束） | `PCB_SENSOR_HOST`=传感器 IP，`PCB_SENSOR_PORT`=传感器端口（默认 9000）；断线自动重连 |
| UDP 监听 | `udp` | 传感器/网关主动把数据包发到采集机端口 | `PCB_SENSOR_HOST=0.0.0.0`，`PCB_SENSOR_PORT=9000`（按实际修改）；超过 `PCB_SENSOR_TIMEOUT` 无数据包会标记传感器未连接 |

说明：

- **串口 / RS485 传感器**：推荐把串口服务器配置成 TCP Server（按行输出）后用 `tcp` 模式连接；或者在本机用 `socat` / 厂商工具把串口数据转为 TCP/UDP，再让代理读取。代理本身不直接打开 `/dev/ttyUSB*`。
- **UDP 防火墙**：采集机需放行 UDP 端口（默认 9000）入站，例如 `sudo ufw allow 9000/udp`。
- **自定义协议**：如果你的传感器输出的是其它格式，可先把数据转换成上述 JSON/键值对行，或者修改 `pcb_agent.py` 里的 `parse_sensor_line()`。

### 4.3 本机 HTTP 接口（接口输出）

代理启动后默认监听 `0.0.0.0:8081`（`PCB_LISTEN_HOST` / `PCB_LISTEN_PORT`），只读、无鉴权，响应带 `Access-Control-Allow-Origin: *`：

| 接口 | 说明 |
| --- | --- |
| `GET /` | 接口清单与版本 |
| `GET /health` | 进程存活检查，返回 `{"status":"ok","device_id":...,"time":...,"uptime_seconds":...}` |
| `GET /api/status` | 采集代理运行状态：传感器模式、连接状态、最近错误、接收帧数、上报后端地址、最近一次上报是否成功等 |
| `GET /api/latest` | 最新一次传感器数据：`{"device_id":...,"recorded_at":...,"metrics":{...},"sensor_connected":...,"sensor_last_error":...}`；尚未收到数据时返回 HTTP 503 |

```bash
curl http://127.0.0.1:8081/health
curl http://127.0.0.1:8081/api/status
curl http://127.0.0.1:8081/api/latest
```

把 `PCB_LISTEN_HOST` 设为 `127.0.0.1` 可只允许本机访问；默认 `0.0.0.0` 时同局域网其他电脑也能访问这些只读接口（需放行 TCP 8081）。

### 4.4 命令行参数与环境变量

所有参数都可用命令行或环境变量设置；命令行参数在同时存在时优先（默认值见下表）。

| 命令行参数 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--device-id` | `PCB_DEVICE_ID` | `PCB-LINUX-01` | 设备编号（页面显示）；仅允许字母、数字、`_`、`-`、`.`，长度 1-64，且至少含一个字母或数字 |
| `--device-name` | `PCB_DEVICE_NAME` | 空 | 设备名称（≤100 字符），仅在后端首次注册且名称为空时写入 |
| `--location` | `PCB_LOCATION` | 空 | 安装位置（≤120 字符），同上 |
| `--backend-url` | `PCB_BACKEND_URL` | `http://127.0.0.1:8000` | 后端地址，需以 `http://` 或 `https://` 开头 |
| `--token` | `PCB_INGEST_TOKEN` | `pcb-local-dev-token-2026` | 上报令牌，必须与后端一致；建议只放在环境变量/配置文件中 |
| `--sensor-mode` | `PCB_SENSOR_MODE` | `simulate` | `simulate` / `tcp` / `udp` |
| `--sensor-host` | `PCB_SENSOR_HOST` | tcp/simulate: `127.0.0.1`；udp: `0.0.0.0` | tcp 模式为传感器 IP；udp 模式为本机监听地址 |
| `--sensor-port` | `PCB_SENSOR_PORT` | `9000` | 传感器端口 / UDP 监听端口 |
| `--listen-host` | `PCB_LISTEN_HOST` | `0.0.0.0` | 本机 HTTP 接口监听地址 |
| `--listen-port` | `PCB_LISTEN_PORT` | `8081` | 本机 HTTP 接口端口 |
| `--push-interval` | `PCB_PUSH_INTERVAL` | `2.0` | 上报/心跳间隔（秒），应小于后端的离线阈值（默认 15 秒） |
| `--sensor-timeout` | `PCB_SENSOR_TIMEOUT` | `10.0` | TCP 连接超时；UDP 超过该秒数无数据包判定传感器断开 |
| `--reconnect-interval` | `PCB_RECONNECT_INTERVAL` | `2.0` | 传感器连接失败/断开后的重连间隔（秒） |
| `--http-timeout` | `PCB_HTTP_TIMEOUT` | `5.0` | 上报后端的 HTTP 超时（秒） |
| `--log-level` | `PCB_LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `--version` | — | — | 查看版本号 |

```bash
python3 pcb_agent.py --help
```

**手动加载环境变量启动（Linux）**

```bash
sudo mkdir -p /etc/pcb-agent
sudo cp deployment/agent.env.example /etc/pcb-agent/agent.env
sudo chmod 600 /etc/pcb-agent/agent.env
sudo nano /etc/pcb-agent/agent.env          # 修改设备编号、后端 IP、令牌、传感器模式等
set -a; . /etc/pcb-agent/agent.env; set +a
python3 agent/pcb_agent.py
```

> `agent.env` 采用 `KEY=VALUE` 格式（与 systemd `EnvironmentFile` 兼容），不要写 `export`；值里包含空格时用双引号包住（示例中 `PCB_DEVICE_NAME`、`PCB_LOCATION` 已加引号）。如果不习惯 shell 的 `.` 加载方式，也可以直接把这些变量 `export` 后再运行，或在命令行传参。

### 4.5 用 systemd 常驻运行（Linux 采集机）

以下示例假设代码复制到 `/opt/pcb-monitor`，请在 `PCB-Management/` 目录下执行：

```bash
# 1) 复制采集脚本（不需要虚拟环境）
sudo mkdir -p /opt/pcb-monitor
sudo cp -r agent /opt/pcb-monitor/

# 2) 准备环境变量文件
sudo mkdir -p /etc/pcb-agent
sudo cp deployment/agent.env.example /etc/pcb-agent/agent.env
sudo chmod 600 /etc/pcb-agent/agent.env
sudo nano /etc/pcb-agent/agent.env

# 3) 安装并启动 systemd 服务
sudo cp deployment/pcb-agent.service /etc/systemd/system/pcb-agent.service
sudo systemctl daemon-reload
sudo systemctl enable --now pcb-agent

# 4) 查看状态与日志
systemctl status pcb-agent
journalctl -u pcb-agent -f
```

`pcb-agent.service` 默认使用 `/usr/bin/python3` 运行，并以 systemd 的 `DynamicUser` 临时用户启动（无需创建专用账号）。如果采集机的 Python 3 不在 `/usr/bin/python3`，修改 service 文件中的 `ExecStart` 即可。若你把项目复制到了其他目录，请同步修改 service 文件里的路径。

停止采集端会同时停止心跳，约 `PCB_DEVICE_OFFLINE_SECONDS` 秒后 Web 页面显示“Linux 主机离线”。

---

## 5. 服务端部署

### 5.1 Windows 本地部署

使用第 3.1 节的 `deployment\start_server.ps1` 即可：自动迁移、收集静态文件、以 waitress 多线程服务监听 `0.0.0.0:8000`。需要长期运行时保持该 PowerShell 窗口不要关闭；也可以注册为开机启动计划任务（可选，路径按实际修改）：

```powershell
schtasks /Create /TN "PCB Sensor Monitor" /SC ONSTART /RU SYSTEM /RL HIGHEST /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\myself\okn-iot\okn-iot\PCB-Management\deployment\start_server.ps1"
```

### 5.2 Linux 服务器（systemd + waitress）

```bash
# 1) 复制项目到 /opt/pcb-monitor（不要复制 Windows 的 backend/.venv；可用 rsync/scp/git）
sudo mkdir -p /opt/pcb-monitor
sudo rsync -a --exclude 'backend/.venv' --exclude 'backend/staticfiles' \
  --exclude '__pycache__' --exclude 'backend/db.sqlite3' \
  PCB-Management/ /opt/pcb-monitor/
# 说明：排除 db.sqlite3 表示在 Linux 上使用全新数据库；如需保留已有设备数据，请把 db.sqlite3 一并复制。

# 2) 创建运行用户和 Python 虚拟环境
sudo useradd --system --no-create-home --shell /usr/sbin/nologin pcb 2>/dev/null || true
cd /opt/pcb-monitor/backend
sudo python3 -m venv .venv
sudo .venv/bin/pip install --upgrade pip
sudo .venv/bin/pip install -r requirements.txt
sudo chown -R pcb:pcb /opt/pcb-monitor/backend

# 3) 配置后端环境变量
sudo mkdir -p /etc/pcb-server
sudo cp /opt/pcb-monitor/deployment/server.env.example /etc/pcb-server/server.env
sudo chmod 600 /etc/pcb-server/server.env
sudo nano /etc/pcb-server/server.env       # 修改 DJANGO_SECRET_KEY、PCB_INGEST_TOKEN 等

# 4) 初始化数据库（后续启动服务时也会自动 migrate）
sudo -u pcb .venv/bin/python manage.py migrate --noinput
# 如需登录 /admin/ 后台管理设备，创建管理员：
# sudo -u pcb .venv/bin/python manage.py createsuperuser

# 5) 安装并启动 systemd 服务
sudo cp /opt/pcb-monitor/deployment/pcb-server.service /etc/systemd/system/pcb-server.service
sudo systemctl daemon-reload
sudo systemctl enable --now pcb-server
systemctl status pcb-server
journalctl -u pcb-server -f
```

`pcb-server.service` 的 `ExecStartPre` 会先执行 `migrate` 和 `collectstatic`，然后以 waitress 监听 `0.0.0.0:8000`。

如果不使用 systemd，也可以手动启动（`DJANGO_DEBUG` 默认 `false`，会先迁移和收集静态文件）：

```bash
./deployment/start_server.sh
# 或指定端口：PCB_PORT=8000 ./deployment/start_server.sh
```

首次从 Windows 复制过去的 `.sh` 文件若没有执行权限，运行 `chmod +x deployment/start_server.sh` 或用 `bash deployment/start_server.sh`。

### 5.3 防火墙放行

只放行实际使用的端口，最好限定在局域网网段：

```bash
# Ubuntu / Debian (ufw) 示例
sudo ufw allow 8000/tcp        # Web 与 API（采集机上报也走这个端口）
sudo ufw allow 8081/tcp        # 可选：需要从其他电脑访问采集机的本机 HTTP 接口时才放行

# CentOS / RHEL / Fedora (firewalld) 示例
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload
```

- 后端服务器：TCP 8000 入站（Web 页面 + 采集端上报）。
- Linux 采集机（UDP 模式）：传感器数据端口（默认 UDP 9000）入站。
- Linux 采集机（可选）：TCP 8081 入站（外部访问本地 HTTP 接口）。

---

## 6. 后端配置项

配置文件模板：`deployment/server.env.example`（Linux systemd 放到 `/etc/pcb-server/server.env`；Windows 复制为 `deployment/server.env`）。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | 内置开发密钥 | Django 密钥；正式部署务必改成随机长字符串 |
| `DJANGO_DEBUG` | 未通过启动脚本启动时 `true`；`start_server.ps1` / `.sh` 启动时默认 `false` | 设为 `false` 时由 WhiteNoise 从 `backend/staticfiles/` 提供静态文件，必须先 `collectstatic`（两个启动脚本和 systemd 服务会自动执行） |
| `DJANGO_ALLOWED_HOSTS` | `*` | 允许的 Host，逗号分隔，例如 `192.168.1.10,localhost,127.0.0.1`；保持 `*` 表示不限制（局域网方便） |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | 空 | 通过 HTTPS 反向代理等场景填写来源，例如 `http://192.168.1.10:8000`；纯局域网 HTTP 可留空 |
| `PCB_INGEST_TOKEN` | `pcb-local-dev-token-2026` | 采集端上报令牌，必须与采集端一致；为空时拒绝所有上报（503） |
| `PCB_DEVICE_OFFLINE_SECONDS` | `15` | 超过多少秒未收到心跳判定离线（最小 1） |
| `PCB_READING_PAGE_SIZE` | `60` | 详情接口/页面默认返回的最近读数条数（1-500） |
| `PCB_READING_RETENTION_DAYS` | `7` | 历史传感器读数保留天数（最小 1） |

> **安全提示**：默认令牌仅用于本地联调。正式使用时请把后端的 `PCB_INGEST_TOKEN` 和采集端的 `PCB_INGEST_TOKEN` 改成同一串随机值（例如 `python -c "import secrets; print(secrets.token_urlsafe(24))"`）。Web 页面和只读接口设计为局域网内公开只读；不要把 8000 端口直接暴露到公网，如需外网访问请放在带认证的反向代理之后。

---

## 7. HTTP 接口说明

### 7.1 采集上报：`POST /api/v1/telemetry/ingest/`

请求头：

- `Content-Type: application/json`
- `X-Ingest-Token: <令牌>`，或 `Authorization: Bearer <令牌>`（二选一）

请求体字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `device_id` | 是 | 设备编号，字符串；只允许字母、数字、`_`、`-`、`.`，长度 1-64，且至少含一个字母或数字 |
| `metrics` | 否 | 扁平 JSON 对象：最多 64 个指标，key 长度 1-64，值只能是数字（有限值）、文本（≤200 字符）、布尔值或 `null`，整体序列化后 ≤16 KB。缺省、`null` 或 `{}` 时仅作为心跳，不创建读数记录 |
| `timestamp` | 否 | 采样时间，ISO 8601 字符串（如 `2026-12-28T10:30:00+08:00`）；缺省或空字符串取服务器当前时间；不带时区的按 `Asia/Shanghai` 解析 |
| `device_name` | 否 | 设备名称（≤100 字符）；仅当库中该设备名称为空时写入 |
| `location` | 否 | 安装位置（≤120 字符）；仅当库中该设备位置为空时写入 |

行为：

- 设备不存在时**自动注册**（首次上报即出现在首页）；每次上报刷新 `last_seen` 和来源 IP（`last_ip`）。
- 带非空 `metrics` 时创建一条 `SensorReading` 并返回 **201**；纯心跳返回 **200** 且 `reading_id`/`recorded_at` 为 `null`。
- 错误统一返回 `{"detail": "..."}`：令牌错误 **401**，请求体/字段校验失败 **400**，服务端未配置令牌 **503**。
- 上报时最多每小时顺带清理一次超过保留天数的历史读数。

```bash
# 心跳（不产生传感器读数）
curl -X POST http://192.168.1.10:8000/api/v1/telemetry/ingest/ \
  -H "Content-Type: application/json" \
  -H "X-Ingest-Token: pcb-local-dev-token-2026" \
  -d '{"device_id":"PCB-LINUX-01","device_name":"一号测试台","location":"A 车间 3 号工位"}'

# 上报一次传感器数据（返回 201）
curl -X POST http://192.168.1.10:8000/api/v1/telemetry/ingest/ \
  -H "Content-Type: application/json" \
  -H "X-Ingest-Token: pcb-local-dev-token-2026" \
  -d '{"device_id":"PCB-LINUX-01","timestamp":"2026-12-28T10:30:00+08:00","metrics":{"temperature":36.5,"humidity":55.2,"voltage":3.31,"current":0.86}}'
```

带数据上报的响应示例（201）：

```json
{
  "ok": true,
  "device_id": "PCB-LINUX-01",
  "online": true,
  "status": "online",
  "reading_id": 12,
  "recorded_at": "2026-12-28T02:30:00Z",
  "server_time": "2026-12-28T02:30:00.123456Z"
}
```

### 7.2 设备列表：`GET /api/v1/devices/`

公开只读，无需登录。响应示例：

```json
{
  "devices": [
    {
      "id": 1,
      "device_id": "PCB-LINUX-01",
      "name": "一号测试台",
      "location": "A 车间 3 号工位",
      "is_active": true,
      "online": true,
      "status": "online",
      "status_label": "在线",
      "last_seen": "2026-12-28T04:53:26.664076Z",
      "last_ip": "192.168.1.21",
      "created_at": "2026-12-28T04:53:20.579901Z",
      "updated_at": "2026-12-28T04:53:26.666093Z"
    }
  ],
  "total": 1,
  "online": 1,
  "offline": 0,
  "server_time": "2026-12-28T04:53:27.000000Z",
  "offline_after_seconds": 15
}
```

- `status`：`online`（在线）/ `offline`（离线）/ `disabled`（后台已停用）；`online` 为 `true` 当且仅当设备启用且 `last_seen` 在离线阈值内。
- `offline` 字段 = `total - online`（包含后台停用的设备）。
- `devices` 按 `device_id` 排序。

### 7.3 设备详情：`GET /api/v1/devices/<device_id>/?limit=60`

公开只读，无需登录。

- `limit` 可选，整数，范围 1-500（超出会被截到 1/500），默认 `PCB_READING_PAGE_SIZE`（60）；非整数返回 400。
- 设备不存在返回 404：`{"detail": "设备不存在。"}`。
- `readings` 按 `recorded_at` 倒序、`id` 倒序排列；`latest` 为最新一条读数（无读数时为 `null`）。
- `catalog` 始终包含全部内置指标名称/单位，并补充最近读数中出现过的未知指标（中文名回退为原始 key、单位为空）。

响应结构示例：

```json
{
  "device": { "device_id": "PCB-LINUX-01", "online": true, "status": "online", "...": "..." },
  "latest": {
    "id": 12,
    "recorded_at": "2026-12-28T04:53:30.691000Z",
    "received_at": "2026-12-28T04:53:30.707589Z",
    "metrics": { "temperature": 37.47, "humidity": 59.3, "pressure": 101.31, "voltage": 3.333, "current": 0.924 }
  },
  "readings": [ "…与 latest 相同结构，最多 limit 条…" ],
  "catalog": {
    "temperature": { "label": "温度", "unit": "°C" },
    "humidity": { "label": "湿度", "unit": "%RH" },
    "voltage": { "label": "电压", "unit": "V" }
  },
  "server_time": "2026-12-28T04:53:31.000000Z",
  "offline_after_seconds": 15,
  "limit": 60
}
```

### 7.4 页面路由

| 路由 | 说明 |
| --- | --- |
| `GET /` | 设备总览：设备卡片（设备编号 + Linux 主机在线状态小窗口）、在线/离线/总数统计 |
| `GET /devices/<device_id>/` | 设备详情：主机状态窗口、最后心跳/最近采集/来源 IP/记录数、实时指标卡片、趋势图（Canvas 绘制，可切换指标）、最近记录表格；前端通过详情 API 取数 |
| `GET /admin/` | Django 管理后台（原有功能）：可查看 `采集设备` / `传感器数据`，修改名称、位置，或取消启用使设备显示“已停用” |

页面每 2 秒自动轮询接口；切换到其他浏览器标签时暂停请求，切回时立即刷新。页面与接口的交互完全在前端完成（`frontend/static/telemetry/js/dashboard.js`、`device.js`）。

---

## 8. 内置指标目录

`backend/apps/telemetry/metrics.py` 中预置了以下指标的中文名和单位（上报其他 key 仍可正常保存与显示）：

| key | 中文名 | 单位 |
| --- | --- | --- |
| `temperature` | 温度 | °C |
| `humidity` | 湿度 | %RH |
| `pressure` | 气压 | kPa |
| `voltage` | 电压 | V |
| `current` | 电流 | A |
| `power` | 功率 | W |
| `resistance` | 电阻 | Ω |
| `vibration` | 振动 | mm/s |
| `tilt` | 倾角 | ° |
| `strain` | 应变 | με |
| `dew_point` | 露点 | °C |
| `co2` | CO₂ 浓度 | ppm |
| `tvoc` | TVOC | ppb |
| `particulate` | 颗粒物 | μg/m³ |

模拟器 `simulate` 模式默认生成 `temperature`、`humidity`、`pressure`、`voltage`、`current` 五个指标。

---

## 9. 数据库与维护

- 数据库：`backend/db.sqlite3`（SQLite，零额外部署）。新增应用 `apps.telemetry` 的迁移已生成并应用（`telemetry.0001_initial`）。
- 数据表：
  - `Device`（采集设备）：`device_id`（唯一）、`name`、`location`、`is_active`、`last_seen`、`last_ip`、`created_at`、`updated_at`。
  - `SensorReading`（传感器数据）：`device`（外键，级联删除）、`recorded_at`（采集时间）、`received_at`（服务端接收时间）、`metrics`（JSON），带 `(device, recorded_at)` 和 `received_at` 索引。
- 历史清理：
  - 默认保留 7 天；上报数据时最多每小时自动清理一次（按 `received_at` 判断），清理失败不影响上报。
  - 手动清理命令：

    ```bash
    cd backend
    .\.venv\Scripts\python.exe manage.py prune_readings              # 按默认/环境变量天数
    .\.venv\Scripts\python.exe manage.py prune_readings --days 30    # 只保留最近 30 天
    ```

    Linux 下把 `.\.venv\Scripts\python.exe` 换成 `.venv/bin/python`。
- 常用命令：

  ```bash
  .\.venv\Scripts\python.exe manage.py migrate
  .\.venv\Scripts\python.exe manage.py createsuperuser
  .\.venv\Scripts\python.exe manage.py collectstatic --noinput
  ```

---

## 10. 测试

```powershell
# 后端测试（31 个：传感器监控 15 个 + 测试管理 16 个：状态上报、控制流程、结果上传、基础资料、页面渲染等）
cd C:\myself\okn-iot\okn-iot\PCB-Management\backend
.\.venv\Scripts\python.exe manage.py test apps.telemetry apps.pcbtest -v 2
.\.venv\Scripts\python.exe manage.py check

# 采集代理测试（14 个：解析、模拟器、TCP/UDP 读取线程、本机 HTTP 接口、上报载荷）
.\.venv\Scripts\python.exe -m unittest discover -s ..\agent -p "test_*.py" -v
```

Linux 下将解释器路径换成 `backend/.venv/bin/python` 即可。测试使用内存测试数据库和随机本地端口，不会污染 `db.sqlite3`。

---

## 11. 常见问题排查

| 现象 | 排查方向 |
| --- | --- |
| 局域网其他电脑打不开网页 | ① 确认后端监听的是 `0.0.0.0:8000`（不是 `127.0.0.1:8000`）；② 放行服务器防火墙 TCP 8000（Windows 防火墙 / ufw / firewalld）；③ 用 `ipconfig` 或 `ip addr` 确认真实局域网 IP，且两台电脑在同一网段能互相 `ping`；④ 若设置了 `DJANGO_ALLOWED_HOSTS`，确保包含用来访问的 IP，或先设为 `*` 验证 |
| 页面显示“无法连接后端服务” | 服务器上的 Django/waitress 进程是否仍在运行；浏览器 F12 Network 中 `/api/v1/devices/` 是否返回 200；是否用错了 IP/端口 |
| 设备卡片一直显示离线 | 在采集机执行 `curl http://127.0.0.1:8081/api/status`，查看 `last_push_ok`/`last_push_error`；确认 `PCB_BACKEND_URL` 是服务器的局域网 IP 且端口可达；确认令牌一致（401 表示令牌错误）；确认采集端 `PCB_PUSH_INTERVAL` 小于 `PCB_DEVICE_OFFLINE_SECONDS`；`journalctl -u pcb-agent -f` 查看日志 |
| 采集端日志“HTTP 401” | 两端 `PCB_INGEST_TOKEN` 不一致，或配置值带了多余引号/空格；修改后重启两端服务 |
| 采集端日志“无法连接后端” | `PCB_BACKEND_URL` 错误、后端未启动、服务器防火墙未放行 8000、采集机与服务器不在同一局域网/路由不通 |
| 页面样式丢失、没有图表 | `DJANGO_DEBUG=false` 时没有执行 `collectstatic`。运行 `manage.py collectstatic --noinput`，或直接使用 `start_server.ps1` / `start_server.sh` / systemd 服务（会自动执行） |
| 首页显示“还没有采集节点” | 采集端还没有成功上报过。用 `curl` 手动上报一次心脏测试（见 7.1），或查看采集端日志是否出现“首次上报成功” |
| `/api/latest` 返回 503 或详情页提示“尚未收到传感器数据” | 采集代理还没有收到过传感器数据：检查 `PCB_SENSOR_MODE`、`PCB_SENSOR_HOST`、`PCB_SENSOR_PORT`；`/api/status` 里看 `sensor_connected` 与 `sensor_last_error`；TCP 模式确认传感器按行输出并以 `\n` 结尾；UDP 模式确认采集机防火墙放行 UDP 端口、传感器确实在往该 IP:端口发包 |
| 时间显示相差数小时 | 后端以 UTC 存储时间（`USE_TZ=True`，时区 `Asia/Shanghai`），页面用浏览器本地时区显示；上报的 `timestamp` 不带时区时按 `Asia/Shanghai` 解释。若仍不对，检查采集机/服务器系统时区 |
| 想删除某台测试设备 | 在 `/admin/` 的“采集设备”中删除（会级联删除其读数）；或 `manage.py shell -c "from apps.telemetry.models import Device; Device.objects.filter(device_id='XXX').delete()"` |
| 端口 8000 被占用 | `start_server.ps1 -Port 8001` 或修改 `.ps1/.sh`/systemd 中监听端口，同时更新采集端 `PCB_BACKEND_URL` 与访问地址 |
| `/testing/` 设备状态表为空或设备离线 | 测试机台/模拟器是否在向 `POST /api/v1/testing/device-status/` 上报并返回 200；检查 `PCB_BACKEND_URL`、令牌、采集机与服务器是否互通；设备超过 `PCB_DEVICE_OFFLINE_SECONDS` 未上报会显示离线 |
| 测试控制按钮报“请先下发工单”“请先完成上内存确认”等 | 控制有顺序要求：先选择设备与工单点击下发工单，再点击上内存确认，最后才能开始；设备正在执行工单时需先中止才能重新下发；`中止` 只对执行中的工单有效 |
| 下发后模拟器/机台未执行指令 | 机台需要用 `GET /api/v1/testing/devices/<device_key>/control/` 轮询待执行指令并调用 `/control/ack/` 回执；控制指令会一直保持 `pending` 直到机台回执；在 `/admin/` 的“控制指令”中可查看状态 |
| 测试结果表为空 | 确认状态上报已注册对应工单和设备标识；上传接口 `POST /api/v1/testing/results/` 需要携带 `work_order_id`，每条结果至少包含 `dimm_no` 或 `serial_number`；返回 201 后刷新页面 |
| 测试结果报“未知的测试结果状态” | `status/result` 支持 `pass`、`fail`、`error`、`skipped`、`running` 及中文“通过/失败/异常/跳过/测试中”等别名 |
| 工单测试计划文件打不开 | 计划文件保存在 `backend/media/workorder_plans/`，页面通过 `/api/v1/testing/workorders/<id>/plan/` 下载；确认文件已上传且进程有读取权限；文件格式仅支持 PDF/Excel/Word，≤20 MB |

---

## 12. 设计说明与边界

- **技术栈**：沿用现有 Django 5.2 + DRF + SQLite；新增 `waitress`（WSGI 服务器）和 `whitenoise`（静态文件服务）记入 `backend/requirements.txt`。未引入已停止维护的 djongo / MongoDB。
- **无构建前端**：模板 + 原生 CSS/JS，图表用 Canvas 自绘（无 ECharts 等外部库、无 CDN），断网局域网可用。
- **静态文件（`collectstatic`）**：`DJANGO_DEBUG=false` 时由 WhiteNoise 从 `backend/staticfiles/` 提供 CSS/JS；该目录是生成产物（已加入 `.gitignore`），每次部署或修改前端后执行一次 `manage.py collectstatic --noinput` 即可，启动脚本和 systemd 服务会自动处理。
- **数据规模**：默认每 2 秒一条读数，单设备每天约 4.3 万条，保留 7 天约 30 万条。少量设备 + SQLite 足够；如果设备很多或采样很快，可调大 `PCB_PUSH_INTERVAL`、调小 `PCB_READING_RETENTION_DAYS`，或迁移到 PostgreSQL/MySQL（修改 `backend/config/settings.py` 的 `DATABASES` 并重新迁移即可，Telemetry 代码未使用 SQLite 专有特性）。
- **安全范围**：面向可信局域网。页面和只读 API 无登录；上报接口有令牌校验；Django Admin 仍使用原有账号登录。不要直接暴露到公网。
- **轮询刷新**：页面轮询间隔固定为 2 秒（`frontend/static/telemetry/js/dashboard.js`、`device.js` 顶部的 `POLL_INTERVAL_MS`），属于前端静态文件。修改前端文件后：开发模式（`DJANGO_DEBUG=true`）直接刷新浏览器即可；正式模式（`DJANGO_DEBUG=false`）需要重新执行 `collectstatic`（`start_server.ps1` / `start_server.sh` / systemd 服务启动时会自动执行）并刷新浏览器缓存。
- **已知限制**：采集代理不直接访问串口设备（通过 TCP/UDP/串口服务器接入）；趋势图只绘制数值型指标；页面不提供历史数据导出（可直接调用 API 或查后台）。

---

## 13. PCB 测试管理（工单 / 设备状态 / 测试结果 / 控制）

页面地址：<http://<服务器IP>:8000/testing/>，顶部导航可在“传感器监控”和“测试管理”之间切换。页面每 2 秒轮询 `/api/v1/testing/overview/`，包含：

- **工单表**：工单ID、工单编号、工单名称、测试计划文件（可下载）、客户ID、客户名称、创建人、创建日期、状态、下发设备。
- **设备状态表**：设备标识、位置、机柜号、IP、平台、站号、在线状态、运行状态、内存温度、环温温度、内存在位状态、当前测试项、流程 / 当前工单。
- **测试结果表**：结果ID、工单ID、工单、设备、单元、内存条编号、序列号、测试项、结果、测试时间、说明 / 详情。
- **基础资料**：客户表（客户ID / 客户名称等）、用户表（用户ID / 名称 / 手机号 / 邮箱 / 权限；密码加密保存且不在页面/接口回显），以及新增客户、新增用户、新增工单（含测试计划文件上传）表单。
- **测试控制**：选择测试设备与工单后执行“下发工单”“上内存确认”“开始”“中止”。

### 13.1 数据模型

| 模型 | 位置 | 主要字段 |
| --- | --- | --- |
| 客户 `Customer` | `apps.customers`（已有） | `id`、`name`；保留 `code`（页面只要求名称，留空自动生成 `CUST-YYYYMMDD-XXXX`）、联系人、电话、邮箱等 |
| 用户 `User` | `apps.accounts`（已有） | `id`、`username`（页面显示为“名称”）、`password`（Django 加密哈希，不回显）、`phone`、`email`、`role`（`admin` 管理员 / `tester` 测试员） |
| 工单 `WorkOrder` | `apps.workorders`（已扩展） | `id`、`code`（留空自动生成 `WO-YYYYMMDD-XXXX`）、`name`、`plan_file`、`customer`、`creator`、`created_at`；新增 `status`、`dispatched_device`、`dispatched_at`、`started_at`、`finished_at` |
| 设备状态 `TestDevice` | `apps.pcbtest` | `device_key`、`position`、`cabinet_no`、`ip`、`platform`、`station_no`、`run_status`、`dimm_temperature`、`chamber_temperature`、`dimm_present`、`current_item`、`cells`、`last_seen`、`work_order`、`process_status`、`memory_confirmed` |
| 测试结果 `TestResult` | `apps.pcbtest` | `work_order`、`device`、`cell_no`、`dimm_no`、`serial_number`、`status`、`test_item`、`metrics`、`message`、`recorded_at`、`uploaded_at` |
| 控制指令 `ControlCommand` | `apps.pcbtest` | `device`、`work_order`、`action`、`status`、`payload`、`message`、`delivered_at`、`acked_at`、`created_at` |

工单状态：`draft` 待下发 → `dispatched` 已下发 → `memory_confirmed` 内存已确认 → `running` 测试中，可进入 `aborted` 已中止/`completed` 已完成（`completed` 预留给后续结果汇总流程）。设备在线判定复用 `PCB_DEVICE_OFFLINE_SECONDS`（默认 15 秒）。

### 13.2 设备状态上报：`POST /api/v1/testing/device-status/`

请求头：`Content-Type: application/json`，`X-Ingest-Token: <PCB_INGEST_TOKEN>`（或 `Authorization: Bearer <token>`）。

```json
{
  "device_id": "SIM-TESTER-01",
  "pos": "SZ",
  "cabinet_no": "WH-01",
  "ip": "192.168.1.50",
  "platform": "PCB-A",
  "no": 123,
  "cells": [
    {
      "cellNo": 0,
      "st": "running",
      "dimmtemp": [45.2, 46.1],
      "chambertemp": [25.0, 25.4],
      "dimmPreset": [1, 1, 0, 1],
      "testingItem": "MARCH-C"
    },
    {
      "cellNo": 1,
      "st": "idle",
      "dimmtemp": [40.5],
      "chambertemp": [24.8],
      "dimmPreset": [1, 0],
      "testingItem": ""
    }
  ]
}
```

字段映射：

| 协议字段 | 页面/模型字段 | 说明 |
| --- | --- | --- |
| `device_id` | `device_key` 设备标识 | 可省略；省略时自动生成 `{pos}-{no}`（空白替换为 `-`），例如 `SZ-123`；建议显式传入 |
| `pos` | 位置 `position` | 字符串或字符串数组（数组按 ` / ` 拼接）；别名 `position` / `location` |
| `cabinet_no` | 机柜号 `cabinet_no` | 别名 `cabinet` / `cabinetNo` / `rack` |
| `ip` | IP `ip` | 省略时使用请求来源 IP |
| `platform` | 平台 `platform` | — |
| `no` | 站号 `station_no` | 别名 `station_no` / `stationNo` / `station` |
| `cells` | 单元状态 `cells` + 汇总字段 | 最多 64 个单元；每个单元字段见下表 |

单元 `cells[]` 字段：

| 字段 | 别名 | 说明 |
| --- | --- | --- |
| `cellNo` | `cell_no` / `no` | 单元编号 |
| `st` | `status` / `state` | `die` / `idle` / `running`；顶层 `run_status` 缺省时按“任一 running → running，否则任一 idle → idle，否则 die”汇总 |
| `dimmtemp` | `dimm_temp` / `dimmTemp` | 内存温度数组（数字或 null） |
| `chambertemp` | `chamber_temp` / `chamberTemp` | 环温温度数组 |
| `dimmPreset` | `dimm_preset` / `dimmPresence` | 内存在位数组（非零/true 记为在位；页面统计如 `Cell 0: 3/4 在位`） |
| `testingItem` | `testing_item` / `currentItem` | 当前测试项；多个单元去重后用 ` / ` 拼接为页面“当前测试项” |

- 每次上报刷新 `last_seen`，设备不存在时自动注册。
- 页面表格显示 `内存温度` 形如 `Cell 0: 45.2 / 46.1 °C；Cell 1: 40.5 °C`，`环温温度` 同理；`run_status` 的页面中文：`running=运行中`、`idle=空闲`、`die=已停止`。
- 响应示例：`{"ok": true, "created": true, "device": {...序列化状态...}, "server_time": "..."}`。
- 校验失败返回 400 `{"detail": "..."}`；令牌错误 401。

### 13.3 控制：`POST /api/v1/testing/control/`

页面按钮与测试机台控制共用同一个接口。请求体：

```json
{"action": "dispatch", "device_id": "SIM-TESTER-01", "work_order_id": 1}
```

| `action` | 必填参数 | 状态变化与约束 |
| --- | --- | --- |
| `dispatch` 下发工单 | `device_id`、`work_order_id` | 设备当前没有未完成工单、工单不在其它设备执行中；将设备绑定工单，`process_status=dispatched`、`memory_confirmed=false`，工单 `status=dispatched`，重置开始/结束时间 |
| `confirm_memory` 上内存确认 | `device_id` | 需要已下发且尚未开始/中止；设置 `memory_confirmed=true`、`process_status=memory_confirmed`、工单 `status=memory_confirmed` |
| `start` 开始 | `device_id` | 需要已下发且已完成“上内存确认”；设置 `process_status=running`、工单 `status=running` 并记录 `started_at` |
| `abort` 中止 | `device_id` | 需要设备当前处于已下发/内存已确认/测试中；设置 `process_status=aborted`、`memory_confirmed=false`，工单 `status=aborted` 并记录 `finished_at`；中止后可重新下发同一工单 |

- 每次动作都会生成一条 `ControlCommand`（`action`、`payload`、`status=pending`），成功响应：`{"ok": true, "message": "...", "device": {...}, "work_order": {...}, "command": {...}}`；不满足顺序或参数错误返回 400/404 `{"detail": "..."}`。
- **测试机台轮询指令**（令牌鉴权）：
  - `GET /api/v1/testing/devices/<device_key>/control/`：返回设备状态及所有 `pending` 指令（首次返回时记录 `delivered_at`），指令在回执前会持续返回。
  - `POST /api/v1/testing/devices/<device_key>/control/ack/`：请求体 `{"command_id": 1, "status": "acked", "message": "已执行"}`，`status` 为 `acked` 或 `failed`。

### 13.4 测试结果上传：`POST /api/v1/testing/results/`

请求头同样需要令牌。按内存条上传，`work_order_id` 必填；设备标识建议同时传入（不存在时自动创建最小设备记录）：

```bash
curl -X POST http://192.168.1.10:8000/api/v1/testing/results/ \
  -H "Content-Type: application/json" \
  -H "X-Ingest-Token: pcb-local-dev-token-2026" \
  -d '{
    "work_order_id": 1,
    "device_id": "SIM-TESTER-01",
    "results": [
      {"cell_no": 0, "dimm_no": "C0-DIMM0", "serial_number": "SN001", "status": "pass", "test_item": "MARCH-C", "metrics": {"errors": 0}},
      {"cell_no": 0, "dimm_no": "C0-DIMM1", "serial_number": "SN002", "status": "fail", "test_item": "MARCH-C", "message": "bit error"}
    ]
  }'
```

- 每条结果必须包含 `dimm_no`（内存条编号/槽位，别名 `dimmNo`/`dimm`/`slot`/`dimm_slot`）或 `serial_number`（别名 `serial`/`sn`/`serialNumber`）之一。
- `status`/`result` 支持 `pass`、`fail`、`error`、`skipped`、`running`，以及 `passed/ok/success/通过/成功/合格`、`failed/ng/失败/不通过`、`异常/错误`、`跳过` 等别名；缺省为 `running`。
- 可选字段：`cell_no`/`cellNo`/`cell`、`test_item`/`testingItem`/`item`、`recorded_at`/`timestamp`/`time`（ISO 8601）、`metrics`/`detail`/`details`（JSON 对象，≤32 KB）、`message`/`remark`/`note`。
- 也支持省略 `results` 数组，直接在顶层传单条结果（`dimm_no`、`serial_number`、`status` 等）。
- 单次最多 500 条；成功返回 201：`{"ok": true, "work_order_id": 1, "count": 2, "created": [...], "server_time": "..."}`；校验失败 400，工单不存在 404，令牌错误 401。
- 公开只读查询：`GET /api/v1/testing/results/?work_order_id=1&device_id=SIM-TESTER-01&limit=100`（`limit` 1-500）；`/api/v1/testing/results/ingest/` 为 POST 上传的别名。

### 13.5 基础资料与概览接口（页面使用，局域网公开）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/v1/testing/overview/` | 页面轮询总览：`workorders`、`devices`、`results`（最近 100 条）、`customers`、`users`（不含密码）、`commands`（最近 20 条）、`summary`、`server_time` |
| `GET/POST /api/v1/testing/customers/` | 客户列表 / 新增客户：`{"name": "华为", "contact_person": "...", "phone": "...", "email": "..."}`；`code` 可省略自动生成 |
| `GET/POST /api/v1/testing/users/` | 用户列表 / 新增用户：`{"name": "tester1", "password": "secret", "phone": "...", "email": "...", "role": "tester"}`；`name` 映射到 `username`；返回不包含密码 |
| `PATCH /api/v1/testing/users/<id>/` | 修改用户名称、手机号、邮箱、权限、启用状态，传 `password` 时重设密码 |
| `GET/POST /api/v1/testing/workorders/` | 工单列表 / 新增工单（JSON 或 multipart 表单）：`name`、`customer_id`、可选 `creator_id`（不传时取当前登录用户或默认管理员）、可选 `code`、`plan_file`（PDF/Excel/Word，≤20 MB）；plan 文件校验失败返回 400 |
| `GET /api/v1/testing/workorders/<id>/plan/` | 下载工单测试计划文件 |

> 测试管理页面与上述管理/控制接口沿用“可信局域网无需登录”的访问方式，便于车间看板直接操作；`device-status`、`results` 的 POST、设备控制轮询/回执需要 `PCB_INGEST_TOKEN`。不要把 8000 端口直接暴露到公网；如需外网访问请在前方加带认证的反向代理。

### 13.6 测试机台模拟器（`agent/pcb_tester_sim.py`）

仅使用 Python 3 标准库，可在 Linux 采集机或任意测试电脑运行：

```bash
python3 agent/pcb_tester_sim.py \
  --backend-url http://192.168.1.10:8000 \
  --token pcb-local-dev-token-2026 \
  --device-id SIM-TESTER-01 \
  --pos SZ --cabinet-no WH-01 --platform SIM-PCB --no 123
```

模拟器行为：每 `--interval`（默认 2 秒）上报一次状态；轮询控制指令并自动回执；收到 `dispatch` 记录工单，`confirm_memory` 将内存在位设为在位，`start` 将单元状态设为 `running` 并在 `--result-delay`（默认 4 秒）后按内存条上传一批测试结果（默认全部 `pass`，可用 `--fail-dimm 1-1` 模拟某条失败），`abort` 恢复空闲并停止测试。支持的常用环境变量：`PCB_BACKEND_URL`、`PCB_INGEST_TOKEN`、`PCB_TEST_DEVICE_ID`、`PCB_TEST_POS`、`PCB_TEST_CABINET_NO`、`PCB_TEST_PLATFORM`、`PCB_TEST_STATION_NO`、`PCB_TEST_IP`、`PCB_TEST_INTERVAL`、`PCB_TEST_RESULT_DELAY`、`PCB_SIM_FAIL_DIMM`，查看全部参数：`python3 agent/pcb_tester_sim.py --help`。
