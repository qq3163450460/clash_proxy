# Mihomo Proxy Pool API

基于 [Mihomo](https://github.com/MetaCubeX/mihomo) 的代理池管理 API 服务。

提供 HTTP RESTful 接口，支持动态管理订阅、随机/顺序/固定切换节点、查询节点状态等功能。适用于自动化测试、接口调用、负载均衡等场景。

## 功能特性

- 🔄 **自动启动**：启动 FastAPI 时自动检测并启动 Mihomo，无需手动操作
- 📡 **动态订阅**：通过 API 实时添加订阅，自动热加载，无需重启
- 🎲 **智能切换**：支持随机、顺序轮询、固定节点三种切换模式
- 🛡️ **容错设计**：配置文件损坏自动修复，端口冲突自动避让
- 📖 **完整文档**：集成 Swagger UI，开箱即用的 API 文档

## 项目结构

```
clash_proxy/
├── config.py                  # 全局配置（端口、路径、密钥）
├── main.py                    # FastAPI 主入口（8 个 REST 接口）
├── t.py                       # 独立测试脚本
├── tools/
│   ├── mihomo_manager.py      # MihomoManager：API 控制器、节点管理
│   └── mihomo_process.py      # MihomoProcess：进程启停、配置自检
├── kernels/
│   └── win/
│       └── mihomo.exe         # Mihomo 二进制（Windows amd64）
└── mihomo/
    ├── config.yaml            # 运行时配置（自动生成/修复）
    ├── providers/             # 订阅数据缓存目录
    └── cache.db               # Mihomo 内部缓存
```

## 环境要求

| 依赖 | 版本 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 运行环境 |
| fastapi | ≥ 0.135 | Web 框架 |
| uvicorn | ≥ 0.41 | ASGI 服务器 |
| requests | ≥ 2.32 | HTTP 客户端 |
| pydantic | ≥ 2.12 | 数据校验 |
| pyyaml | ≥ 6.0 | YAML 解析 |

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
# 或手动安装
pip install fastapi uvicorn requests pydantic pyyaml
```

### 2. 修改配置

编辑 `config.py`，根据你的环境修改以下参数：

```python
# Mihomo API 地址（Mihomo 启动后自动检测可用端口）
MIHOMO_API = "http://127.0.0.1:9090"

# Mihomo API Secret（与 config.yaml 中的 secret 保持一致）
MIHOMO_SECRET = "123456"

# Mihomo 本地混合代理端口
MIHOMO_PROXY_PORT = 12457

# 控制代理组名称
CONTROL_GROUP = "PROXY"

# Mihomo 二进制路径
MIHOMO_BIN_PATH = r"D:\path\to\mihomo.exe"

# Mihomo 工作目录（config.yaml 和 providers/ 所在目录）
MIHOMO_WORK_DIR = r"D:\path\to\mihomo"
```

### 3. 启动服务

**方式一：直接运行**

```bash
python main.py
```

**方式二：使用 uvicorn（推荐，支持热重载）**

```bash
# 开发模式（文件变更自动重启）
uvicorn main:app --reload --host 0.0.0.0 --port 8000

# 生产模式
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

> `main:app` 含义：`main` 是模块名（main.py），`app` 是 FastAPI 实例名。

服务启动后自动输出：

```
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
[INFO] 检测到 API 端口: 9090
[INFO] 无订阅，跳过 Mihomo 启动（添加订阅后会自动启动）
```

> **注意**：首次运行没有订阅时，Mihomo 不会启动。调用添加订阅接口后会自动启动。

### 4. 访问文档

启动后打开 Swagger UI：

```
http://localhost:8000/docs
```

## API 接口

### 代理切换

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/proxies/all` | GET | 获取全部在线节点列表 |
| `/api/proxies/random` | GET | 随机切换一个在线节点 |
| `/api/proxies/next` | GET | 顺序轮询切换节点 |
| `/api/proxies/fixed?name=xxx` | GET | 固定切换到指定节点 |
| `/api/proxies/current` | GET | 查询当前使用的节点 |

### 代理信息

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/proxy/info` | GET | 返回本地代理地址（供 requests/curl 使用） |
| `/api/health` | GET | 健康检查，返回 Mihomo 版本信息 |

### 订阅管理

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/subscriptions/add` | POST | 添加订阅并热加载 |

#### 添加订阅示例

```bash
curl -X POST "http://127.0.0.1:8000/api/subscriptions/add" \
  -G --data-urlencode "name=sub1" \
  --data-urlencode "url=https://your-subscription-link"
```

响应：
```json
{
  "success": true,
  "name": "sub1",
  "url": "https://your-subscription-link",
  "total_proxies": 71
}
```

## 使用示例

### Python requests 代理请求

```python
import requests

# 获取代理地址
proxy_info = requests.get("http://127.0.0.1:8000/api/proxy/info").json()
proxies = {
    "http": proxy_info["http"],
    "https": proxy_info["https"],
}

# 通过代理请求
resp = requests.get("https://api.ipify.org?format=json", proxies=proxies)
print(resp.json())
```

### 随机切换节点

```python
import requests

# 随机选一个节点
resp = requests.get("http://127.0.0.1:8000/api/proxies/random")
node = resp.json()
print(f"切换到: {node['name']} ({node['type']})")
```

### 顺序轮询（负载均衡）

```python
import requests

# 每次请求切换到下一个节点
for i in range(5):
    resp = requests.get("http://127.0.0.1:8000/api/proxies/next")
    print(f"{i+1}: {resp.json()['name'][:30]}")
```

## 运行流程说明

```
启动 python main.py
    │
    ▼
FastAPI 启动（端口 8000）
    │
    ├─ 检测 config.yaml 是否存在
    │   ├─ 存在 → 校验完整性（端口/密钥/代理组）
    │   └─ 不存在 → 自动生成默认配置
    │
    ├─ 检测是否有订阅
    │   ├─ 有订阅 → 检测 Mihomo 是否运行
    │   │            ├─ 运行中 → 跳过
    │   │            └─ 未运行 → 启动 Mihomo
    │   └─ 无订阅 → 跳过（等待添加订阅）
    │
    ▼
API 就绪，监听 8000 端口

添加订阅时：
    写入 config.yaml（更新 proxy-providers）
    → 热加载到 Mihomo（PUT /configs）
    → 同步写回 config.yaml（持久化）
    → 返回节点数量
```

## 注意事项

1. **Clash Verge 冲突**：如果同时运行 Clash Verge 桌面客户端，它会占用端口 7890 和 9090。本项目会自动检测端口冲突并切换到备用端口（如 19090）。

2. **配置文件保护**：`mihomo/config.yaml` 由服务自动管理，手动编辑后可能被覆盖。建议通过 API 管理订阅。

3. **关闭服务**：Ctrl+C 停止 FastAPI 时会自动关闭关联的 Mihomo 进程。

## 许可证

MIT License
