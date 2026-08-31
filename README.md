# Clash Proxy Pool

基于 Mihomo (Clash Meta) 内核的代理池管理工具，支持自动轮换代理节点。

## 功能

- **自动轮换代理**：配置 `http://127.0.0.1:12457`，每次请求自动切换到下一个节点
- **动态订阅管理**：通过 API 添加/更新订阅，热加载无需重启
- **节点测速**：URLTest 自动测速，按延迟排序
- **端口自适应**：自动检测端口冲突并切换到备用端口

## 快速开始

```bash
cd D:/myproject/clash_proxy
python main.py
```

启动后：
- FastAPI 管理接口：http://127.0.0.1:8000
- Swagger UI：http://127.0.0.1:8000/docs
- 自动轮换代理：`http://127.0.0.1:12457`（配置到此端口即可自动轮询节点）

## 端口说明

| 端口 | 用途 |
|------|------|
| 8000 | FastAPI 管理接口 |
| 9090 | Mihomo REST API |
| **12457** | 自动轮换代理（客户端用这个） |
| 12458 | Mihomo 内部混合代理端口 |

## 一键测试

```bash
# 拉取订阅 → 启内核 → 测速 → 输出结果 → 关内核
python fetch_test.py
```

## 客户端使用

配置代理为 `http://127.0.0.1:12457`，每次请求自动切换到下一个节点：

```bash
# curl 示例
curl -x http://127.0.0.1:12457 https://httpbin.org/ip
curl -x http://127.0.0.1:12457 https://httpbin.org/ip   # 自动换下一个节点
curl -x http://127.0.0.1:12457 https://httpbin.org/ip   # 再换下一个
```

```python
# Python requests 示例
import requests
proxies = {"http": "http://127.0.0.1:12457", "https": "http://127.0.0.1:12457"}
requests.get("https://httpbin.org/ip", proxies=proxies)   # 自动轮换
requests.get("https://httpbin.org/ip", proxies=proxies)   # 自动换下一个
```

---

## API 接口与测试

所有接口通过 Swagger UI 查看：http://127.0.0.1:8000/docs

### 1. 健康检查

```bash
curl http://127.0.0.1:8000/api/health
```

```json
{"success": true, "mihomo": {"meta": true, "version": "v1.19.30"}}
```

### 2. 随机切换节点

```bash
curl http://127.0.0.1:8000/api/proxies/random
```

```json
{
  "success": true,
  "mode": "random",
  "provider": "t",
  "name": "🇺🇸美国圣何塞04-0.1倍 | 电信联通推荐",
  "type": "Vless",
  "alive": true,
  "delay": 2062,
  "proxy_url": "http://127.0.0.1:12458"
}
```

### 3. 顺序轮询节点

```bash
curl http://127.0.0.1:8000/api/proxies/next
```

```json
{
  "success": true,
  "mode": "next",
  "provider": "t",
  "name": "🇯🇵日本东京09-0.1倍 | 高速专线推荐",
  "type": "Vless",
  "alive": true,
  "delay": 393,
  "proxy_url": "http://127.0.0.1:12458"
}
```

连续调用多次，每次返回不同节点：

```bash
curl http://127.0.0.1:8000/api/proxies/next   # 节点1
curl http://127.0.0.1:8000/api/proxies/next   # 节点2
curl http://127.0.0.1:8000/api/proxies/next   # 节点3
```

### 4. 查看当前节点

```bash
curl http://127.0.0.1:8000/api/proxies/current
```

```json
{
  "group": "PROXY",
  "name": "🇯🇵日本东京09-0.1倍 | 高速专线推荐",
  "type": "Selector",
  "alive": true,
  "proxy_url": "http://127.0.0.1:12458"
}
```

### 5. 列出所有节点

```bash
curl http://127.0.0.1:8000/api/proxies
```

```json
{
  "total": 71,
  "proxies": [
    {"provider": "t", "name": "🇯🇵日本东京08-0.1倍", "type": "Vless", "alive": true, "delay": 76},
    {"provider": "t", "name": "🇯🇵日本东京09-0.1倍", "type": "Vless", "alive": true, "delay": 157},
    {"provider": "t", "name": "🇸🇬新加坡01", "type": "Vless", "alive": true, "delay": 433},
    ...
  ]
}
```

### 6. 获取代理地址

```bash
curl http://127.0.0.1:8000/api/proxy/info
```

```json
{"http": "http://127.0.0.1:12458", "https": "http://127.0.0.1:12458"}
```

### 7. 添加订阅

```bash
curl -X POST "http://127.0.0.1:8000/api/subscriptions/add?name=sub1&url=https://dash.xn--cp3a08l.com/api/v1/pq/d9b4f838bc1aba3c2851f19cf06a51fe&interval=3600"
```

```json
{"success": true, "name": "sub1", "url": "https://...", "total_proxies": 71}
```

参数：
- `name`：订阅名称（字母/数字/下划线/短横线）
- `url`：订阅链接
- `interval`：自动更新间隔（秒），默认 3600
- `health_check_interval`：测速间隔（秒），默认 300

### 8. 手动刷新

```bash
curl -X POST http://127.0.0.1:8000/api/refresh
```

```json
{"refreshed": true, "alive": 43}
```

---

## 自动轮换代理测试

每次请求自动切换到下一个节点，无需调用任何接口：

```bash
# 方法1: 查看出口 IP 变化
for i in 1 2 3 4 5; do
  echo -n "请求$i: "
  curl -s --max-time 5 -x http://127.0.0.1:12457 https://httpbin.org/ip
  echo ""
done

# 方法2: 同时查看节点切换
for i in 1 2 3 4 5; do
  curl -s --max-time 5 -x http://127.0.0.1:12457 https://httpbin.org/ip -o /dev/null
  node=$(curl -s http://127.0.0.1:8000/api/proxies/current | python -c "import sys,json; print(json.load(sys.stdin)['name'][:25])")
  echo "请求$i → $node"
done
```

输出示例：
```
请求1 → 🇯🇵日本东京09-0.1倍 | 高
请求2 → 🇸🇬新加坡01 | 电信联通推
请求3 → 🇸🇬新加坡02 | 电信联通推
请求4 → 🇯🇵AWS日本01 | 电信移动联
请求5 → 🇯🇵AWS日本02 | 电信移动联
```

---

## 项目结构

```
clash_proxy/
├── main.py              # FastAPI 服务入口（端口 8000）
├── auto_proxy.py        # 自动轮换代理服务器（监听 12457）
├── fetch_test.py        # 一键测试脚本：订阅→启动→测速→关闭
├── config.py            # 集中配置
├── tools/
│   ├── mihomo_manager.py   # Mihomo REST API 管理
│   └── mihomo_process.py   # 进程生命周期管理
├── kernels/
│   ├── win/mihomo.exe      # Windows amd64 v1.19.30
│   └── linux/mihomo        # Linux amd64 v1.19.30
└── mihomo/
    └── config.yaml         # 运行时配置（自动生成）
```

## 注意事项

- 系统已有 Clash Verge 占用 9090/7890，本项目使用备用端口 9090/12457/12458
- 订阅服务端反爬：必须使用 `User-Agent: mihomo/1.19.30` 才能获取真实代理列表
- Mihomo v1.19.30 不支持 `/delay` 端点，测速需等待 URLTest 组自动测速
- 进程退出时会自动关闭 Mihomo 和 auto_proxy 子进程
