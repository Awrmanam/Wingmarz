"""Adapter for Rebecca's documented administrator HTTP API."""
import asyncio
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

import config
from rebecca_permissions import permissions_are_user_only, standard_user_only_permissions


class RebeccaAPIError(RuntimeError):
    def __init__(self, message, *, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code

    @property
    def definitive(self) -> bool:
        return self.status_code in {400, 401, 403, 422}


class RebeccaConflict(RebeccaAPIError):
    pass


class RebeccaAPI:
    def __init__(self) -> None:
        self.base_url = config.REBECCA_URL.rstrip("/")
        self._token = config.REBECCA_BEARER_TOKEN
        # Created only for the long-lived production event loop. Standalone
        # tests/scripts continue using one-shot clients to avoid cross-loop use.
        self._client: httpx.AsyncClient | None = None
        self._concurrency: asyncio.Semaphore | None = None

    async def open(self, *, max_connections: int = 12) -> None:
        if self._client is not None and not self._client.is_closed:
            return
        cap = max(1, min(int(max_connections), 32))
        self._concurrency = asyncio.Semaphore(cap)
        self._client = httpx.AsyncClient(
            timeout=config.API_TIMEOUT,
            limits=httpx.Limits(
                max_connections=cap,
                max_keepalive_connections=max(1, cap // 2),
            ),
        )

    async def close(self) -> None:
        client, self._client = self._client, None
        self._concurrency = None
        if client is not None and not client.is_closed:
            await client.aclose()


    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Issue a bounded request; retry only safe reads, never mutations.

        Non-idempotent writes (especially user creation, resets and payments)
        must NEVER be retried automatically after an ambiguous network failure.
        """
        verb = str(method).upper()
        attempts = 3 if verb in {"GET", "HEAD"} else 1
        headers = self._headers()
        for attempt in range(attempts):
            try:
                if self._client is None or self._client.is_closed:
                    # Scripts and isolated tests have no shared pool.
                    async with httpx.AsyncClient(timeout=config.API_TIMEOUT) as client:
                        response = await client.request(
                            verb, f"{self.base_url}{path}", headers=headers, **kwargs,
                        )
                else:
                    async with self._concurrency:
                        response = await self._client.request(
                            verb, f"{self.base_url}{path}", headers=headers, **kwargs,
                        )
            except httpx.HTTPError as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.15 * (2 ** attempt))
                    continue
                raise RebeccaAPIError("Rebecca API request failed") from exc
            if (response.status_code in {502, 503, 504}
                    and attempt + 1 < attempts):
                await asyncio.sleep(0.15 * (2 ** attempt))
                continue
            if response.status_code < 200 or response.status_code >= 300:
                raise RebeccaAPIError(
                    f"Rebecca API request failed (HTTP {response.status_code})",
                    status_code=response.status_code,
                )
            if response.status_code == 204 or not response.content:
                return {}
            try:
                return response.json()
            except ValueError as exc:
                raise RebeccaAPIError("Rebecca returned an invalid response") from exc
        raise RebeccaAPIError("Rebecca API read failed after bounded retries")

    def verify_admin(self, admin: Dict[str, Any], username: str, telegram_id: int, *,
                     data_limit: Optional[int], expire: Optional[int], users_limit: Optional[int],
                     services: list[int], max_data_limit_per_user: int | None = None) -> Dict[str, Any]:
        if admin.get("username") != username or admin.get("role") != "standard":
            raise RebeccaAPIError("Rebecca admin verification failed")
        if str(admin.get("status", "")).lower() != "active":
            raise RebeccaAPIError("Rebecca admin is not active")
        if admin.get("telegram_id") is not None and int(admin["telegram_id"]) != int(telegram_id):
            raise RebeccaAPIError("Rebecca Telegram identity verification failed")
        for key, expected in (("data_limit", data_limit), ("expire", expire), ("users_limit", users_limit)):
            if key in admin and admin[key] != expected:
                raise RebeccaAPIError(f"Rebecca {key} verification failed")
        if "services" in admin:
            returned = {int(item.get("id")) if isinstance(item, dict) else int(item) for item in admin["services"]}
            if not set(services).issubset(returned):
                raise RebeccaAPIError("Rebecca services verification failed")
        # Rebecca's upstream Standard defaults currently expose Hosts. Wingmarz
        # therefore always sends and verifies an explicit user-only profile.
        if "permissions" in admin:
            if not permissions_are_user_only(
                admin.get("permissions"),
                max_data_limit_per_user=max_data_limit_per_user,
            ):
                raise RebeccaAPIError("Rebecca admin permissions verification failed")
        elif max_data_limit_per_user is not None:
            # Never claim enforcement if a capped admin's permissions cannot
            # be verified from Rebecca's response/readback.
            raise RebeccaAPIError("Rebecca did not expose per-user cap permissions")
        return admin

    async def create_admin_verified(
        self, username: str, password: str, telegram_id: int, *,
        data_limit: Optional[int], expire: Optional[int], users_limit: Optional[int],
        services: list[int],
        max_data_limit_per_user: int | None = None,
    ) -> Dict[str, Any]:
        payload = {
            "username": username,
            "password": password,
            "role": "standard",
            "permissions": standard_user_only_permissions(),
            "telegram_id": telegram_id,
            "data_limit": data_limit,
            "expire": expire,
            "users_limit": users_limit,
            "services": services,
        }
        if max_data_limit_per_user is not None:
            payload["permissions"] = standard_user_only_permissions(
                max_data_limit_per_user=max_data_limit_per_user,
            )
        try:
            async with httpx.AsyncClient(timeout=config.API_TIMEOUT) as client:
                response = await client.post(
                    f"{self.base_url}/api/admin", headers=self._headers(), json=payload
                )
        except httpx.HTTPError as exc:
            # Never include headers/token or the password-bearing request in errors.
            raise RebeccaAPIError("Rebecca admin creation request failed") from exc
        if response.status_code == 409:
            raise RebeccaConflict("Rebecca username already exists")
        if response.status_code not in (200, 201):
            raise RebeccaAPIError(f"Rebecca admin creation failed (HTTP {response.status_code})", status_code=response.status_code)
        try:
            admin = response.json()
        except ValueError as exc:
            raise RebeccaAPIError("Rebecca returned an invalid admin response") from exc
        admin = admin.get("admin", admin) if isinstance(admin, dict) else {}
        if max_data_limit_per_user is not None and "permissions" not in admin:
            # A single readback after POST is safe and avoids declaring an
            # unenforced per-user restriction successful.
            found = await self.find_admin(username)
            if not found:
                raise RebeccaAPIError("Rebecca per-user cap could not be verified")
            admin = found
        return self.verify_admin(
            admin, username, telegram_id,
            data_limit=data_limit, expire=expire, users_limit=users_limit,
            services=services, max_data_limit_per_user=max_data_limit_per_user,
        )

    async def enforce_standard_user_only(self, username: str) -> Dict[str, Any]:
        """Downgrade to Standard without accidentally removing an existing cap."""
        username = str(username or "").strip()
        if not username:
            raise RebeccaAPIError("Rebecca admin username is required")
        current = await self.find_admin(username)
        if not current:
            raise RebeccaAPIError("Rebecca admin was not found")
        current_permissions = current.get("permissions")
        if not isinstance(current_permissions, dict) or not isinstance(current_permissions.get("users"), dict):
            raise RebeccaAPIError("Cannot safely preserve existing Rebecca admin user limits")
        users = current_permissions["users"]
        cap = users.get("max_data_limit_per_user")
        if cap is not None:
            try:
                cap = int(cap)
                if cap <= 0:
                    cap = None
            except (TypeError, ValueError):
                raise RebeccaAPIError("Rebecca existing per-user cap is invalid")
        data = await self._request(
            "PUT",
            f"/api/admin/{quote(username, safe='')}",
            json={
                "role": "standard",
                "permissions": standard_user_only_permissions(
                    max_data_limit_per_user=cap,
                ),
            },
        )
        admin = data.get("admin", data) if isinstance(data, dict) else {}
        if not isinstance(admin, dict) or admin.get("username") != username or admin.get("role") != "standard":
            raise RebeccaAPIError("Rebecca admin permission update verification failed")
        if "permissions" not in admin and cap is not None:
            reread = await self.find_admin(username)
            if not reread:
                raise RebeccaAPIError("Rebecca user cap update could not be verified")
            admin = reread
        if "permissions" in admin and not permissions_are_user_only(
            admin.get("permissions"), max_data_limit_per_user=cap,
        ):
            raise RebeccaAPIError("Rebecca admin permission update verification failed")
        if cap is not None and "permissions" not in admin:
            raise RebeccaAPIError("Rebecca user cap update could not be verified")
        return admin

    async def find_admin(self, username: str) -> Optional[Dict[str, Any]]:
        """Find an exact username through Rebecca's documented admin list."""
        data = await self._request("GET", "/api/admins", params={"username": username})
        admins = data.get("admins", data) if isinstance(data, dict) else data
        for admin in admins if isinstance(admins, list) else []:
            if isinstance(admin, dict) and admin.get("username") == username:
                return admin
        return None

    async def discover_services_for_user(self, username: str) -> Any:
        """Read one Rebecca user for local service discovery.

        This method is deliberately read-only. It owns the provider-specific
        endpoint and URL encoding while the catalog layer validates the response
        schema and translates it into provider-independent service records.
        """
        requested = str(username or "").strip()
        if not requested:
            raise RebeccaAPIError("Rebecca discovery username is required")
        return await self._request("GET", f"/api/user/{quote(requested, safe='')}")

    async def update_admin_fields(self, username: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Update supported Rebecca admin fields and return the verified response."""
        username = str(username or "").strip()
        if not username:
            raise RebeccaAPIError("Rebecca admin username is required")
        if not isinstance(payload, dict) or not payload:
            raise RebeccaAPIError("Rebecca admin update payload is required")
        data = await self._request(
            "PUT",
            f"/api/admin/{quote(username, safe='')}",
            json=payload,
        )
        admin = data.get("admin", data) if isinstance(data, dict) else {}
        if not isinstance(admin, dict) or admin.get("username") != username:
            raise RebeccaAPIError("Rebecca admin update verification failed")
        return admin

    async def get_admin_users_summary(self, username: str, *, limit: int = 1) -> Dict[str, Any]:
        """Return Rebecca's admin-scoped user summary/counts."""
        username = str(username or "").strip()
        if not username:
            raise RebeccaAPIError("Rebecca admin username is required")
        data = await self._request(
            "GET",
            "/api/users",
            params={"admin": username, "limit": max(1, min(int(limit), 100)), "sort": "username"},
        )
        if not isinstance(data, dict):
            raise RebeccaAPIError("Rebecca returned invalid admin user summary")
        return data

    async def get_subscription_settings_bundle(self) -> Dict[str, Any]:
        data = await self._request("GET", "/api/settings/subscriptions")
        if not isinstance(data, dict):
            raise RebeccaAPIError("Rebecca returned invalid subscription settings")
        return data

    async def get_admin_subscription_settings(self, username: str) -> Dict[str, Any]:
        username = str(username or "").strip()
        bundle = await self.get_subscription_settings_bundle()
        admins = bundle.get("admins", [])
        for item in admins if isinstance(admins, list) else []:
            if isinstance(item, dict) and item.get("username") == username:
                return item
        # Fall back to the admin record because recent Rebecca versions expose
        # these fields on /api/admins as well.
        admin = await self.find_admin(username)
        if not admin:
            raise RebeccaAPIError("Rebecca admin subscription settings not found", status_code=404)
        return {
            "id": admin.get("id"),
            "username": username,
            "subscription_domain": admin.get("subscription_domain"),
            "subscription_settings": admin.get("subscription_settings") or {},
        }

    async def update_admin_subscription_settings(
        self,
        admin_id: int,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        if int(admin_id) <= 0:
            raise RebeccaAPIError("Rebecca admin id is required")
        if not isinstance(payload, dict) or not payload:
            raise RebeccaAPIError("Rebecca subscription update payload is required")
        data = await self._request(
            "PUT",
            f"/api/settings/subscriptions/admins/{int(admin_id)}",
            json=payload,
        )
        if not isinstance(data, dict):
            raise RebeccaAPIError("Rebecca returned invalid admin subscription settings")
        return data

    async def reset_admin_usage(self, username: str) -> Dict[str, Any]:
        username = str(username or "").strip()
        if not username:
            raise RebeccaAPIError("Rebecca admin username is required")
        data = await self._request(
            "POST",
            f"/api/admin/usage/reset/{quote(username, safe='')}",
        )
        return data if isinstance(data, dict) else {}

    async def get_admin_usage(self, username: str) -> int:
        """Return Rebecca's effective usage, whose official response is a JSON integer."""
        data = await self._request("GET", f"/api/admin/usage/{quote(username, safe='')}")
        # Tolerate the older single numeric wrapper, but never coerce malformed data.
        if isinstance(data, dict) and set(data) == {"usage"}:
            data = data["usage"]
        if isinstance(data, bool) or not isinstance(data, int) or data < 0:
            raise RebeccaAPIError("Rebecca returned invalid admin usage")
        return data

    async def disable_admin(self, username: str, reason: str) -> Dict[str, Any]:
        data = await self._request(
            "POST", f"/api/admin/{quote(username, safe='')}/disable", json={"reason": reason}
        )
        return data if isinstance(data, dict) else {}

    async def enable_admin(self, username: str) -> Dict[str, Any]:
        data = await self._request("POST", f"/api/admin/{quote(username, safe='')}/enable")
        return data if isinstance(data, dict) else {}

    async def delete_admin(self, username: str) -> bool:
        await self._request("DELETE", f"/api/admin/{quote(username, safe='')}")
        return True

    async def health_check(self) -> bool:
        """Read-only provider health check with pooled connection."""
        try:
            await self._request("GET", "/api/admin")
            return True
        except RebeccaAPIError:
            return False

    async def list_admins(self) -> list[Dict[str, Any]]:
        """Return admins through Rebecca's official read-only list route."""
        data = await self._request("GET", "/api/admins")
        admins = data.get("admins", data) if isinstance(data, dict) else data
        if not isinstance(admins, list):
            raise RebeccaAPIError("Rebecca returned invalid administrator list")
        return [item for item in admins if isinstance(item, dict)]



rebecca_api = RebeccaAPI()
