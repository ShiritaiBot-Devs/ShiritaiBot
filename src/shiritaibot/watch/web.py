import hashlib
import hmac
import json

from fastapi import HTTPException, Request

from shiritaibot.watch.models import Observation


def register_watch_routes(api, runtime, protected):
    @api.get("/api/watch", dependencies=protected)
    async def listing():
        return await runtime.watch.list()

    @api.post("/api/watch/hook/{key}")
    async def hook(key: str, request: Request):
        auth = request.headers.get("authorization", "")
        token = (
            auth[7:]
            if auth.lower().startswith("bearer ")
            else (request.query_params.get("key") or request.query_params.get("token", ""))
        )
        manager = runtime.watch
        row = await manager.store.get("watch", key)
        if (
            not row
            or not token
            or not manager.accepts_hook(row)
            or not hmac.compare_digest(
                hashlib.sha256(token.encode()).hexdigest(), row.get("token_hash", "")
            )
        ):
            raise HTTPException(403)
        if not manager.cfg.enabled:
            raise HTTPException(503)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 65536:
                raise HTTPException(413)
            body.extend(chunk)
        try:
            data = json.loads(body) if body else {}
        except (ValueError, UnicodeError, RecursionError):
            raise HTTPException(400, "expected JSON") from None
        obs = Observation(
            data=data if isinstance(data, dict) else {"body": data}, default_triggered=True
        )
        receipt = request.headers.get("Idempotency-Key") or request.headers.get(
            "X-GitHub-Delivery", ""
        )
        try:
            result = await manager.check(
                key,
                obs=obs,
                request_id=receipt,
                token=token,
                expected_version=row.get("definition_version", 1),
            )
        except PermissionError:
            raise HTTPException(403) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {
            "accepted": bool(result and result["status"] in {"active", "fired"}),
            "pending_semantic": result.get("pending_semantic", 0) if result else 0,
        }

    @api.post("/api/watch/{key}/{action}", dependencies=protected)
    async def action(key: str, action: str):
        manager = runtime.watch
        try:
            row = await manager.get(key)
            if action == "reset-token":
                return await manager.reset_token(key)
            if action == "check":
                return await manager.check(key)
            if action in {"pause", "delete"}:
                return await manager.admin_stop(key, cancel=action == "delete")
            if action != "resume":
                raise HTTPException(404)
            return await manager.update(key, {}, await manager.ctx(row), "active")
        except KeyError:
            raise HTTPException(404) from None
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from None
