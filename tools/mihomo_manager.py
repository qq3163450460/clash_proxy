import random
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote
from config import MIHOMO_API,MIHOMO_BIN_PATH
import requests
import yaml


class MihomoManager:
    """
    Mihomo 控制器。

    注意：
    1. 不负责启动 Mihomo。
    2. 默认假设 Mihomo 已经启动。
    3. 所有切换操作都通过 Mihomo REST API 完成。
    """

    def __init__(
        self,
        api_url: str,
        secret: str,
        proxy_port: int,
        control_group: str = "PROXY",
        config_path: str = "",
    ):
        self.api_url = api_url.rstrip("/")
        self.proxy_port = proxy_port
        self.control_group = control_group
        self.config_path = config_path or ""
        self.secret = secret

        self.session = requests.Session()

        self.headers = {
            "Authorization": f"Bearer {secret}"
        }

        # 顺序取节点时使用
        self._index = 0

        # 保护 index 和切换节点操作
        self._lock = threading.Lock()

        # 缓存当前可用节点
        self._nodes_cache: list[dict[str, Any]] = []

    # ========================================================
    # 基础 HTTP
    # ========================================================

    def get(self, path: str) -> Any:
        url = f"{self.api_url}{path}"
        try:
            response = self.session.get(url, headers=self.headers, timeout=10)
        except requests.RequestException as e:
            raise RuntimeError(f"Mihomo API 请求失败: {e}") from e

        if not response.ok:
            raise RuntimeError(
                f"Mihomo API GET {path} 失败: "
                f"HTTP {response.status_code}, {response.text}"
            )

        try:
            return response.json()
        except ValueError as e:
            raise RuntimeError(
                f"Mihomo 返回的不是 JSON: {response.text[:500]}"
            ) from e

    def put(self, path: str, json_data: dict) -> None:
        url = f"{self.api_url}{path}"
        try:
            response = self.session.put(url, headers=self.headers, json=json_data, timeout=10)
        except requests.RequestException as e:
            raise RuntimeError(f"Mihomo API 请求失败: {e}") from e

        if not response.ok:
            raise RuntimeError(
                f"Mihomo API PUT {path} 失败: "
                f"HTTP {response.status_code}, {response.text}"
            )

    # ========================================================
    # 获取所有节点
    # ========================================================

    def get_all_nodes(self, alive_only: bool = True) -> list[dict]:
        """
        获取 Mihomo 当前所有 Provider 中的节点。

        返回格式：
            [
                {
                    "provider": "sub1",
                    "name": "美国01",
                    "type": "VLESS",
                    "alive": True,
                    "delay": 120,
                    "node": {...}
                }
            ]
        """
        data = self.get("/providers/proxies")
        result = []
        providers = data.get("providers", {})

        for provider_name, provider_info in providers.items():
            for node in provider_info.get("proxies", []):
                name = node.get("name", "")
                node_type = node.get("type", "")
                alive = bool(node.get("alive", False))

                history = node.get("history") or []
                delay = history[-1].get("delay", 0) if history else 0

                # 过滤掉内置虚拟节点（Direct / Reject / URLTest / Selector 等）
                # 以及 Shadowsocks 占位节点（流量/到期提示等非真实代理）
                _builtin_types = {
                    "Direct", "Reject", "RejectDrop", "Pass", "PassRule",
                    "Compatible", "Selector", "URLTest", "Tunnel",
                    "Shadowsocks",
                }
                if node_type in _builtin_types:
                    continue

                if alive_only and not alive:
                    continue

                result.append({
                    "provider": provider_name,
                    "name": name,
                    "type": node_type,
                    "alive": alive,
                    "delay": delay,
                    "node": node,
                })

        # 同名节点去重，保留第一条
        unique = {}
        for node in result:
            if node["name"] not in unique:
                unique[node["name"]] = node
        result = list(unique.values())

        self._nodes_cache = result
        return result

    # ========================================================
    # 当前代理组
    # ========================================================

    def get_control_group(self) -> dict:
        data = self.get("/proxies")
        proxies = data.get("proxies", {})
        group = proxies.get(self.control_group)
        if group is None:
            raise RuntimeError(f"Mihomo 中不存在代理组: {self.control_group}")
        return group

    # ========================================================
    # 切换节点
    # ========================================================

    def switch_node(self, node_name: str):
        group_name = quote(self.control_group, safe="")
        self.put(f"/proxies/{group_name}", {"name": node_name})

    # ========================================================
    # 随机节点
    # ========================================================

    def random_node(self) -> dict:
        with self._lock:
            nodes = self.get_all_nodes(alive_only=True)
            if not nodes:
                raise RuntimeError("当前没有可用节点")
            node = random.choice(nodes)
            self.switch_node(node["name"])
            return node

    # ========================================================
    # 顺序节点
    # ========================================================

    def next_node(self) -> dict:
        with self._lock:
            nodes = self.get_all_nodes(alive_only=True)
            if not nodes:
                raise RuntimeError("当前没有可用节点")
            self._index %= len(nodes)
            node = nodes[self._index]
            self._index += 1
            self.switch_node(node["name"])
            return node

    # ========================================================
    # 固定节点
    # ========================================================

    def fixed_node(self, node_name: str) -> dict:
        with self._lock:
            nodes = self.get_all_nodes(alive_only=True)
            for node in nodes:
                if node["name"] == node_name:
                    self.switch_node(node["name"])
                    return node
            raise RuntimeError(f"找不到可用节点: {node_name}")

    # ========================================================
    # 当前节点
    # ========================================================

    def current_node(self) -> dict:
        group = self.get_control_group()
        return {
            "group": self.control_group,
            "name": group.get("now", ""),
            "type": group.get("type", ""),
            "alive": group.get("alive", False),
        }

    # ========================================================
    # 代理地址
    # ========================================================

    def proxy_endpoint(self) -> dict:
        address = f"http://127.0.0.1:{self.proxy_port}"
        return {"http": address, "https": address}

    # ========================================================
    # 添加订阅
    # ========================================================

    def add_subscription(
        self,
        name: str,
        url: str,
        interval: int = 3600,
        health_check_interval: int = 300,
    ) -> dict:
        """
        动态添加订阅并热加载到 Mihomo。

        参数：
            name                      订阅名称（作为 provider key，如 sub2）
            url                       订阅链接
            interval                  自动更新间隔（秒）
            health_check_interval     测速间隔（秒）

        返回：
            {"name": "...", "url": "...", "total_proxies": int}

        异常：
            RuntimeError：provider 已存在 / 配置写入失败 / 热加载失败
        """
        if not self.config_path:
            raise RuntimeError("config_path 未设置，无法热加载")

        # 确保配置文件存在
        config_file = Path(self.config_path)
        if not config_file.exists():
            import yaml as _yaml
            config_file.parent.mkdir(parents=True, exist_ok=True)
            cfg = {
                "mixed-port": self.proxy_port,
                "allow-lan": False,
                "external-controller": "127.0.0.1:9090",
                "secret": self.secret,
                "proxy-providers": {},
                "proxy-groups": [
                    {"name": "AUTO", "type": "url-test", "proxies": ["DIRECT"], "url": "https://www.gstatic.com/generate_204", "interval": 300},
                    {"name": "PROXY", "type": "select", "proxies": ["AUTO"]},
                ],
                "rules": ["MATCH,PROXY"],
            }
            with open(config_file, "w", encoding="utf-8") as _f:
                _yaml.safe_dump(cfg, _f, allow_unicode=True, sort_keys=False)
            print(f"[INFO] 已生成默认配置: {config_file}")
        else:
            with open(config_file, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}

        providers = cfg.setdefault("proxy-providers", {})

        # 防止重复添加
        if name in providers:
            raise RuntimeError(f"订阅已存在: {name}")

        providers[name] = {
            "type": "http",
            "url": url,
            "path": f"./providers/{name}.yaml",
            "interval": interval,
            "health-check": {
                "enable": True,
                "interval": health_check_interval,
                "url": "https://www.gstatic.com/generate_204",
            },
        }

        # 将新订阅加入所有代理组（通过 use 字段加载节点）
        for group in cfg.get("proxy-groups", []):
            if group.get("type") == "url-test":
                # url-test 组：通过 use 加载 provider 节点
                group.setdefault("use", [])
                if name not in group["use"]:
                    group["use"].append(name)
            elif group.get("type") == "select":
                # select 组：通过 use 加载 provider 节点
                group.setdefault("use", [])
                if name not in group["use"]:
                    group["use"].append(name)

        # 如果 Mihomo 未运行，先启动它
        _need_start = False
        try:
            self.get("/version")
        except Exception:
            _need_start = True

        # 写入临时文件并热加载（必须位于 mihomo work_dir 内才能被 Mihomo 接受）
        work_dir = Path(self.config_path).parent.resolve()
        tmp = tempfile.mktemp(suffix=".yaml", dir=str(work_dir))
        try:
            if _need_start:
                print("[INFO] Mihomo 未运行，正在启动...")
                import subprocess as _sp
                from pathlib import Path as _Path
                # 检测可用端口
                import socket as _socket
                _api_port = 9090
                for _p in range(9090, 19999):
                    _s = _socket.socket()
                    if _s.connect_ex(('127.0.0.1', _p)) != 0:
                        _api_port = _p
                        _s.close()
                        break
                    _s.close()
                
                # 更新 config 中的端口
                import yaml as _yaml
                with open(self.config_path, encoding="utf-8") as _f:
                    _cfg = _yaml.safe_load(_f)
                _cfg["external-controller"] = f"127.0.0.1:{_api_port}"
                with open(self.config_path, "w", encoding="utf-8") as _f:
                    _yaml.safe_dump(_cfg, _f, allow_unicode=True, sort_keys=False)
                if _api_port != 9090:
                    print(f"[INFO] 端口 9090 被占用，使用备用端口: {_api_port}")
                
                self.api_url = f"http://127.0.0.1:{_api_port}"
                
                _sp.Popen(
                    [MIHOMO_BIN_PATH, 
                     "-d", str(work_dir),
                     "-f", str(Path(self.config_path).resolve())],
                    stdout=_sp.DEVNULL, stderr=_sp.DEVNULL
                )
                for _ in range(15):
                    try:
                        self.get("/version")
                        print(f"[INFO] Mihomo 已就绪 (端口 {_api_port})")
                        break
                    except Exception:
                        import time; time.sleep(1)
                else:
                    raise RuntimeError("Mihomo 启动超时")

            with open(tmp, "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    cfg, f, allow_unicode=True, sort_keys=False
                )
            self.put("/configs", {"path": tmp, "force": True})
            # 同步写回原配置文件，保证重启后可恢复
            with open(self.config_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    cfg, f, allow_unicode=True, sort_keys=False
                )
        finally:
            try:
                Path(tmp).unlink(missing_ok=True)
            except Exception:
                pass

        # 刷新 providers 缓存，返回节点数
        data = self.get("/providers/proxies")
        total = len(data["providers"].get(name, {}).get("proxies", []))
        return {"name": name, "url": url, "total_proxies": total}
