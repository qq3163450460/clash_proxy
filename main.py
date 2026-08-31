import threading
from typing import Any, Optional
from urllib.parse import quote

import requests
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from config import MIHOMO_API, MIHOMO_SECRET, MIHOMO_PROXY_PORT, CONTROL_GROUP, MIHOMO_BIN_PATH, MIHOMO_WORK_DIR
from tools.mihomo_manager import MihomoManager
from tools.mihomo_process import MihomoProcess


# ============================================================
# FastAPI
# ============================================================

app = FastAPI(
    title="Mihomo Proxy Pool API",
    description="""
基于 [Mihomo](https://github.com/MetaCubeX/mihomo) 的代理池管理接口。

## 功能说明

- **节点管理**：获取所有节点、随机/顺序/固定切换代理
- **订阅管理**：动态添加订阅并热加载，无需重启 Mihomo
- **状态查询**：查看当前使用的节点、代理地址、健康状态

### 环境配置

| 变量 | 值 | 说明 |
|------|----|------|
| MIHOMO_API | `http://127.0.0.1:9090` | Mihomo REST API 地址 |
| MIHOMO_SECRET | `123456` | API 认证密钥 |
| MIHOMO_PROXY_PORT | `12457` | 本地混合代理端口（HTTP/HTTPS/SOCKS） |
| CONTROL_GROUP | `PROXY` | 用于手动切换的 select 代理组 |

### 代理组结构

```
┌─────────────────────────────────┐
│  PROXY  (select) ← 你的请求走这里  │
│  ├── use: sub1, sub3, sub4      │
│  └── proxies: AUTO               │
│         ↑                        │
│  AUTO  (url-test) 自动测速选最优    │
└─────────────────────────────────┘
```

- `PROXY` 是手动切换入口，所有外部请求通过它出站
- `AUTO` 是自动测速组，也可被 `PROXY` 引用
- 新添加的订阅会自动加入 `PROXY` 的 `use` 列表

## 使用方式

启动服务：
```bash
python main.py
```

访问 Swagger 文档：http://localhost:8000/docs
    """,
    version="1.0.0",
)


# ============================================================
# Pydantic 返回模型
# ============================================================

class ProxyInfo(BaseModel):
    """单个节点信息"""
    provider: str = ""          #: 所属订阅（provider 名称）
    name: str                   #: 节点名称
    type: str = ""              #: 协议类型（VLESS / Hysteria2 / ...）
    alive: bool = False         #: 是否在线
    delay: int = 0              #: 最近一次测速延迟（ms），0 表示未测过


class SelectResult(BaseModel):
    """切换操作返回结果"""
    success: bool               #: 是否成功
    mode: str                   #: 切换模式（random / next / fixed）
    provider: str = ""          #: 所属订阅
    name: str                   #: 节点名称
    type: str = ""              #: 协议类型
    alive: bool                 #: 是否在线
    delay: int = 0              #: 测速延迟
    proxy_url: str              #: 本地代理地址（供 requests / curl 使用）


class CurrentProxy(BaseModel):
    """当前代理组状态"""
    group: str                  #: 代理组名称
    name: str                   #: 当前选中的节点
    type: str                   #: 节点类型
    alive: bool                 #: 是否在线
    proxy_url: str              #: 本地代理地址


class ProxyEndpoint(BaseModel):
    """本地代理地址"""
    http: str                   #: HTTP 代理地址
    https: str                  #: HTTPS 代理地址


# ============================================================
# 创建 MihomoManager
# ============================================================

mihomo = MihomoManager(
    api_url=MIHOMO_API,
    secret=MIHOMO_SECRET,
    proxy_port=MIHOMO_PROXY_PORT,
    control_group=CONTROL_GROUP,
    config_path="mihomo/config.yaml",
)

# 进程管理器（自动启动/关闭 Mihomo）
_mihomo_process = MihomoProcess(
    mihomo_path=MIHOMO_BIN_PATH,
    work_dir=MIHOMO_WORK_DIR,
    secret=MIHOMO_SECRET,
    proxy_port=MIHOMO_PROXY_PORT,
)
# 启动时检测可用 API 端口
import socket as _sock
for _p in range(9090, 19999):
    _s = _sock.socket()
    if _s.connect_ex(('127.0.0.1', _p)) != 0:
        _mihomo_process.api_port = _p
        _s.close()
        break
    _s.close()
