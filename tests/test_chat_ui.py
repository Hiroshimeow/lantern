from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import plugin
from lantern.config import AppConfig
from lantern.filesystem import FileService
from lantern.media import MediaService
from lantern.views import ViewService


class ChatUiTests(unittest.TestCase):
    def test_file_manager_shell_loads_shared_chat_assets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = AppConfig(
                root=root,
                port=9999,
                host="127.0.0.1",
                title="Lantern Test",
                cache_dir=root / ".cache",
                config_path=root / "config.yaml",
            )
            files = FileService(cfg, plugin)
            views = ViewService(cfg, files, MediaService(cfg, files))
            html = views.page_shell("Lantern Test", "<main>body</main>", "/docs").decode("utf-8")
        self.assertIn('/static/chatbot.css?v=', html)
        self.assertIn('/static/chatbot.js?v=', html)
        self.assertIn('"currentPath":"docs"', html)

    def test_markdown_preview_loads_chat_assets_and_path_context(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "docs"
            folder.mkdir()
            md = folder / "spec.md"
            md.write_text("# Title\n\nBody", encoding="utf-8")
            html = plugin.render_preview_page(md, root, anchor_spike=True).decode("utf-8")
        self.assertIn('/static/chatbot.css', html)
        self.assertIn('/static/chatbot.js', html)
        self.assertIn('data-lantern-chat-kind="markdown"', html)
        self.assertIn('data-lantern-chat-path="docs/spec.md"', html)

    def test_shared_chat_script_has_session_model_context_and_lock_controls(self):
        script = (Path(__file__).parents[1] / "static" / "chatbot.js").read_text(encoding="utf-8")
        for token in (
            "chat_sync",
            "chat_prompt",
            "chat_new",
            "chat_abort",
            "chat_set_model",
            "terminal_auth",
            "LanternAnchorBridge",
            "__lanternMdVisual",
            "selectedArray",
            "currentPath",
            "prepareMarkdownTurn",
            "chat_work_changed",
            "workHash",
            "beginBotTurn",
            "onWorkChanged",
            "lanternChatProvider",
            "lanternChatModel",
            "lanternChatAttachments",
            "attachmentPaths",
            "greeting",
            "event.key !== 'Enter'",
            "event.shiftKey || event.ctrlKey",
            "New chat",
            "Stop",
        ):
            self.assertIn(token, script)
        for old_label in ("Pi Chat", "Ask Pi", "Pi is working", "Starting a new Pi session"):
            self.assertNotIn(old_label, script)

    def test_chat_drag_payload_does_not_overwrite_file_manager_payload(self):
        script = (Path(__file__).parents[1] / "static" / "chatbot.js").read_text(encoding="utf-8")
        self.assertIn("application/x-lantern-chat-attachments", script)
        self.assertIn("window.LanternDragDrop?.MIME || LANTERN_PATH_MIME", script)
        self.assertIn("const existingShared = event.dataTransfer.getData(sharedMime)", script)
        self.assertIn("if (!existingShared)", script)
        self.assertIn("JSON.stringify({ version: 1, paths: pathEntries })", script)
        self.assertIn("window.LanternDragDrop?.decodePayload", script)
        self.assertNotIn(
            "event.dataTransfer.setData('application/x-lantern-paths', JSON.stringify(items))",
            script,
        )

    def test_chat_drawer_is_side_panel_not_full_screen_modal(self):
        css = (Path(__file__).parents[1] / "static" / "chatbot.css").read_text(encoding="utf-8")
        self.assertIn(".lantern-chat-drawer", css)
        self.assertIn("width:min(", css)
        self.assertIn("@media(max-width:", css)


if __name__ == "__main__":
    unittest.main()
