
import getpass
import hashlib
import os
import socket
import shutil
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AppConfig, APP_NAME, parse_args, build_config, write_config_file
from .filesystem import FileService
from .roots import RootSet
from .media import MediaService, HAS_PIL, FFMPEG
from .views import ViewService
from .crop import CropService
from .http.server import LanternHTTPServer, Handler
from .terminal import TerminalManager
from .pi_chat import LanternBotManager
from .pi_sessions import PiSessionRegistry
from .scm import ScmService
from .terminal_auth import TerminalAccess, hash_password, update_password_yaml
from .ws import WebSocketHub
from .machines.registry import MachineRegistry
from .relay_access import AccessController
from .live_markdown import LiveMarkdownStore

try:
    import plugin as LAN_PLUGIN
except ImportError:
    LAN_PLUGIN = None

def ensure_cache_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "thumbs").mkdir(parents=True, exist_ok=True)
    (path / "folder_previews").mkdir(parents=True, exist_ok=True)


@dataclass
class Application:
    config: AppConfig
    ws: WebSocketHub
    terminal_access: TerminalAccess
    terminal: TerminalManager
    bot: LanternBotManager
    scm: ScmService
    work: LiveMarkdownStore
    files: FileService
    media: MediaService
    views: ViewService
    crop: CropService
    plugin: Any
    heavy_preview_slots: threading.BoundedSemaphore
    static_dir: Path
    pi_native: PiSessionRegistry | None = None
    access: AccessController | None = None
    machines: Any = None
    _closed: bool = False

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.scm.close()
        finally:
            try:
                self.bot.close()
            finally:
                try:
                    self.terminal.kill_all()
                finally:
                    self.files.close()


def make_application(config: AppConfig, *, no_password: bool = False,
                     plugin = LAN_PLUGIN) -> Application:
    for extra in config.roots:
        if not extra.exists():
            raise ValueError(f"Root does not exist: {extra}")
    if not config.root.exists():
        raise ValueError(f"Root does not exist: {config.root}")
    ws = WebSocketHub()
    access = TerminalAccess("" if no_password else config.terminal_password_hash,
                            local_bypass=config.terminal_local_bypass)
    terminal = TerminalManager(config.root, ws.broadcast,
                               enabled=config.terminal_enabled,
                               max_live=config.terminal_max_sessions,
                               max_output=config.terminal_max_buffer_chars)
    work_dir = Path(os.environ.get("LANTERN_WORK_DIR") or (Path.home() / ".lantern" / "work"))
    roots = RootSet.from_config(config)
    work = LiveMarkdownStore(roots, work_dir, {".md", ".markdown"})
    bot = LanternBotManager(config.root, ws.broadcast, work_store=work,
                            bot_config=config.lantern_bot)
    scm = ScmService(config.root, ws.broadcast)
    files = FileService(config, plugin, moved_callback=work.notify_moved)
    media = MediaService(config, files)
    views = ViewService(config, files, media)
    crop = CropService(files)
    app = Application(config, ws, access, terminal, bot, scm, work,
                      files, media, views, crop, plugin,
                      threading.BoundedSemaphore(value=2),
                      (Path(__file__).resolve().parents[1] / "static").resolve())
    # Relay access enforcement (pairing / paired-read / full unlock /
    # admin lock). State (device token hashes) lives beside the YAML
    # config unless LANTERN_RELAY_STATE overrides it.
    relay_state = os.environ.get("LANTERN_RELAY_STATE") or str(
        config.config_path.parent / ".lantern-relay-access.json")
    host_device_id = config.relay_access.device_id or "lantern-" + hashlib.sha256(
        f"{socket.gethostname()}|{config.config_path}".encode()).hexdigest()[:16]
    app.access = AccessController(
        config.relay_access, state_path=relay_state,
        yaml_path=config.config_path, host_device_id=host_device_id)
    # Registry of other Lantern machines (dashboard + proxy allowlist).
    machines_state = os.environ.get("LANTERN_MACHINES_STATE") or str(
        config.config_path.parent / ".lantern-machines.json")
    app.machines = MachineRegistry(Path(machines_state))
    # Native Pi sessions use TerminalManager's ConPTY/PTy stream, never RPC.
    # Creating the registry does not launch Pi; native creation is localhost-only.
    pi_entry = shutil.which('pi.cmd' if os.name == 'nt' else 'pi')
    if config.terminal_enabled and pi_entry:
        argv = (['cmd.exe', '/D', '/C', pi_entry] if os.name == 'nt' else [pi_entry])
        app.pi_native = PiSessionRegistry(config.root, work_dir / 'pi-native', terminal, argv)
    # Search and operation infrastructure stay lazy until their first use.
    # This avoids idle SQLite handles in short-lived CLI/probe processes while
    # recursive search still starts the persistent crawler and watcher on demand.
    return app


def main():
    args = parse_args()
    if args.set_terminal_password:
        password = getpass.getpass("New remote Terminal password (blank = no password): ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            raise SystemExit("Passwords do not match")
        update_password_yaml(Path(args.config), hash_password(password) if password else "")
        print(("Terminal password updated" if password else "Terminal password disabled")
              + " in YAML. Restart Lantern to apply.")
        return
    config_path = Path(args.config).expanduser().resolve()
    config_existed = config_path.exists()
    config = build_config(args)
    if not config.root.exists():
        print(f"Root does not exist: {config.root}", file=sys.stderr)
        raise SystemExit(2)
    ensure_cache_dir(config.cache_dir)
    cli_overrides = any(getattr(args, name) is not None for name in
        ("root", "port", "host", "title", "cache_dir", "show_hidden", "show_system",
         "sort", "view", "page_limit"))
    if args.save_config or (not config_existed and not cli_overrides):
        try:
            write_config_file(config)
        except Exception as exc:
            print(f"Warning: cannot write config {config.config_path}: {exc}", file=sys.stderr)
    app = make_application(config, no_password=args.no_password)
    print(f"\n{APP_NAME}")
    print("Root      : " + " | ".join(str(r) for r in (config.roots or (config.root,))))
    print(f"Config    : {config.config_path}")
    print(f"Sort/View : {config.default_sort} / {config.default_view} / {config.page_limit} per page")
    print(f"Cache     : {config.cache_dir}")
    print(f"Pillow    : {'yes' if HAS_PIL else 'no'}")
    print(f"ffmpeg    : {'yes' if FFMPEG else 'no'}")
    print(f"Local     : http://127.0.0.1:{config.port}")
    print(f"LAN       : http://{app.files.get_local_ip_guess()}:{config.port}")
    print("Stop      : Ctrl+C\n")
    try:
        with LanternHTTPServer((config.host,config.port), Handler, app) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nStopping...")
                server.shutdown()
    finally:
        app.close()