print(f"[INFO] 检测到 API 端口: {_mihomo_process.api_port}")


@app.on_event("startup")
def _start_mihomo():
    """FastAPI 启动时检测是否有订阅，有则启动 Mihomo 和自动轮换代理。"""
    import yaml
    from pathlib import Path
    import requests
    import subprocess as _sp
    import threading as _th

    # 1. 启动自动轮换代理（监听 12457，每次连接切换节点后转发到 mihomo 12458）
    auto_proxy_path = str(Path(__file__).parent / "auto_proxy.py")
    _auto_proxy_proc = _sp.Popen(
        ["python", auto_proxy_path],
        stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
    )
    print(f"[INFO] 自动轮换代理已启动 PID={_auto_proxy_proc.pid}")

    # 2. 检查是否有订阅
    try:
        with open("mihomo/config.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        providers = cfg.get("proxy-providers", {})
    except Exception:
        providers = {}

    if not providers:
        print("[INFO] 无订阅，跳过 Mihomo 启动（添加订阅后会自动启动）")
        return

    try:
        requests.get(
            f"http://127.0.0.1:{_mihomo_process.api_port}/version",
            headers={"Authorization": f"Bearer {MIHOMO_SECRET}"},
            timeout=2
        )
        print("[INFO] Mihomo 已在运行，跳过启动")
    except Exception:
        print("[INFO] Mihomo 未运行，正在启动...")
        _mihomo_process.start("mihomo/config.yaml")
        # 同步更新 manager 的 API 地址（start 可能改了端口）
        mihomo.api_url = f"http://127.0.0.1:{_mihomo_process.api_port}"
        mihomo.headers = {"Authorization": f"Bearer {MIHOMO_SECRET}"}


@app.on_event("shutdown")
def _stop_mihomo():
    """FastAPI 关闭时自动停止 Mihomo 和自动轮换代理。"""
    print("[INFO] 正在关闭自动轮换代理...")
    try:
        _auto_proxy_proc.terminate()
        _auto_proxy_proc.wait(timeout=3)
    except Exception:
        try:
            _auto_proxy_proc.kill()
        except Exception:
            pass
    print("[INFO] 正在关闭 Mihomo...")
    _mihomo_process.stop()
    print("[INFO] 全部已关闭")


# ============================================================
# 异常转换
# ============================================================

def _get_actual_api_port() -> int:
    """动态检测 mihomo 实际监听的 API 端口。"""
    import yaml
    from pathlib import Path
    cfg_path = Path('mihomo/config.yaml')
    if cfg_path.exists():
        try:
            cfg = yaml.safe_load(cfg_path.read_text(encoding='utf-8'))
            host_port = cfg.get('external-controller', '127.0.0.1:9090')
            return int(str(host_port).rsplit(':', 1)[-1])
        except Exception:
            pass
    return _mihomo_process.api_port

def _check_mihomo_ready() -> None:
    """检查 Mihomo 是否运行且有订阅，否则抛出 400。"""
    import requests
    api_port = _get_actual_api_port()
    try:
        r = requests.get(
            f'http://127.0.0.1:{api_port}/version',
            headers={'Authorization': f'Bearer {MIHOMO_SECRET}'},
            timeout=2
        )
        if not r.ok:
            raise RuntimeError('Mihomo 未响应')
    except Exception:
        raise HTTPException(status_code=400, detail='请先添加订阅后再使用代理接口')

    # 检查是否有 provider
    try:
        r2 = requests.get(
            f'http://127.0.0.1:{api_port}/providers/proxies',
            headers={'Authorization': f'Bearer {MIHOMO_SECRET}'},
            timeout=2,
        )
        providers = r2.json().get('providers', {})
        real_providers = [k for k in providers if k not in ('PROXY', 'default')]
        if not real_providers:
            raise HTTPException(status_code=400, detail='请先添加订阅后再使用代理接口')
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail='请先添加订阅后再使用代理接口')


