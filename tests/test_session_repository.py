from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.agent.session.repository import SessionRepository


class SessionRepositoryTests(unittest.TestCase):
    def test_atomic_write_is_utf8_lf_and_leaves_no_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "nested" / "phiên.json"
            repository = SessionRepository()

            repository.atomic_write_text(target, "dòng một\r\ndòng hai 😀\r")

            raw = target.read_bytes()
            self.assertEqual(raw, "dòng một\ndòng hai 😀\n".encode("utf-8"))
            self.assertEqual(list(target.parent.glob(".phiên-*.tmp")), [])

    def test_atomic_replace_retries_transient_windows_style_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "state.json"
            attempts: list[tuple[Path, Path]] = []
            sleeps: list[float] = []

            def flaky_replace(source, destination) -> None:
                attempts.append((Path(source), Path(destination)))
                if len(attempts) < 3:
                    raise PermissionError("temporarily locked")
                Path(source).replace(destination)

            repository = SessionRepository(replace=flaky_replace, sleep=sleeps.append)
            repository.atomic_write_text(target, "{}\n")

            self.assertEqual(target.read_text(encoding="utf-8"), "{}\n")
            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleeps, [0.025, 0.05])
            self.assertTrue(all(src.parent == target.parent for src, _dst in attempts))

    def test_names_round_trip_unicode_and_ignore_blank_values(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            session_dir = Path(td) / "sessions"
            repository = SessionRepository()

            repository.save_names(
                session_dir,
                {"s-1": "Cuộc trò chuyện 日本語", "blank": "  "},
            )

            self.assertEqual(
                repository.load_names(session_dir),
                {"s-1": "Cuộc trò chuyện 日本語"},
            )
            self.assertTrue((session_dir / "lantern-session-names.json").is_file())

    def test_names_fail_closed_on_malformed_or_non_object_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            session_dir = Path(td)
            names = session_dir / "lantern-session-names.json"
            repository = SessionRepository()
            for raw in ("{broken", "[]", '"text"'):
                with self.subTest(raw=raw):
                    names.write_text(raw, encoding="utf-8")
                    self.assertEqual(repository.load_names(session_dir), {})

    def test_load_messages_accepts_nested_and_direct_records(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "s.jsonl"
            records = [
                {"type": "session", "id": "s"},
                {"type": "message", "message": {"role": "user", "content": "xin chào"}},
                {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
                {"message": {"role": "toolResult", "content": "done"}},
                {"message": {"role": "system", "content": "hidden"}},
            ]
            path.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in records)
                + "\n{malformed\n[]\n",
                encoding="utf-8",
                newline="\n",
            )
            repository = SessionRepository()

            loaded = repository.load_messages(path)

            self.assertEqual([item["role"] for item in loaded], ["user", "assistant", "toolResult"])
            self.assertEqual(loaded[0]["content"], "xin chào")

    def test_message_cache_returns_defensive_copies_and_invalidates_on_write(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "same-size.jsonl"
            repository = SessionRepository()
            first = '{"role":"user","content":{"text":"one"}}\n'
            second = '{"role":"user","content":{"text":"two"}}\n'
            self.assertEqual(len(first.encode()), len(second.encode()))
            repository.atomic_write_text(path, first)

            loaded = repository.load_messages(path)
            loaded[0]["content"]["text"] = "mutated"
            self.assertEqual(repository.load_messages(path)[0]["content"]["text"], "one")

            repository.atomic_write_text(path, second)
            self.assertEqual(repository.load_messages(path)[0]["content"]["text"], "two")

    def test_repair_promotes_header_and_drops_invalid_records(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "repair.jsonl"
            lines = [
                "not-json",
                json.dumps({"type": "message", "role": "user"}),
                json.dumps({"type": "session", "id": "sess-1"}),
                json.dumps({"type": "session", "id": "duplicate"}),
                json.dumps({"type": "message", "id": "m1", "parentId": None, "message": {"role": "user", "content": "hello"}}),
                json.dumps({"type": "usage", "totalTokens": 3}),
                json.dumps({"type": "unknown", "value": 1}),
            ]
            path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
            repository = SessionRepository()

            self.assertTrue(repository.repair_session_file(path))

            repaired = path.read_bytes()
            self.assertNotIn(b"\r\n", repaired)
            objects = [json.loads(line) for line in repaired.decode("utf-8").splitlines()]
            self.assertEqual(objects[0], {"type": "session", "id": "sess-1"})
            self.assertEqual([obj["type"] for obj in objects], ["session", "message", "usage"])
            self.assertEqual(repository.load_messages(path)[0]["content"], "hello")

    def test_repair_normalizes_valid_crlf_and_trailing_newline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "valid-crlf.jsonl"
            records = [
                {"type": "session", "id": "s-1"},
                {
                    "type": "message",
                    "id": "m-1",
                    "parentId": None,
                    "message": {"role": "user", "content": "xin chào"},
                },
            ]
            path.write_bytes(
                "\r\n".join(
                    json.dumps(item, ensure_ascii=False) for item in records
                ).encode("utf-8")
            )
            repository = SessionRepository()

            self.assertTrue(repository.repair_session_file(path))

            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw)
            self.assertTrue(raw.endswith(b"\n"))
            self.assertEqual(repository.load_messages(path)[0]["content"], "xin chào")

    def test_repair_rejects_empty_or_headerless_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.jsonl"
            repository = SessionRepository()
            self.assertFalse(repository.repair_session_file(path))
            path.write_text('{"type":"message","id":"m"}\n', encoding="utf-8")
            self.assertFalse(repository.repair_session_file(path))

    def test_extract_session_id_prefers_header_then_session_id_then_stem(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repository = SessionRepository()
            header = root / "header.jsonl"
            header.write_text('\n{"type":"session","id":"canonical"}\n', encoding="utf-8")
            legacy = root / "legacy.jsonl"
            legacy.write_text('{"sessionId":"legacy-id"}\n', encoding="utf-8")
            fallback = root / "fallback.jsonl"
            fallback.write_text('{broken\n', encoding="utf-8")

            self.assertEqual(repository.extract_session_id(header), "canonical")
            self.assertEqual(repository.extract_session_id(legacy), "legacy-id")
            self.assertEqual(repository.extract_session_id(fallback), "fallback")


if __name__ == "__main__":
    unittest.main()