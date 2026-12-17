"""Real-browser proof that the DOCX user draft survives all three Markdown modes.

Run only this method with LANTERN_E2E=1 in separate Edge and Chrome processes.
The existing MarkdownModesE2E fixture supplies the isolated server, browser,
trace, screenshot, error classification and process cleanup.
"""
from __future__ import annotations

import hashlib
import os
import unittest
from pathlib import Path


@unittest.skipUnless(
    os.environ.get("LANTERN_E2E") == "1",
    "set LANTERN_E2E=1 for real-browser draft-retention acceptance",
)
class DocxThreeModeDraftRetentionE2E(unittest.TestCase):
    def test_hybrid_draft_survives_source_preview_visual_and_explicit_save(self):
        from tests.test_md_mode_switch_e2e import MarkdownModesE2E

        fixture = MarkdownModesE2E
        fixture.setUpClass()
        self.addCleanup(fixture.tearDownClass)

        rel_path = "three-mode-draft.md"
        document = fixture.root / rel_path
        original = b"# Three-mode draft\n\nOriginal paragraph.\n"
        expected_saved = "# Three-mode draft\n\nEdited **paragraph**.\n"
        document.write_bytes(original)

        test_id = "docx-three-mode-user-draft"
        viewport = {"width": 1280, "height": 900}
        context, page, observations, metadata, trace_path = fixture.start_observation(
            test_id, viewport
        )
        test_file_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        metadata.update(
            {
                "head": os.environ["LANTERN_TEST_SHA"],
                "post_edit_worktree_fingerprint": os.environ[
                    "LANTERN_TEST_WORKTREE_FINGERPRINT"
                ],
                "test_file": str(Path(__file__).resolve()),
                "test_file_sha256": test_file_sha,
                "test_module_sha256": test_file_sha,
                "original_sha256": hashlib.sha256(original).hexdigest(),
                "expected_saved_sha256": hashlib.sha256(
                    expected_saved.encode("utf-8")
                ).hexdigest(),
                "mode_sequence": [
                    "Preview",
                    "Edit visually",
                    "Source",
                    "Preview",
                    "Edit visually",
                    "Source",
                    "Ctrl+S",
                ],
            }
        )

        observations["work_api_requests"] = []
        observations["work_api_responses"] = []

        def capture_work_request(request):
            if "/api/work" not in request.url:
                return
            try:
                payload = request.post_data_json
            except Exception:
                payload = None
            observations["work_api_requests"].append(
                {
                    "url": request.url,
                    "method": request.method,
                    "post_data": payload,
                }
            )

        def capture_work_response(response):
            if "/api/work" not in response.url:
                return
            try:
                body = response.json()
            except Exception:
                body = None
            observations["work_api_responses"].append(
                {
                    "url": response.url,
                    "method": response.request.method,
                    "status": response.status,
                    "body": body,
                }
            )

        page.on("request", capture_work_request)
        page.on("response", capture_work_response)

        def fetch_work_state():
            return page.evaluate(
                """async (rel) => {
                    const response = await fetch(
                        '/api/work?p=' + encodeURIComponent(rel),
                        {cache: 'no-store'}
                    );
                    return {status: response.status, body: await response.json()};
                }""",
                rel_path,
            )

        try:
            page.goto(
                fixture.base + "/api/plugin/preview?p=" + rel_path,
                wait_until="domcontentloaded",
            )
            preview = page.locator("article.md-preview")
            preview.wait_for(state="visible")
            preview.get_by_text("Original paragraph.", exact=True).wait_for()
            self.assertEqual(document.read_bytes(), original)

            page.get_by_role("button", name="Edit visually", exact=True).click()
            studio = page.locator(".md-docx-studio")
            studio.wait_for(state="visible")
            surface = studio.locator(".md-docx-surface")
            surface.wait_for(state="visible")
            self.assertEqual(page.locator(".ProseMirror, .milkdown").count(), 0)

            surface.get_by_text("Original paragraph.", exact=True).click()
            studio.get_by_role(
                "button", name="Hybrid Syntax", exact=False
            ).click()
            raw_block = studio.locator(".md-docx-raw-block-editor")
            raw_block.wait_for(state="visible")
            raw_block.fill("Edited **paragraph**.")

            with page.expect_response(
                lambda response: response.url.endswith(
                    ("/api/work/write", "/api/work/patch")
                )
                and response.request.method == "POST"
                and response.request.post_data_json.get("userDraft") is True,
                timeout=20000,
            ) as wrote:
                raw_block.press("Control+Enter")
            self.assertTrue(wrote.value.ok, f"userDraft write returned HTTP {wrote.value.status}")
            page.wait_for_function(
                "() => window.__lanternMdVisual?.state?.dirty === true",
                timeout=10000,
            )

            work_state = fetch_work_state()
            self.assertEqual(work_state["status"], 200)
            state = work_state["body"]
            self.assertIn("Edited **paragraph**.", state["userDraft"]["content"])
            self.assertIn("Edited **paragraph**.", state["work"]["content"])
            draft = Path(state["tempPath"]).parent / ".user_draft.md"
            self.assertTrue(draft.is_file())
            draft_bytes = draft.read_bytes()
            self.assertIn(b"Edited **paragraph**.", draft_bytes)
            self.assertEqual(document.read_bytes(), original)
            metadata["draft_path"] = str(draft)
            metadata["draft_sha256_before_save"] = hashlib.sha256(
                draft_bytes
            ).hexdigest()
            metadata["original_unchanged_after_visual_edit"] = True

            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(state="visible")
            self.assertIn("Edited **paragraph**.", fixture.source_text(page))
            self.assertEqual(document.read_bytes(), original)
            source_state = fetch_work_state()
            self.assertIn(
                "Edited **paragraph**.",
                source_state["body"]["userDraft"]["content"],
            )
            self.assertTrue(draft.is_file())
            metadata["draft_persisted_after_source"] = True

            page.get_by_role("button", name="Preview", exact=True).click()
            preview.wait_for(state="visible", timeout=15000)
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || '0') > 0",
                timeout=15000,
            )
            preview_text = preview.inner_text()
            self.assertIn("Edited **paragraph**.", preview_text)
            added_preview_text = " ".join(
                preview.locator(".md-diff-word-add").all_inner_texts()
            )
            self.assertGreater(preview.locator(".md-diff-word-add").count(), 0)
            metadata["preview_visible_added_markdown"] = added_preview_text
            metadata["preview_visible_markdown"] = preview_text
            self.assertGreater(
                int(page.locator("html").get_attribute("data-md-pending-hunks") or "0"),
                0,
            )
            self.assertEqual(document.read_bytes(), original)
            preview_state = fetch_work_state()
            self.assertIn(
                "Edited **paragraph**.",
                preview_state["body"]["userDraft"]["content"],
            )
            self.assertTrue(draft.is_file())
            metadata["draft_persisted_and_visible_in_preview"] = True
            metadata["preview_pending_hunks"] = int(
                page.locator("html").get_attribute("data-md-pending-hunks") or "0"
            )

            page.get_by_role("button", name="Edit visually", exact=True).click()
            studio.wait_for(state="visible", timeout=15000)
            surface = studio.locator(".md-docx-surface")
            surface.wait_for(state="visible")
            visual_text = surface.inner_text()
            self.assertIn("Edited **paragraph**.", visual_text)
            metadata["visual_visible_markdown"] = visual_text
            self.assertEqual(page.locator(".ProseMirror, .milkdown").count(), 0)
            self.assertTrue(
                page.evaluate("() => window.__lanternMdVisual.state.dirty")
            )
            self.assertEqual(document.read_bytes(), original)
            visual_state = fetch_work_state()
            self.assertIn(
                "Edited **paragraph**.",
                visual_state["body"]["userDraft"]["content"],
            )
            self.assertTrue(draft.is_file())
            metadata["draft_persisted_after_visual_reopen"] = True

            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(state="visible")
            self.assertIn("Edited **paragraph**.", fixture.source_text(page))
            self.assertEqual(document.read_bytes(), original)

            with page.expect_response(
                lambda response: response.url.endswith("/api/work/save")
                and response.request.method == "POST",
                timeout=20000,
            ) as saved:
                source.press("Control+S")
            self.assertTrue(saved.value.ok, f"save returned HTTP {saved.value.status}")

            page.wait_for_function(
                "async () => {"
                " const state = await (await fetch('/api/work?p=three-mode-draft.md',"
                " {cache:'no-store'})).json();"
                " return !state.userDraft && window.__lanternMdVisual?.state?.dirty === false;"
                " }",
                timeout=15000,
            )
            saved_state = fetch_work_state()
            self.assertEqual(saved_state["status"], 200)
            self.assertIsNone(saved_state["body"].get("userDraft"))
            self.assertEqual(
                saved_state["body"]["saved"]["content"].replace("\r\n", "\n"),
                expected_saved,
            )
            saved_bytes = document.read_bytes()
            self.assertEqual(
                saved_bytes.replace(b"\r\n", b"\n"),
                expected_saved.encode("utf-8"),
            )
            self.assertFalse(draft.exists())
            self.assertFalse(
                page.evaluate("() => window.__lanternMdVisual.state.dirty")
            )
            metadata.update(
                {
                    "write_response_status": wrote.value.status,
                    "save_response_status": saved.value.status,
                    "saved_sha256": hashlib.sha256(saved_bytes).hexdigest(),
                    "user_draft_removed_after_save": not draft.exists(),
                    "final_user_draft_absent": saved_state["body"].get("userDraft")
                    is None,
                    "final_editor_dirty": page.evaluate(
                        "() => window.__lanternMdVisual.state.dirty"
                    ),
                }
            )
        finally:
            fixture.finish_observation(
                context, page, observations, metadata, trace_path
            )