def handle_error(e: Exception):
    raise HTTPException(status_code=500, detail=str(e))

# ============================================================
# 7. 添加订阅
# ============================================================

@app.post(
    "/api/subscriptions/add",
    summary="添加订阅",
    description="动态添加一个新订阅（provider），自动将其加入 PROXY 代理组的 use 列表并热加载，无需重启 Mihomo。配置文件会同步写回 mihomo/config.yaml，重启后依然生效。",
)
def add_subscription(
    name: str = Query(
        ...,
        min_length=1,
        max_length=32,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="订阅名称，仅允许字母/数字/下划线/短横线，如 sub2、backup",
        examples=["sub2", "backup"],
    ),
    url: str = Query(
        ...,
        description="订阅链接（Clash / V2Ray 通用格式）",
        examples=["https://example.com/sub?token=xxx"],
    ),
    interval: int = Query(
        3600,
        ge=60,
        le=86400,
        description="自动更新间隔（秒），默认 3600",
    ),
    health_check_interval: int = Query(
        300,
        ge=30,
        le=3600,
        description="节点测速间隔（秒），默认 300",
    ),
):
    """
    POST /api/subscriptions/add?name=sub2&url=https://...&interval=3600

    动态添加订阅并热加载。

    - 名称重复返回 400
    - 添加后该订阅的所有节点立即对 PROXY 组可用
    - 配置文件自动同步，重启后可恢复
    """
    try:
        result = mihomo.add_subscription(
            name=name,
            url=url,
            interval=interval,
            health_check_interval=health_check_interval,
        )
        # 如果 Mihomo 未运行且有订阅，自动启动
        if _mihomo_process.process is None:
            try:
                import requests as _req
                _req.get(MIHOMO_API, timeout=2)
            except Exception:
                print("[INFO] 检测到新订阅，正在启动 Mihomo...")
                _mihomo_process.start("mihomo/config.yaml")
        return {"success": True, **result}
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================
# 1. 获取全部可用节点
# ============================================================

@app.get(
    "/api/proxies/all",
    response_model=list[ProxyInfo],
    summary="获取全部可用节点",
    description="从所有订阅中聚合节点，按名称去重，仅返回在线节点。同名节点保留第一个 provider 的数据。",
)
def get_all_proxies():
    _check_mihomo_ready()
    """
    GET /api/proxies/all

    返回全部在线节点列表（按名称去重）。

    示例：
        GET /api/proxies/all

    返回：
        [
            {
                "provider": "sub1",
                "name": "🇯🇵日本东京09-0.1倍 | 高速专线推荐",
                "type": "Vless",
                "alive": true,
                "delay": 42
            }
        ]
    """
    try:
        nodes = mihomo.get_all_nodes(alive_only=True)
        return [
            {
                "provider": node["provider"],
                "name": node["name"],
                "type": node["type"],
                "alive": node["alive"],
                "delay": node["delay"],
            }
            for node in nodes
        ]
    except Exception as e:
        handle_error(e)


# ============================================================
# 2. 随机获取节点
# ============================================================

@app.get(
    "/api/proxies/random",
    response_model=SelectResult,
    summary="随机切换节点",
    description="从在线节点中随机选取一个，切换到 CONTROL_GROUP（PROXY）。",
)
def random_proxy():
    _check_mihomo_ready()
    """
    GET /api/proxies/random

    随机选择一个在线节点并切换。

    示例：
        GET /api/proxies/random

    返回：
        {
            "success": true,
            "mode": "random",
            "provider": "sub1",
            "name": "🇹🇼台湾2 | 避免晚高峰使用",
            "type": "Hysteria2",
            "alive": true,
            "delay": 88,
            "proxy_url": "http://127.0.0.1:12457"
        }
    """
    try:
        node = mihomo.random_node()
        return {
            "success": True,
            "mode": "random",
            "provider": node["provider"],
            "name": node["name"],
            "type": node["type"],
            "alive": node["alive"],
            "delay": node["delay"],
            "proxy_url": f"http://127.0.0.1:{MIHOMO_PROXY_PORT}",
        }
    except Exception as e:
        handle_error(e)


