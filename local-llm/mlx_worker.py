"""Serve MLX-LM's normal API on a private transport instead of another TCP port."""

from __future__ import annotations

import sys
from functools import partial
from socketserver import ThreadingUnixStreamServer


def main() -> None:
    from mlx_lm import server

    socket_path, alias, *extra = sys.argv[1:]
    if not callable(getattr(server, "_run_http_server", None)):
        raise RuntimeError("Unsupported MLX-LM server listener.")
    # An unexpected fallback to the TCP listener must fail to bind.
    sys.argv[1:] = [f"--model={alias}", "--port=-1", "--log-level", "ERROR", *extra]

    class QuietHandler(server.APIHandler):
        def log_message(self, format: str, *args: object) -> None:
            # BaseHTTPRequestHandler assumes Internet client addresses when logging.
            pass

    def serve(_host: str, _port: int, responses: server.ResponseGenerator) -> None:
        try:
            with ThreadingUnixStreamServer(
                socket_path, partial(QuietHandler, responses)
            ) as httpd:
                httpd.serve_forever()
        finally:
            responses.stop_and_join()

    # Replace only the listener in MLX-LM's 0.31 startup path. Its CLI still
    # initializes the model provider and response generator in the usual way.
    server._run_http_server = serve
    server.main()


if __name__ == "__main__":
    main()
