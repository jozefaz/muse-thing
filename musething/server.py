"""Small asyncio HTTP + Server-Sent Events server for the Muse Thing faceplate."""

from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import unquote, urlsplit

from . import __version__, web_dir
from .bluetooth_audio import normalize_mac
from .daemon import MuseThingDaemon
from .settings import SettingsError

log = logging.getLogger("musething.http")

MAX_HEADER_BYTES = 32768
MAX_BODY_BYTES = 65536
SSE_PING_SECONDS = 12.0

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}

REASONS = {
    200: "OK",
    204: "No Content",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    500: "Internal Server Error",
}


class BadRequest(Exception):
    pass


class HttpServer:
    """Serve the faceplate, state API and SSE stream on localhost."""

    def __init__(self, daemon: MuseThingDaemon, host: str = "127.0.0.1", port: int = 8787) -> None:
        self.daemon = daemon
        self.host = host
        self.port = int(port)
        self.web_dir = web_dir()
        self._server: asyncio.AbstractServer | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._serve_tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._client_connected, self.host, self.port, reuse_address=True
        )
        sockets = self._server.sockets or []
        if sockets:
            self.port = sockets[0].getsockname()[1]

    async def close(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()
        for writer in list(self._writers):
            try:
                writer.close()
            except Exception:
                pass
        for task in list(self._serve_tasks):
            task.cancel()
        if self._serve_tasks:
            await asyncio.gather(*list(self._serve_tasks), return_exceptions=True)
        if server is not None:
            try:
                await server.wait_closed()
            except Exception:
                pass

    def _client_connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle(reader, writer), name="musething-http")
        self._serve_tasks.add(task)

        def done(finished: asyncio.Task) -> None:
            self._serve_tasks.discard(finished)
            if not finished.cancelled():
                exc = finished.exception()
                if exc is not None:
                    log.error("http handler failed: %s", exc)

        task.add_done_callback(done)

    # ------------------------------------------------------------------
    # Low-level HTTP helpers
    # ------------------------------------------------------------------
    async def _read_request(self, reader: asyncio.StreamReader):
        data = bytearray()
        while b"\r\n\r\n" not in data:
            try:
                chunk = await asyncio.wait_for(reader.read(4096), timeout=10.0)
            except asyncio.TimeoutError as exc:
                raise BadRequest("request timed out") from exc
            if not chunk:
                return None
            data.extend(chunk)
            if len(data) > MAX_HEADER_BYTES:
                raise BadRequest("request headers too large")
        head, rest = bytes(data).split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3:
            raise BadRequest("malformed request line")
        method, target, _version = parts
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        body = b""
        if method == "POST":
            raw_length = headers.get("content-length", "0")
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise BadRequest("invalid Content-Length") from exc
            if length < 0:
                raise BadRequest("invalid Content-Length")
            if length > MAX_BODY_BYTES:
                raise BadRequest("request body too large")
            buf = bytearray(rest)
            while len(buf) < length:
                try:
                    chunk = await asyncio.wait_for(
                        reader.read(length - len(buf)), timeout=10.0
                    )
                except asyncio.TimeoutError as exc:
                    raise BadRequest("request body timed out") from exc
                if not chunk:
                    break
                buf.extend(chunk)
            body = bytes(buf[:length])
        return method, target, headers, body

    async def _send_bytes(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        body: bytes,
        content_type: str,
        *,
        head: bool = False,
        cache: str = "no-store",
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        headers = [
            f"HTTP/1.1 {status} {REASONS.get(status, 'OK')}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            f"Cache-Control: {cache}",
            "Connection: close",
            "X-Content-Type-Options: nosniff",
            "Referrer-Policy: no-referrer",
        ]
        headers.extend(f"{key}: {value}" for key, value in extra_headers)
        payload = ("\r\n".join(headers) + "\r\n\r\n").encode("latin-1")
        writer.write(payload)
        if not head:
            writer.write(body)
        await writer.drain()

    async def _send_json(self, writer: asyncio.StreamWriter, status: int, obj: dict,
                         *, head: bool = False) -> None:
        body = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        await self._send_bytes(writer, status, body, "application/json; charset=utf-8", head=head)

    async def _send_static(self, writer: asyncio.StreamWriter, filename: str,
                           content_type: str, *, head: bool = False) -> None:
        path = self.web_dir / filename
        try:
            body = path.read_bytes()
        except OSError:
            await self._send_json(writer, 404, {"ok": False, "error": "file not found"}, head=head)
            return
        cache = "no-cache" if filename != "favicon.svg" else "public, max-age=3600"
        await self._send_bytes(writer, 200, body, content_type, head=head, cache=cache)

    async def _write_chunk(self, writer: asyncio.StreamWriter, text: str) -> None:
        data = text.encode("utf-8")
        writer.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")
        await writer.drain()

    async def _serve_sse(self, writer: asyncio.StreamWriter) -> None:
        daemon = self.daemon
        queue = daemon.hub.subscribe()
        try:
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-cache, no-transform\r\n"
                b"Connection: keep-alive\r\n"
                b"X-Accel-Buffering: no\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
            )
            await writer.drain()
            initial = json.dumps(
                {"type": "state", "state": daemon.snapshot()},
                separators=(",", ":"),
                ensure_ascii=False,
            )
            await self._write_chunk(writer, f"data: {initial}\n\n")
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=SSE_PING_SECONDS)
                except asyncio.TimeoutError:
                    await self._write_chunk(writer, ": ping\n\n")
                    continue
                await self._write_chunk(writer, f"data: {payload}\n\n")
        except (ConnectionError, BrokenPipeError, OSError, asyncio.CancelledError):
            pass
        finally:
            daemon.hub.unsubscribe(queue)

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------
    async def _action(self, body: dict) -> dict:
        daemon = self.daemon
        action = body.get("action")
        if action == "toggle_call":
            await daemon.toggle_call()
        elif action == "start_call":
            await daemon.start_call()
        elif action == "end_call":
            await daemon.end_call("user")
        elif action == "set_mute":
            muted = body.get("muted")
            if not isinstance(muted, bool):
                raise BadRequest("muted must be true or false")
            daemon.set_mute(muted)
        elif action == "toggle_mute":
            daemon.toggle_mute()
        elif action == "set_tab":
            tab = body.get("tab")
            if not isinstance(tab, str):
                raise BadRequest("tab must be a string")
            try:
                daemon.set_tab(tab)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
        elif action == "open_overlay":
            overlay = body.get("overlay")
            if not isinstance(overlay, str):
                raise BadRequest("overlay must be a string")
            try:
                daemon.open_overlay(overlay)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
        elif action == "close_overlay":
            daemon.close_overlay()
        elif action == "set_focus":
            focus_id = body.get("id")
            if focus_id is not None and not isinstance(focus_id, str):
                raise BadRequest("id must be a string or null")
            try:
                daemon.set_focus(focus_id)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
            return {"ok": True, "id": daemon.focus}
        elif action == "setup_start":
            step = body.get("step")
            if step is not None and not isinstance(step, str):
                raise BadRequest("step must be a string")
            try:
                step = daemon.start_setup(step)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
            return {"ok": True, "step": step}
        elif action == "setup_next":
            daemon.setup_next()
        elif action == "setup_prev":
            daemon.setup_prev()
        elif action == "setup_skip":
            daemon.setup_skip()
        elif action == "setup_finish":
            daemon.setup_finish()
        elif action == "set_setting":
            key = body.get("key")
            if not isinstance(key, str):
                raise BadRequest("key must be a string")
            value = body.get("value")
            try:
                clean = daemon.update_setting(key, value)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
            except OSError as exc:
                log.warning("could not save setting: %s", exc)
                raise BadRequest("could not save settings on this device") from exc
            return {"ok": True, "value": clean}
        elif action == "start_pairing":
            force = body.get("force", False)
            if not isinstance(force, bool):
                raise BadRequest("force must be true or false")
            ok, message = await daemon.start_pairing(force)
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "scan_bluetooth":
            ok, message = await daemon.start_bluetooth_scan()
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "connect_bluetooth":
            mac = normalize_mac(body.get("mac"))
            if mac is None:
                raise BadRequest("mac must be a Bluetooth address like AA:BB:CC:DD:EE:FF")
            ok, message = await daemon.connect_bluetooth(mac)
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "disconnect_bluetooth":
            mac = normalize_mac(body.get("mac"))
            if mac is None:
                raise BadRequest("mac must be a Bluetooth address like AA:BB:CC:DD:EE:FF")
            ok, message = await daemon.disconnect_bluetooth(mac)
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "stop_bluetooth_scan":
            ok, message = daemon.stop_bluetooth_scan()
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "forget_bluetooth":
            mac = normalize_mac(body.get("mac"))
            if mac is None:
                raise BadRequest("mac must be a Bluetooth address like AA:BB:CC:DD:EE:FF")
            ok, message = await daemon.forget_bluetooth(mac)
            result = {"ok": ok}
            if not ok and message:
                result["error"] = message
            return result
        elif action == "rename_bluetooth":
            mac = normalize_mac(body.get("mac"))
            if mac is None:
                raise BadRequest("mac must be a Bluetooth address like AA:BB:CC:DD:EE:FF")
            name = body.get("name")
            if not isinstance(name, str):
                raise BadRequest("name must be text")
            try:
                clean_name = daemon.rename_bluetooth(mac, name)
            except SettingsError as exc:
                raise BadRequest(str(exc)) from exc
            return {"ok": True, "name": clean_name}
        elif action == "test_speaker":
            started, message = await daemon.test_speaker()
            status = daemon.snapshot()["audio"]["output"]["test"].get("status")
            result = {"ok": True, "started": bool(started), "status": status}
            if message:
                result["message"] = message
            return result
        elif action == "refresh_devices":
            daemon.refresh_devices()
        elif action == "refresh":
            daemon.refresh_muse_status()
            refresh = getattr(daemon.bluetooth, "refresh", None)
            if callable(refresh):
                refresh()
            daemon.publish_state()
        else:
            raise BadRequest("unknown action")
        return {"ok": True}

    def _input_event(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        etype = body.get("type")
        if etype == "wheel":
            delta = body.get("delta")
            if isinstance(delta, bool) or not isinstance(delta, int):
                raise BadRequest("wheel delta must be an integer")
            return {"type": "wheel", "delta": max(-4, min(4, delta))}
        if etype == "key":
            name = body.get("name")
            if name in ("select", "back", "mute"):
                event = {"type": "key", "name": name}
            elif name == "preset":
                value = body.get("value")
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4:
                    raise BadRequest("preset value must be 1 to 4")
                event = {"type": "key", "name": "preset", "value": value}
            else:
                raise BadRequest("unknown key name")
            phase = body.get("phase")
            if phase is not None:
                if phase not in ("down", "up"):
                    raise BadRequest("key phase must be down or up")
                event["phase"] = phase
            return event
        raise BadRequest("unknown input type")

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            request = await self._read_request(reader)
            if request is None:
                return
            method, target, _headers, body = request
            head = method == "HEAD"
            path = unquote(urlsplit(target).path)

            if method == "GET" and path == "/api/events":
                await self._serve_sse(writer)
                return

            if method in ("GET", "HEAD"):
                if path == "/api/health":
                    await self._send_json(writer, 200, {
                        "ok": True,
                        "service": "musething",
                        "version": __version__,
                        "mode": "sim" if self.daemon.sim else "device",
                    }, head=head)
                    return
                if path == "/api/state":
                    await self._send_json(writer, 200, self.daemon.snapshot(), head=head)
                    return
                if path in STATIC_FILES:
                    filename, content_type = STATIC_FILES[path]
                    await self._send_static(writer, filename, content_type, head=head)
                    return
                await self._send_json(writer, 404, {"ok": False, "error": "not found"}, head=head)
                return

            if method == "POST":
                if not path.startswith("/api/"):
                    await self._send_json(writer, 404, {"ok": False, "error": "not found"})
                    return
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except (ValueError, UnicodeDecodeError) as exc:
                    raise BadRequest("body must be valid JSON") from exc
                if not isinstance(payload, dict):
                    raise BadRequest("body must be a JSON object")
                if path == "/api/action":
                    result = await self._action(payload)
                    await self._send_json(writer, 200, result)
                    return
                if path == "/api/input":
                    if not self.daemon.sim:
                        await self._send_json(writer, 403, {
                            "ok": False,
                            "error": "input injection is only available in simulation mode",
                        })
                        return
                    event = self._input_event(payload)
                    await self.daemon.handle_input(event)
                    await self._send_json(writer, 200, {"ok": True})
                    return
                await self._send_json(writer, 404, {"ok": False, "error": "not found"})
                return

            await self._send_json(writer, 405, {"ok": False, "error": "method not allowed"})
        except BadRequest as exc:
            try:
                await self._send_json(writer, 400, {"ok": False, "error": str(exc)})
            except Exception:
                pass
        except (ConnectionError, BrokenPipeError, asyncio.IncompleteReadError):
            pass
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("request handler failed")
            try:
                await self._send_json(writer, 500, {"ok": False, "error": "internal server error"})
            except Exception:
                pass
        finally:
            self._writers.discard(writer)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

