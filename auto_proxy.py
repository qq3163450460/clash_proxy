"""
自动轮换 TCP 代理服务器
========================
监听 12457 端口，每次新连接自动切换到下一个节点，
然后将流量透明转发到 Mihomo（监听 MIHOMO_PROXY_PORT）。

客户端只需配置 http://127.0.0.1:12457，
每次请求自动使用下一个节点，无需调用任何接口。

配置来源：config.py（MIHOMO_API / MIHOMO_SECRET / MIHOMO_PROXY_PORT / CONTROL_GROUP）
"""

import asyncio
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import aiohttp
import requests

# 从 config.py 读取配置，确保与 main.py 一致
sys.path.insert(0, str(Path(__file__).parent))
from config import MIHOMO_API, MIHOMO_SECRET, MIHOMO_PROXY_PORT, CONTROL_GROUP

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger(__name__)

# auto_proxy 监听端口（客户端连接此端口，比 Mihomo 代理端口小 1）
PROXY_LISTEN_PORT = MIHOMO_PROXY_PORT - 1
API_PORT = 8000


class AutoRotateProxy:
    """自动轮换代理：每次新 TCP 连接切换到下一个节点"""

    def __init__(self):
        self._node_index = 0
        self._lock = threading.Lock()
        self._nodes_cache = []
        self._last_refresh = 0.0
        self._refresh_interval = 30  # 每 30 秒刷新节点列表
        self._node_counter = 0       # 累计请求次数，用于计数轮换

    def _get_nodes(self) -> list[str]:
        """从 Mihomo API 获取可用节点列表"""
        now = time.time()
        if now - self._last_refresh < self._refresh_interval:
            return self._nodes_cache

        try:
            r = requests.get(f"{MIHOMO_API}/providers/proxies",
                           headers={"Authorization": f"Bearer {MIHOMO_SECRET}"},
                           timeout=5)
            data = r.json()
            nodes = []
            for provider_name, provider_info in data.get("providers", {}).items():
                for node in provider_info.get("proxies", []):
                    name = node.get("name", "")
                    ntype = node.get("type", "")
                    builtin = {"Direct", "Reject", "RejectDrop", "Pass", "PassRule",
                               "Compatible", "Selector", "URLTest", "Tunnel", "Shadowsocks"}
                    if ntype in builtin or not name:
                        continue
                    nodes.append(name)
            # 去重
            seen = set()
            unique = []
            for n in nodes:
                if n not in seen:
                    seen.add(n)
                    unique.append(n)
            self._nodes_cache = unique
            self._last_refresh = now
            log.info(f"节点列表已刷新，共 {len(unique)} 个节点")
            return unique
        except Exception as e:
            log.warning(f"获取节点列表失败: {e}")
            return self._nodes_cache

    def switch_to_next(self) -> str:
        """切换到下一个节点，返回节点名称"""
        nodes = self._get_nodes()
        if not nodes:
            log.warning("没有可用节点")
            return ""

        with self._lock:
            name = nodes[self._node_counter % len(nodes)]
            self._node_counter += 1

        # 调用 Mihomo API 切换节点
        try:
            import urllib.parse
            group = urllib.parse.quote(CONTROL_GROUP, safe="")
            r = requests.put(
                f"{MIHOMO_API}/proxies/{group}",
                headers={"Authorization": f"Bearer {MIHOMO_SECRET}"},
                json={"name": name},
                timeout=5,
            )
            if r.ok:
                log.info(f"已切换到 [{name}] (请求 #{self._node_counter})")
                return name
            else:
                log.warning(f"切换失败: {r.text}")
                return ""
        except Exception as e:
            log.warning(f"切换节点异常: {e}")
            return ""


# 全局实例
rotate = AutoRotateProxy()


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """处理单个客户端 TCP 连接"""
    client_addr = writer.get_extra_info("peername")
    node_name = rotate.switch_to_next()
    if not node_name:
        writer.close()
        return

    try:
        # 连接到 Mihomo 内部代理端口
        mihomo_reader, mihomo_writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", MIHOMO_PROXY_PORT),
            timeout=10
        )

        # 双向转发
        async def fwd(src, dst):
            while True:
                data = await src.read(65536)
                if not data:
                    break
                dst.write(data)
                await dst.drain()

        task1 = asyncio.create_task(fwd(reader, mihomo_writer))
        task2 = asyncio.create_task(fwd(mihomo_reader, writer))

        await asyncio.gather(task1, task2, return_exceptions=True)
    except Exception as e:
        log.debug(f"连接断开: {client_addr} node={node_name} err={e}")
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def main_async():
    server = await asyncio.start_server(handle_client, "0.0.0.0", PROXY_LISTEN_PORT)
    log.info(f"自动轮换代理已启动: 监听 0.0.0.0:{PROXY_LISTEN_PORT}")
    log.info(f"转发到 Mihomo: 127.0.0.1:{MIHOMO_PROXY_PORT}")
    log.info(f"节点数量: {len(rotate._get_nodes())}")

    async with server:
        await server.serve_forever()


def start_auto_proxy():
    """在后台线程启动 asyncio 代理服务器"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main_async())
    finally:
        loop.close()


if __name__ == "__main__":
    start_auto_proxy()