# ============================================================
# 3. 顺序获取节点
# ============================================================

@app.get(
    "/api/proxies/next",
    response_model=SelectResult,
    summary="顺序轮询节点",
    description="按顺序依次切换节点，每次请求轮到下一个。适用于负载均衡场景。",
)
def next_proxy():
    _check_mihomo_ready()
    """
    GET /api/proxies/next

    顺序轮询切换节点，每请求一次切换到下一个在线节点。

    示例：
        GET /api/proxies/next
        GET /api/proxies/next   ← 切换到下一个
        GET /api/proxies/next   ← 再下一个
    """
    try:
        node = mihomo.next_node()
        return {
            "success": True,
            "mode": "next",
            "provider": node["provider"],
            "name": node["name"],
            "type": node["type"],
            "alive": node["alive"],
            "delay": node["delay"],
            "proxy_url": f"http://127.0.0.1:{MIHOMO_PROXY_PORT}",
        }
    except Exception as e:
        handle_error(e)


# ============================================================
# 4. 固定节点
# ============================================================

@app.get(
    "/api/proxies/fixed",
    response_model=SelectResult,
    summary="固定切换到指定节点",
    description="按节点名称精确切换到指定节点。",
)
def fixed_proxy(
    name: str = Query(
        ...,
        description="节点完整名称（区分大小写，包含emoji和备注）",
        examples=["🇯🇵日本东京09-0.1倍 | 高速专线推荐"],
    )
):
    """
    GET /api/proxies/fixed?name=🇯🇵日本东京09-0.1倍 | 高速专线推荐

    固定切换到指定节点。

    先通过 GET /api/proxies/all 获取可用节点名称列表。
    """
    try:
        node = mihomo.fixed_node(name)
        return {
            "success": True,
            "mode": "fixed",
            "provider": node["provider"],
            "name": node["name"],
            "type": node["type"],
            "alive": node["alive"],
            "delay": node["delay"],
            "proxy_url": f"http://127.0.0.1:{MIHOMO_PROXY_PORT}",
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


# ============================================================
# 5. 当前节点
# ============================================================

@app.get(
    "/api/proxies/current",
    response_model=CurrentProxy,
    summary="查询当前代理",
    description="查看 CONTROL_GROUP（PROXY）当前正在使用的节点。",
)
def current_proxy():
    _check_mihomo_ready()
    """
    GET /api/proxies/current

    查询当前 PROXY 组使用的节点。
    """
    try:
        current = mihomo.current_node()
        return {
            "group": current["group"],
            "name": current["name"],
            "type": current["type"],
            "alive": current["alive"],
            "proxy_url": f"http://127.0.0.1:{MIHOMO_PROXY_PORT}",
        }
    except Exception as e:
        handle_error(e)


# ============================================================
# 6. 代理地址
# ============================================================

@app.get(
    "/api/proxy/info",
    response_model=ProxyEndpoint,
    summary="获取代理地址",
    description="返回本地代理地址，可直接用于 requests、curl 等工具的 proxy 参数。",
)
def proxy_info():
    _check_mihomo_ready()
    """
    GET /api/proxy/info

    返回本地代理地址。

    示例（Python）：
        import requests
        r = requests.get("https://example.com", proxies={"http":"http://127.0.0.1:12457","https":"http://127.0.0.1:12457"})

    示例（curl）：
        curl -x http://127.0.0.1:12457 https://example.com
    """
    return mihomo.proxy_endpoint()



# ============================================================
# 8. 健康检查
# ============================================================

@app.get(
    "/api/health",
    summary="健康检查",
    description="检查 Mihomo API 是否可连通，并返回版本信息。",
)
def health():
    """
    GET /api/health

    检查 Mihomo 是否正常运行。

    返回：
        {"success": true, "mihomo": {"version": "v1.19.30", "meta": true}}
    """
    try:
        data = mihomo.get("/version")
        return {"success": True, "mihomo": data}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# 启动方式
# ============================================================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
