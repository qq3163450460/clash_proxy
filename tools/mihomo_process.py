import os
import socket
import subprocess
from pathlib import Path


def _find_free_port(start: int = 9090, max_port: int = 19999) -> int:
    """找到第一个可用的 TCP 端口。"""
    for port in range(start, max_port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(('127.0.0.1', port)) != 0:
                return port
    return start


class MihomoProcess:
    """
    负责 Mihomo 进程的启动和关闭。

    每次启动：
    1. 检查上一次是否存在 PID
    2. 如果存在，结束旧 Mihomo
    3. 自动生成/修复 config.yaml（如缺失或损坏）
    4. 启动新的 Mihomo
    5. 保存新的 PID
    """

    def __init__(
        self,
        mihomo_path: str,
        work_dir: str = "./mihomo",
        secret: str = "123456",
        proxy_port: int = 12457,
    ):
        self.mihomo_path = Path(mihomo_path)
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.secret = secret
        self.proxy_port = proxy_port
        self.api_port = _find_free_port(9090)
        self.pid_file = self.work_dir / "mihomo.pid"
        self.process = None

    # --------------------------------------------------------
    # 读取上一次 PID
    # --------------------------------------------------------
    def _read_pid(self):
        if not self.pid_file.exists():
            return None
        try:
            return int(self.pid_file.read_text(encoding="utf-8").strip())
        except Exception:
            return None

    # --------------------------------------------------------
    # 判断进程是否存在
    # --------------------------------------------------------
    @staticmethod
    def _process_exists(pid: int):
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                capture_output=True, text=True,
                encoding="gbk", errors="ignore",
            )
            return str(pid) in result.stdout
        except Exception:
            return False

    # --------------------------------------------------------
    # 关闭旧 Mihomo
    # --------------------------------------------------------
    def stop_old(self):
        pid = self._read_pid()
        if not pid:
            return
        print(f"发现上一次 Mihomo PID: {pid}")
        if self._process_exists(pid):
            print(f"正在关闭旧 Mihomo: {pid}")
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        try:
            self.pid_file.unlink()
        except FileNotFoundError:
            pass

    # --------------------------------------------------------
    # 生成默认配置
    # --------------------------------------------------------
    @staticmethod
    def _generate_default_config(config_path: Path, secret: str, proxy_port: int) -> bool:
        """自动生成 config.yaml，返回是否写入。"""
        import yaml

        # 检测端口冲突，避开 verge-mihomo 等常见端口
        import socket as _socket
        _mixed_port = proxy_port
        for _mp in range(proxy_port, proxy_port + 100):
            _ms = _socket.socket()
            if _ms.connect_ex(('127.0.0.1', _mp)) != 0:
                _mixed_port = _mp
                _ms.close()
                break
            _ms.close()
        
        default_config = {
            "mixed-port": _mixed_port,
            "allow-lan": False,
            "external-controller": "127.0.0.1:9090",
            "secret": secret,
            "proxy-providers": {

            },
            "proxy-groups": [
                {
                    "name": "AUTO",
                    "type": "url-test",
                    "proxies": ["DIRECT"],
                    "url": "https://www.gstatic.com/generate_204",
                    "interval": 300,
                },
                {
                    "name": "PROXY",
                    "type": "select",
                    "proxies": ["AUTO"],
                },
            ],
            "rules": ["MATCH,PROXY"],
        }

        config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(default_config, f, allow_unicode=True, sort_keys=False)
        print(f"[INFO] 已生成默认配置: {config_path}")
        return True

    # --------------------------------------------------------
    # 校验配置文件
    # --------------------------------------------------------
    @staticmethod
    def _validate_config(config_path: Path, secret: str, proxy_port: int) -> bool:
        """检查 config.yaml 是否有效，无效则重写。"""
        import yaml

        if not config_path.exists():
            print(f"[WARN] 配置文件不存在: {config_path}")
            return False

        try:
            with open(config_path, encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
        except Exception:
            print(f"[WARN] 配置文件损坏，将重新生成")
            return False

        # 基本结构校验
        if not isinstance(cfg, dict):
            print(f"[WARN] 配置文件格式错误，将重新生成")
            return False

        required_keys = {"mixed-port", "external-controller", "secret", "proxy-groups"}
        missing = required_keys - set(cfg.keys())
        if missing:
            print(f"[WARN] 配置文件缺少关键配置项: {missing}，将重新生成")
            return False

        # 代理组必须包含 AUTO 和 PROXY
        group_names = {g.get("name") for g in cfg.get("proxy-groups", [])}
        if "AUTO" not in group_names or "PROXY" not in group_names:
            print(f"[WARN] 配置文件缺少必要代理组 (AUTO/PROXY)，将重新生成")
            return False

        # 端口校验
        if cfg.get("mixed-port") != proxy_port:
            print(f"[INFO] 更新 mixed-port: {cfg.get('mixed-port')} → {proxy_port}")
            cfg["mixed-port"] = proxy_port
        if cfg.get("secret") != secret:
            cfg["secret"] = secret

        # 写入修正后的配置
        with open(config_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
        print(f"[INFO] 配置文件已校验并更新: {config_path}")
        return True

    # --------------------------------------------------------
    # 启动 Mihomo
    # --------------------------------------------------------
    def start(self, config_path: str):
        self.stop_old()

        # 检测 API 端口是否可用，不可用则找备用端口
        import socket as _socket
        self.api_port = _find_free_port(9090)
        config_file = Path(config_path)
        if not self._validate_config(config_file, self.secret, self.proxy_port):
            self._generate_default_config(config_file, self.secret, self.proxy_port)
        # 如果检测到端口被占用，更新配置中的端口
        if self.api_port != 9090:
            import yaml as _yaml
            with open(config_file, encoding="utf-8") as _f:
                _cfg = _yaml.safe_load(_f)
            _cfg["external-controller"] = f"127.0.0.1:{self.api_port}"
            with open(config_file, "w", encoding="utf-8") as _f:
                _yaml.safe_dump(_cfg, _f, allow_unicode=True, sort_keys=False)
            print(f"[INFO] 端口 9090 被占用，使用备用端口: {self.api_port}")

        print("正在启动 Mihomo...")
        self.process = subprocess.Popen(
            [
                str(self.mihomo_path),
                "-d", str(self.work_dir),
                "-f", str(config_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.pid_file.write_text(str(self.process.pid), encoding="utf-8")
        print(f"Mihomo 已启动，PID = {self.process.pid}")

    # --------------------------------------------------------
    # 关闭当前实例
    # --------------------------------------------------------
    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            self.process = None
        try:
            self.pid_file.unlink()
        except FileNotFoundError:
            pass
