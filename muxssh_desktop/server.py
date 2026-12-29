"""Starlette HTTP + WebSocket ASGI server for MuxSSH Desktop."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
from typing import Any
from urllib.parse import quote, urlparse

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import __version__
from .models import (
    THEMES,
    CommandSnippet,
    HostProfile,
    ImageUploadPolicy,
    TerminalPreferences,
    TmuxConfig,
    check_host_delete,
    is_valid_sha256_fingerprint,
    resolve_jump_host,
    search_history_text,
)
from .ssh_manager import MAX_SFTP_UPLOAD_BYTES, SessionManager
from .storage import ConfigStore, CredentialVault, KeyVault
from .updater import UpdateManager
from .voice import (
    MAX_VOICE_BYTES,
    VOICE_API_KEY_ACCOUNT,
    VOICE_PRESETS,
    polish_transcript,
    transcribe_audio,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE_NAME = "muxssh_token"


def _is_valid_localhost_origin(origin: str | None) -> bool:
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
        return parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def _build_content_disposition(filename: str) -> str:
    ascii_fallback = (
        "".join(c if 32 <= ord(c) < 127 and c not in '"\\;' else "_" for c in filename).strip()
        or "download"
    )
    encoded = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


class LocalAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, auth_token: str) -> None:
        super().__init__(app)
        self.auth_token = auth_token

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        path = request.url.path
        if path == "/favicon.ico":
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store, max-age=0"
            return response

        if path.startswith("/static/"):
            response = await call_next(request)
            if path.endswith(".js"):
                response.headers["Content-Type"] = "application/javascript; charset=utf-8"
            elif path.endswith(".css"):
                response.headers["Content-Type"] = "text/css; charset=utf-8"
            elif path.endswith(".html"):
                response.headers["Content-Type"] = "text/html; charset=utf-8"
            elif path.endswith(".svg"):
                response.headers["Content-Type"] = "image/svg+xml"
            elif path.endswith(".ico"):
                response.headers["Content-Type"] = "image/x-icon"
            elif path.endswith(".png"):
                response.headers["Content-Type"] = "image/png"
            elif path.endswith(".webmanifest"):
                response.headers["Content-Type"] = "application/manifest+json"
            if not path.startswith("/static/vendor/"):
                response.headers["Cache-Control"] = "no-store, max-age=0"
            return response

        if not _is_valid_localhost_origin(request.headers.get("origin")):
            return JSONResponse({"error": "Invalid origin."}, status_code=403)

        query_token = request.query_params.get("token", "")
        header_token = request.headers.get("x-muxssh-token", "")
        cookie_token = request.cookies.get(COOKIE_NAME, "")

        if query_token and secrets.compare_digest(query_token, self.auth_token):
            if path == "/":
                resp = RedirectResponse(url="/", status_code=302)
                resp.set_cookie(COOKIE_NAME, self.auth_token, httponly=True, samesite="strict", path="/")
                return resp
            response = await call_next(request)
            response.set_cookie(COOKIE_NAME, self.auth_token, httponly=True, samesite="strict", path="/")
            return response

        token_ok = (
            (header_token and secrets.compare_digest(header_token, self.auth_token))
            or (cookie_token and secrets.compare_digest(cookie_token, self.auth_token))
        )
        if not token_ok:
            return JSONResponse({"error": "Unauthorized. Open the URL printed in your terminal."}, status_code=403)

        return await call_next(request)


def create_app(
    data_dir: Path | None = None,
    auth_token: str | None = None,
    use_keyring: bool = True,
) -> Starlette:
    token = auth_token or secrets.token_urlsafe(24)
    store = ConfigStore(base_dir=data_dir)
    key_vault = KeyVault(store)
    cred_vault = CredentialVault(use_keyring=use_keyring)
    manager = SessionManager(store=store, key_vault=key_vault, cred_vault=cred_vault)
    update_manager = UpdateManager(current_version=__version__)

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        bg_task: asyncio.Task[Any] | None = None
        if store.load_preferences().check_updates:
            bg_task = asyncio.create_task(asyncio.to_thread(update_manager.check_now))
        yield
        if bg_task is not None and not bg_task.done():
            bg_task.cancel()
        await manager.shutdown_all()

    def _serialize_hosts() -> list[dict[str, Any]]:
        hosts = store.load_hosts()
        out = []
        for h in hosts:
            d = h.to_dict()
            d["display_name"] = h.display_name
            d["has_saved_password"] = cred_vault.has_saved_password(h.id)
            out.append(d)
        return out

    async def index(_request: Request) -> Response:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    async def favicon(_request: Request) -> Response:
        return FileResponse(
            STATIC_DIR / "favicon.ico",
            media_type="image/x-icon",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "version": __version__, "pid": os.getpid()})

    async def shutdown_server(request: Request) -> JSONResponse:
        srv = getattr(request.app.state, "uvicorn_server", None)
        if srv is not None:
            loop = asyncio.get_running_loop()
            loop.call_later(0.15, setattr, srv, "should_exit", True)
        return JSONResponse({"ok": True})

    async def bootstrap(_request: Request) -> JSONResponse:
        prefs = store.load_preferences()
        return JSONResponse(
            {
                "hosts": _serialize_hosts(),
                "keys": [k.to_dict() for k in key_vault.list_all_keys()],
                "snippets": [s.to_dict() for s in store.load_snippets()],
                "preferences": prefs.to_dict(),
                "themes": THEMES,
                "saved_workspace_tabs": [t.to_dict() for t in store.load_workspace_blueprint()],
                "sessions": manager.list_sessions(),
                "keyring_available": cred_vault.keyring_available,
                "voice_has_api_key": cred_vault.has_saved_password(VOICE_API_KEY_ACCOUNT),
                "voice_presets": VOICE_PRESETS,
                "version": __version__,
                "update_status": update_manager.cached_status(),
            }
        )

    async def create_host(request: Request) -> JSONResponse:
        body = await request.json()
        profile = HostProfile.from_dict(body)
        if not profile.host or not profile.username:
            return JSONResponse({"error": "Host and username are required."}, status_code=400)
        if not is_valid_sha256_fingerprint(profile.fingerprint):
            return JSONResponse({"error": "Invalid SHA256 fingerprint format."}, status_code=400)

        hosts = store.load_hosts()
        status, _, err = resolve_jump_host(profile, hosts + [profile])
        if status == "invalid":
            return JSONResponse({"error": f"Invalid jump host ({err})."}, status_code=400)

        hosts.append(profile)
        store.save_hosts(hosts)
        if body.get("password"):
            cred_vault.set_password(profile.id, str(body["password"]))
        return JSONResponse({"hosts": _serialize_hosts(), "host": profile.to_dict()})

    async def update_host(request: Request) -> JSONResponse:
        host_id = request.path_params["host_id"]
        body = await request.json()
        body["id"] = host_id
        profile = HostProfile.from_dict(body)
        if not profile.host or not profile.username:
            return JSONResponse({"error": "Host and username are required."}, status_code=400)
        if not is_valid_sha256_fingerprint(profile.fingerprint):
            return JSONResponse({"error": "Invalid SHA256 fingerprint format."}, status_code=400)

        hosts = store.load_hosts()
        idx = next((i for i, h in enumerate(hosts) if h.id == host_id), None)
        if idx is None:
            return JSONResponse({"error": "Host not found."}, status_code=404)

        candidate = list(hosts)
        candidate[idx] = profile
        status, _, err = resolve_jump_host(profile, candidate)
        if status == "invalid":
            return JSONResponse({"error": f"Invalid jump host ({err})."}, status_code=400)
        if profile.jump_host_id and any(h.jump_host_id == host_id for h in hosts if h.id != host_id):
            return JSONResponse({"error": "Cannot assign a jump host because other hosts use this host as a jump host."}, status_code=400)

        store.save_hosts(candidate)
        if body.get("password"):
            cred_vault.set_password(profile.id, str(body["password"]))
        return JSONResponse({"hosts": _serialize_hosts(), "host": profile.to_dict()})

    async def delete_host(request: Request) -> JSONResponse:
        host_id = request.path_params["host_id"]
        hosts = store.load_hosts()
        allowed, dependents = check_host_delete(host_id, hosts)
        if not allowed:
            return JSONResponse(
                {"error": f"Used as jump host by: {', '.join(dependents)}."},
                status_code=400,
            )
        remaining = [h for h in hosts if h.id != host_id]
        store.save_hosts(remaining)
        cred_vault.delete_password(host_id)
        return JSONResponse({"hosts": _serialize_hosts()})

    async def forget_host_password(request: Request) -> JSONResponse:
        host_id = request.path_params["host_id"]
        cred_vault.delete_password(host_id)
        return JSONResponse({"hosts": _serialize_hosts()})

    async def generate_key(request: Request) -> JSONResponse:
        body = await request.json()
        rec = key_vault.generate_ed25519_key(str(body.get("name", "")))
        return JSONResponse({"key": rec.to_dict(), "keys": [k.to_dict() for k in key_vault.list_all_keys()]})

    async def import_key(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            rec = key_vault.import_private_key(
                name=str(body.get("name", "")),
                pem_text=str(body.get("pem", "")),
                passphrase=body.get("passphrase") or None,
            )
            return JSONResponse({"key": rec.to_dict(), "keys": [k.to_dict() for k in key_vault.list_all_keys()]})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def delete_key(request: Request) -> JSONResponse:
        key_id = request.path_params["key_id"]
        deleted = key_vault.delete_managed_key(key_id)
        if not deleted:
            return JSONResponse({"error": "Only managed keys can be deleted here."}, status_code=400)
        hosts = store.load_hosts()
        changed = False
        for h in hosts:
            if h.ssh_key_id == key_id:
                h.ssh_key_id = ""
                changed = True
        if changed:
            store.save_hosts(hosts)
        return JSONResponse({"keys": [k.to_dict() for k in key_vault.list_all_keys()], "hosts": _serialize_hosts()})

    async def deploy_key(request: Request) -> JSONResponse:
        key_id = request.path_params["key_id"]
        body = await request.json()
        session_id = str(body.get("session_id", ""))
        sess = manager.get(session_id)
        if sess is None or sess.state != "live":
            return JSONResponse({"error": "Select an active connected tab first."}, status_code=400)
        key_rec = key_vault.find_key(key_id)
        if key_rec is None or not key_rec.public_key:
            return JSONResponse({"error": "Public key not found."}, status_code=404)
        try:
            await sess.deploy_public_key(key_rec.public_key)
            return JSONResponse({"ok": True})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def create_snippet(request: Request) -> JSONResponse:
        body = await request.json()
        snippet = CommandSnippet.from_dict(body)
        if not snippet.title.strip() or not snippet.command.strip():
            return JSONResponse({"error": "Title and command are required."}, status_code=400)
        snippets = store.load_snippets()
        snippets.append(snippet)
        store.save_snippets(snippets)
        return JSONResponse({"snippets": [s.to_dict() for s in snippets]})

    async def update_snippet(request: Request) -> JSONResponse:
        sid = request.path_params["snippet_id"]
        body = await request.json()
        body["id"] = sid
        snippet = CommandSnippet.from_dict(body)
        if not snippet.title.strip() or not snippet.command.strip():
            return JSONResponse({"error": "Title and command are required."}, status_code=400)
        snippets = store.load_snippets()
        idx = next((i for i, s in enumerate(snippets) if s.id == sid), None)
        if idx is None:
            return JSONResponse({"error": "Snippet not found."}, status_code=404)
        snippets[idx] = snippet
        store.save_snippets(snippets)
        return JSONResponse({"snippets": [s.to_dict() for s in snippets]})

    async def delete_snippet(request: Request) -> JSONResponse:
        sid = request.path_params["snippet_id"]
        snippets = [s for s in store.load_snippets() if s.id != sid]
        store.save_snippets(snippets)
        return JSONResponse({"snippets": [s.to_dict() for s in snippets]})

    async def update_preferences(request: Request) -> JSONResponse:
        body = await request.json()
        prefs = TerminalPreferences.from_dict(body)
        store.save_preferences(prefs)
        manager.apply_preferences(prefs.keep_alive_seconds)
        return JSONResponse({"preferences": prefs.to_dict()})

    async def list_sessions(_request: Request) -> JSONResponse:
        return JSONResponse({"sessions": manager.list_sessions()})

    async def create_session(request: Request) -> JSONResponse:
        body = await request.json()
        host_id = str(body.get("host_id", ""))
        tmux_override = TmuxConfig.from_dict(body["tmux"]) if isinstance(body.get("tmux"), dict) else None
        open_as_shell = bool(body.get("open_as_shell", False))
        password = body.get("password")
        jump_password = body.get("jump_password")
        remember_password = bool(body.get("remember_password", False))
        cols = int(body.get("cols", 100))
        rows = int(body.get("rows", 32))
        try:
            sess = await manager.create_and_connect(
                host_id=host_id,
                tmux_override=tmux_override,
                open_as_shell=open_as_shell,
                password=password,
                jump_password=jump_password,
                remember_password=remember_password,
                cols=cols,
                rows=rows,
            )
            return JSONResponse({"session": sess.summary(), "sessions": manager.list_sessions()})
        except KeyError:
            return JSONResponse({"error": "Host not found."}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def reconnect_session(request: Request) -> JSONResponse:
        sid = request.path_params["session_id"]
        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        try:
            sess = await manager.reconnect(
                session_id=sid,
                password=body.get("password"),
                jump_password=body.get("jump_password"),
                remember_password=bool(body.get("remember_password", False)),
                cols=int(body.get("cols", 100)),
                rows=int(body.get("rows", 32)),
            )
            return JSONResponse({"session": sess.summary()})
        except KeyError:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def approve_tofu(request: Request) -> JSONResponse:
        sid = request.path_params["session_id"]
        try:
            sess = await manager.approve_tofu(sid)
            return JSONResponse({"session": sess.summary(), "hosts": _serialize_hosts()})
        except KeyError:
            return JSONResponse({"error": "Host or session not found."}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def cancel_tofu(request: Request) -> JSONResponse:
        sid = request.path_params["session_id"]
        try:
            sess = await manager.cancel_tofu(sid)
            return JSONResponse({"session": sess.summary()})
        except KeyError:
            return JSONResponse({"error": "Session not found."}, status_code=404)

    async def close_session(request: Request) -> JSONResponse:
        sid = request.path_params["session_id"]
        await manager.close_tab(sid)
        return JSONResponse({"sessions": manager.list_sessions()})

    async def reorder_sessions(request: Request) -> JSONResponse:
        body = await request.json()
        order = manager.reorder_tabs([str(x) for x in body.get("order", [])])
        return JSONResponse({"order": order, "sessions": manager.list_sessions()})

    async def restore_workspace(_request: Request) -> JSONResponse:
        created = await manager.restore_workspace()
        return JSONResponse({"created": created, "sessions": manager.list_sessions()})

    async def clear_workspace_blueprint(_request: Request) -> JSONResponse:
        store.save_workspace_blueprint([])
        return JSONResponse({"ok": True})

    async def probe_session(request: Request) -> JSONResponse:
        sid = request.path_params["session_id"]
        sess = manager.get(sid)
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        rtt = await sess.probe_latency()
        return JSONResponse({"latency_ms": rtt, "session": sess.summary()})

    async def tmux_refresh(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        status = await sess.refresh_tmux_status()
        return JSONResponse({"tmux_status": status})

    async def tmux_switch(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        body = await request.json()
        try:
            ok = await sess.tmux_switch_session(str(body.get("name", "")))
            return JSONResponse({"ok": ok, "session": sess.summary()})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def tmux_new(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        body = await request.json()
        try:
            ok = await sess.tmux_new_session(
                str(body.get("name", "")),
                working_directory=str(body.get("working_directory", "")),
            )
            return JSONResponse({"ok": ok, "session": sess.summary()})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def tmux_kill(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        body = await request.json()
        try:
            ok = await sess.tmux_kill_session(str(body.get("name", "")))
            return JSONResponse(
                {"ok": ok, "session": sess.summary(), "tmux_status": sess.tmux_status}
            )
        except (ValueError, RuntimeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def tmux_rename(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        body = await request.json()
        old_name = str(body.get("old_name", "")).strip()
        new_name = str(body.get("new_name", "")).strip()
        try:
            ok = await sess.tmux_rename_session(old_name, new_name)
        except (ValueError, RuntimeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        for s in list(manager.sessions.values()):
            if (
                s.profile.id == sess.profile.id
                and not s.open_as_shell
                and s.tmux_config.enabled
                and s.tmux_config.session_name.strip() == old_name
            ):
                s.tmux_config.session_name = new_name
                await s._emit_state()
        manager._persist_blueprint()
        return JSONResponse(
            {
                "ok": ok,
                "session": sess.summary(),
                "sessions": manager.list_sessions(),
                "tmux_status": sess.tmux_status,
            }
        )

    async def tmux_mouse(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        body = await request.json()
        ok = await sess.tmux_set_mouse(bool(body.get("enabled", True)))
        return JSONResponse({"ok": ok, "session": sess.summary()})

    async def tmux_action(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        body = await request.json()
        await sess.send_tmux_quick_action(str(body.get("action", "")))
        return JSONResponse({"ok": True})

    async def search_session_history(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        body = await request.json()
        query = str(body.get("query", ""))
        if not query:
            return JSONResponse({"error": "Search query is required."}, status_code=400)
        case_sensitive = bool(body.get("case_sensitive", False))
        use_regex = bool(body.get("regex", False))
        try:
            max_lines = int(body.get("max_lines", 10000))
        except (TypeError, ValueError):
            max_lines = 10000

        ok, captured, err = await sess.capture_tmux_history(lines=max_lines)
        if not ok:
            return JSONResponse({"supported": False, "error": err})
        try:
            res = search_history_text(
                captured,
                query=query,
                case_sensitive=case_sensitive,
                use_regex=use_regex,
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(
            {
                "supported": True,
                "source": "tmux",
                "session_name": sess.tmux_config.session_name,
                **res,
            }
        )

    async def jump_session_history(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        body = await request.json()
        try:
            offset = int(body.get("offset_from_bottom", 0))
        except (TypeError, ValueError):
            offset = 0
        query = str(body.get("query", ""))
        use_regex = bool(body.get("regex", False))
        ok, err = await sess.jump_tmux_history(
            offset_from_bottom=offset, query=query, use_regex=use_regex
        )
        if not ok:
            return JSONResponse({"error": err or "Jump failed."}, status_code=400)
        return JSONResponse({"ok": True})

    async def exit_session_copy_mode(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        ok = await sess.exit_tmux_copy_mode()
        return JSONResponse({"ok": ok})

    async def upload_image(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        data = await request.body()
        if not data or len(data) > ImageUploadPolicy.MAX_UPLOAD_BYTES:
            return JSONResponse({"error": "Image size must be between 1B and 8MB."}, status_code=400)
        ext = request.headers.get("x-image-ext", "png")
        try:
            remote_path = await sess.upload_image(data, file_extension=ext)
            prefs = store.load_preferences()
            inserted = ImageUploadPolicy.format_inserted_paths([remote_path], prefs.image_path_format)
            if request.query_params.get("insert", "1") == "1" and inserted:
                await sess.write_input(inserted.encode("utf-8"))
            return JSONResponse({"remote_path": remote_path, "inserted_text": inserted})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def sftp_list(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        path = request.query_params.get("path", "")
        try:
            res = await sess.sftp_list_dir(path)
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def sftp_upload(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        remote_dir = request.query_params.get("path", "")
        filename = request.query_params.get("filename", "")
        cl_header = request.headers.get("content-length", "")
        if cl_header:
            try:
                if int(cl_header) > MAX_SFTP_UPLOAD_BYTES:
                    return JSONResponse({"error": "File exceeds 512 MB upload limit."}, status_code=400)
            except ValueError:
                pass
        try:
            res = await sess.sftp_upload_stream(remote_dir, filename, request.stream())
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def sftp_download(request: Request) -> Response:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        remote_path = request.query_params.get("path", "")
        try:
            filename, size, stream_gen = await sess.sftp_open_download(remote_path)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        headers = {
            "Content-Disposition": _build_content_disposition(filename),
            "Content-Length": str(size),
            "Cache-Control": "no-store, max-age=0",
        }
        return StreamingResponse(
            stream_gen,
            media_type="application/octet-stream",
            headers=headers,
        )

    async def sftp_mkdir(request: Request) -> JSONResponse:
        sess = manager.get(request.path_params["session_id"])
        if sess is None:
            return JSONResponse({"error": "Session not found."}, status_code=404)
        if sess.state != "live":
            return JSONResponse({"error": "Current tab is not connected."}, status_code=400)
        body = await request.json()
        try:
            res = await sess.sftp_mkdir(str(body.get("path", "")), str(body.get("name", "")))
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def set_voice_api_key(request: Request) -> JSONResponse:
        body = await request.json()
        api_key = str(body.get("api_key", "")).strip()
        if not api_key:
            return JSONResponse({"error": "API key cannot be empty."}, status_code=400)
        keyring_saved = cred_vault.set_password(VOICE_API_KEY_ACCOUNT, api_key)
        return JSONResponse({"voice_has_api_key": True, "keyring_saved": keyring_saved})

    async def delete_voice_api_key(_request: Request) -> JSONResponse:
        cred_vault.delete_password(VOICE_API_KEY_ACCOUNT)
        return JSONResponse({"voice_has_api_key": False})

    async def transcribe_voice(request: Request) -> JSONResponse:
        audio_bytes = await request.body()
        if not audio_bytes or len(audio_bytes) > MAX_VOICE_BYTES:
            return JSONResponse(
                {"error": "Audio size must be between 1B and 20MB."}, status_code=400
            )
        prefs = store.load_preferences()
        api_key = cred_vault.get_password(VOICE_API_KEY_ACCOUNT) or ""
        if prefs.voice_provider != "custom" and not api_key.strip():
            return JSONResponse(
                {"error": "Voice API key not configured.", "code": "VOICE_KEY_MISSING"},
                status_code=400,
            )
        filename = request.headers.get("x-audio-filename", "voice.wav")
        content_type = request.headers.get("content-type", "audio/wav")
        try:
            raw_text = await asyncio.to_thread(
                transcribe_audio,
                audio_bytes,
                filename,
                content_type,
                base_url=prefs.voice_base_url,
                model=prefs.voice_model,
                api_key=api_key,
                prompt=prefs.voice_prompt,
            )
            final_text = raw_text
            polished = False
            if raw_text and prefs.voice_polish_enabled and prefs.voice_polish_model.strip():
                final_text, polished = await asyncio.to_thread(
                    polish_transcript,
                    raw_text,
                    base_url=prefs.voice_base_url,
                    polish_model=prefs.voice_polish_model,
                    api_key=api_key,
                    hotwords=prefs.voice_prompt,
                )
            return JSONResponse(
                {"text": final_text, "raw_text": raw_text, "polished": polished}
            )
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def get_update_status(request: Request) -> JSONResponse:
        force = request.query_params.get("force", "0") in ("1", "true", "yes")
        status = await asyncio.to_thread(update_manager.check_now, force)
        return JSONResponse(status)

    async def perform_update_upgrade(_request: Request) -> JSONResponse:
        ok, output = await asyncio.to_thread(update_manager.run_pip_upgrade)
        return JSONResponse({"ok": ok, "output": output, "can_restart": ok})

    async def restart_after_update(request: Request) -> JSONResponse:
        try:
            update_manager.spawn_restarted_instance(data_dir=data_dir)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        srv = getattr(request.app.state, "uvicorn_server", None)
        if srv is not None:
            loop = asyncio.get_running_loop()
            loop.call_later(0.25, setattr, srv, "should_exit", True)
        return JSONResponse({"ok": True})

    async def session_ws(websocket: WebSocket) -> None:
        if not _is_valid_localhost_origin(websocket.headers.get("origin")):
            await websocket.close(code=4003)
            return
        qtoken = websocket.query_params.get("token", "")
        ctoken = websocket.cookies.get(COOKIE_NAME, "")
        if not (
            (qtoken and secrets.compare_digest(qtoken, token))
            or (ctoken and secrets.compare_digest(ctoken, token))
        ):
            await websocket.close(code=4003)
            return

        sid = websocket.path_params["session_id"]
        sess = manager.get(sid)
        if sess is None:
            await websocket.close(code=4004)
            return

        await websocket.accept()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=512)

        async def on_event(evt: dict[str, Any]) -> None:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            await queue.put(evt)

        sess.subscribe(on_event)
        try:
            replay = sess.replay_bytes_b64()
            if replay:
                await websocket.send_json({"type": "output", "data": replay})
            await websocket.send_json({"type": "state", "session": sess.summary()})

            async def sender() -> None:
                while True:
                    evt = await queue.get()
                    await websocket.send_json(evt)

            async def receiver() -> None:
                while True:
                    msg = await websocket.receive_text()
                    payload = json.loads(msg)
                    mtype = payload.get("type")
                    if mtype == "input":
                        raw = str(payload.get("data", ""))
                        if raw:
                            await sess.write_input(raw.encode("utf-8"))
                    elif mtype == "input_b64":
                        raw_b64 = str(payload.get("data", ""))
                        if raw_b64:
                            await sess.write_input(base64.b64decode(raw_b64))
                    elif mtype == "resize":
                        cols = int(payload.get("cols", 100))
                        rows = int(payload.get("rows", 32))
                        await sess.resize(cols, rows)

            sender_task = asyncio.create_task(sender())
            receiver_task = asyncio.create_task(receiver())
            done, pending = await asyncio.wait(
                {sender_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        except WebSocketDisconnect:
            pass
        finally:
            sess.unsubscribe(on_event)

    routes = [
        Route("/", index, methods=["GET"]),
        Route("/favicon.ico", favicon, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/shutdown", shutdown_server, methods=["POST"]),
        Route("/api/bootstrap", bootstrap, methods=["GET"]),
        Route("/api/hosts", create_host, methods=["POST"]),
        Route("/api/hosts/{host_id}", update_host, methods=["PUT"]),
        Route("/api/hosts/{host_id}", delete_host, methods=["DELETE"]),
        Route("/api/hosts/{host_id}/password", forget_host_password, methods=["DELETE"]),
        Route("/api/keys/generate", generate_key, methods=["POST"]),
        Route("/api/keys/import", import_key, methods=["POST"]),
        Route("/api/keys/{key_id}", delete_key, methods=["DELETE"]),
        Route("/api/keys/{key_id}/deploy", deploy_key, methods=["POST"]),
        Route("/api/snippets", create_snippet, methods=["POST"]),
        Route("/api/snippets/{snippet_id}", update_snippet, methods=["PUT"]),
        Route("/api/snippets/{snippet_id}", delete_snippet, methods=["DELETE"]),
        Route("/api/preferences", update_preferences, methods=["PUT"]),
        Route("/api/sessions", list_sessions, methods=["GET"]),
        Route("/api/sessions", create_session, methods=["POST"]),
        Route("/api/sessions/reorder", reorder_sessions, methods=["POST"]),
        Route("/api/sessions/restore-workspace", restore_workspace, methods=["POST"]),
        Route("/api/sessions/{session_id}", close_session, methods=["DELETE"]),
        Route("/api/sessions/{session_id}/reconnect", reconnect_session, methods=["POST"]),
        Route("/api/sessions/{session_id}/tofu/approve", approve_tofu, methods=["POST"]),
        Route("/api/sessions/{session_id}/tofu/cancel", cancel_tofu, methods=["POST"]),
        Route("/api/sessions/{session_id}/probe", probe_session, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/refresh", tmux_refresh, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/switch", tmux_switch, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/new", tmux_new, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/kill", tmux_kill, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/rename", tmux_rename, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/mouse", tmux_mouse, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/action", tmux_action, methods=["POST"]),
        Route("/api/sessions/{session_id}/tmux/exit-copy-mode", exit_session_copy_mode, methods=["POST"]),
        Route("/api/sessions/{session_id}/search-history", search_session_history, methods=["POST"]),
        Route("/api/sessions/{session_id}/search-history/jump", jump_session_history, methods=["POST"]),
        Route("/api/sessions/{session_id}/upload-image", upload_image, methods=["POST"]),
        Route("/api/sessions/{session_id}/sftp/list", sftp_list, methods=["GET"]),
        Route("/api/sessions/{session_id}/sftp/upload", sftp_upload, methods=["POST"]),
        Route("/api/sessions/{session_id}/sftp/download", sftp_download, methods=["GET"]),
        Route("/api/sessions/{session_id}/sftp/mkdir", sftp_mkdir, methods=["POST"]),
        Route("/api/voice/api-key", set_voice_api_key, methods=["PUT"]),
        Route("/api/voice/api-key", delete_voice_api_key, methods=["DELETE"]),
        Route("/api/voice/transcribe", transcribe_voice, methods=["POST"]),
        Route("/api/update/status", get_update_status, methods=["GET"]),
        Route("/api/update/upgrade", perform_update_upgrade, methods=["POST"]),
        Route("/api/update/restart", restart_after_update, methods=["POST"]),
        Route("/api/workspace-blueprint", clear_workspace_blueprint, methods=["DELETE"]),
        WebSocketRoute("/ws/sessions/{session_id}", session_ws),
        Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(LocalAuthMiddleware, auth_token=token)
    app.state.auth_token = token
    app.state.manager = manager
    app.state.store = store
    return app
