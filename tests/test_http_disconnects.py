import unittest

from lantern.http.server import Handler


class HttpDisconnectBoundaryTests(unittest.TestCase):
    @staticmethod
    def _handler(path: str):
        handler = object.__new__(Handler)
        handler.path = path
        handler.headers = {}
        handler.send_error = lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError(f"client disconnect must not become send_error: {args}")
        )
        handler.send_json = lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError(f"client disconnect must not become send_json: {args}")
        )
        return handler

    def test_get_client_abort_is_not_reported_as_http_500(self) -> None:
        handler = self._handler("/api/info")

        def abort():
            raise ConnectionAbortedError(10053, "client aborted")

        handler.api_info = abort
        Handler.do_GET(handler)

    def test_post_client_reset_is_not_reported_as_http_500(self) -> None:
        handler = self._handler("/api/mkdir")

        def reset():
            raise ConnectionResetError(10054, "client reset")

        handler.api_mkdir = reset
        Handler.do_POST(handler)


if __name__ == "__main__":
    unittest.main(verbosity=2)
