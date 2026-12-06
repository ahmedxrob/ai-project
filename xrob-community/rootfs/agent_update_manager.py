"""Secure, per-agent plugin updater. It never modifies app/core files."""
from __future__ import annotations

import ast
import hashlib
import os
import re
import tempfile
from pathlib import Path, PurePosixPath
from typing import Callable, Any
from urllib.parse import urljoin, urlsplit

import httpx


_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")
MAX_MANIFEST_BYTES = 128 * 1024
MAX_PLUGIN_BYTES = 512 * 1024


class AgentUpdateError(RuntimeError):
    """An update source, metadata, or plugin validation error."""


def _version_tuple(value: str) -> tuple[int, int, int]:
    match = _VERSION_RE.fullmatch(str(value or "").strip())
    if not match:
        raise AgentUpdateError("Bot versions must use stable semantic version format, for example 1.2.3.")
    return tuple(int(part) for part in match.groups())


def validate_manifest_url(value: str) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise AgentUpdateError("Bot update manifest must be a public HTTPS URL without embedded credentials.")
    try:
        port = parsed.port
    except ValueError:
        raise AgentUpdateError("Bot update manifest URL has an invalid port.") from None
    if port not in (None, 443):
        raise AgentUpdateError("Bot update manifest must use standard HTTPS (port 443).")
    return url


class AgentUpdateManager:
    """Checks and atomically installs one Python agent module from a signed-by-hash manifest.

    The manifest and plugin source must be hosted on the same HTTPS hostname.
    SHA-256 protects the file from corruption or an unexpected source response;
    the manifest host itself must be a source the administrator trusts.
    """

    def __init__(self, manifest_url: str, app_version: str) -> None:
        self.manifest_url = validate_manifest_url(manifest_url)
        self.app_version = str(app_version or "0.0.0")

    async def _fetch(self, url: str, limit: int, expected_host: str | None = None) -> tuple[bytes, str]:
        try:
            async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
                response = await client.get(url)
                response.raise_for_status()
                final_url = str(response.url)
                final = urlsplit(final_url)
                try:
                    final_port = final.port
                except ValueError:
                    raise AgentUpdateError("Update server returned a URL with an invalid port.") from None
                if final.scheme != "https" or not final.hostname or final.username or final.password or final_port not in (None, 443):
                    raise AgentUpdateError("Update server redirected away from standard HTTPS. The download was blocked.")
                if expected_host and final.hostname.casefold() != expected_host.casefold():
                    raise AgentUpdateError("The update file or manifest must stay on its configured HTTPS host.")
                content = response.content
                if len(content) > limit:
                    raise AgentUpdateError("The update file is larger than the allowed size.")
                return content, final_url
        except AgentUpdateError:
            raise
        except httpx.HTTPStatusError as exc:
            raise AgentUpdateError(f"Update server returned HTTP {exc.response.status_code}.") from None
        except httpx.HTTPError as exc:
            raise AgentUpdateError(f"Could not reach the update server ({type(exc).__name__}).") from None

    async def _manifest_entry(self, kind: str) -> tuple[dict[str, Any] | None, str]:
        if not self.manifest_url:
            return None, "Set a Bot Update Manifest URL in Settings to enable bot-only updates."
        configured_host = urlsplit(self.manifest_url).hostname
        content, final_url = await self._fetch(self.manifest_url, MAX_MANIFEST_BYTES, configured_host)
        try:
            import json
            manifest = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AgentUpdateError("The update manifest is not valid UTF-8 JSON.") from None
        if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
            raise AgentUpdateError("Unsupported bot update manifest format (expected schema_version 1).")
        agents = manifest.get("agents")
        if not isinstance(agents, dict):
            raise AgentUpdateError("The update manifest is missing its agents object.")
        entry = agents.get(kind)
        if entry is None:
            return None, f"No update entry is published for the {kind} bot."
        if not isinstance(entry, dict):
            raise AgentUpdateError(f"The {kind} bot update entry is malformed.")
        version = str(entry.get("version") or "").strip()
        _version_tuple(version)
        filename = str(entry.get("file") or "").strip()
        digest = str(entry.get("sha256") or "").strip()
        file_parts_input = urlsplit(filename)
        safe_path = PurePosixPath(filename)
        if (
            not filename
            or filename.startswith("/")
            or "\\" in filename
            or file_parts_input.scheme
            or file_parts_input.netloc
            or file_parts_input.query
            or file_parts_input.fragment
            or any(part in {"", ".", ".."} for part in safe_path.parts)
        ):
            raise AgentUpdateError(f"The {kind} update entry needs a safe relative plugin file path.")
        if not _SHA256_RE.fullmatch(digest):
            raise AgentUpdateError(f"The {kind} update entry needs a valid SHA-256 checksum.")
        file_url = urljoin(final_url, filename)
        file_parts = urlsplit(file_url)
        manifest_host = urlsplit(final_url).hostname or ""
        if file_parts.scheme != "https" or not file_parts.hostname or file_parts.hostname.casefold() != manifest_host.casefold():
            raise AgentUpdateError("Bot code must be hosted on the same HTTPS domain as the manifest.")
        minimum_app = str(entry.get("min_app_version") or "").strip()
        if minimum_app:
            if _version_tuple(self.app_version) < _version_tuple(minimum_app):
                raise AgentUpdateError(f"This bot update requires app version {minimum_app} or newer.")
        metadata = {
            "kind": kind,
            "version": version,
            "file_url": file_url,
            "sha256": digest.lower(),
            "changelog": str(entry.get("changelog") or "A bot improvement is available.")[:1000],
        }
        return metadata, ""

    async def check(self, kind: str, installed_version: str) -> dict[str, Any]:
        metadata, message = await self._manifest_entry(kind)
        if metadata is None:
            return {
                "configured": bool(self.manifest_url),
                "available": False,
                "installed_version": installed_version,
                "latest_version": None,
                "message": message,
                "changelog": "",
            }
        installed = _version_tuple(installed_version)
        latest = _version_tuple(metadata["version"])
        return {
            "configured": True,
            "available": latest > installed,
            "installed_version": installed_version,
            "latest_version": metadata["version"],
            "message": "A bot-only update is ready." if latest > installed else "This bot is already up to date.",
            "changelog": metadata["changelog"],
        }

    async def install(
        self,
        kind: str,
        installed_version: str,
        target_file: Path,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        metadata, message = await self._manifest_entry(kind)
        if metadata is None:
            raise AgentUpdateError(message or "No update is available.")
        if _version_tuple(metadata["version"]) <= _version_tuple(installed_version):
            raise AgentUpdateError("This bot is already up to date.")
        content, _ = await self._fetch(metadata["file_url"], MAX_PLUGIN_BYTES, urlsplit(metadata["file_url"]).hostname)
        if hashlib.sha256(content).hexdigest() != metadata["sha256"]:
            raise AgentUpdateError("The plugin checksum does not match the manifest. Nothing was installed.")
        try:
            source = content.decode("utf-8")
            tree = ast.parse(source, filename=target_file.name)
            compile(tree, str(target_file), "exec")
        except (UnicodeDecodeError, SyntaxError):
            raise AgentUpdateError("The downloaded bot file is not valid Python. Nothing was installed.") from None

        plugin_kind = ""
        plugin_version = ""
        class_found = False
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Agent":
                class_found = True
                for statement in node.body:
                    if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                        value = statement.value
                        for target in targets:
                            if isinstance(target, ast.Name) and target.id in {"kind", "plugin_version"}:
                                try:
                                    literal = ast.literal_eval(value)
                                except (ValueError, TypeError):
                                    continue
                                if target.id == "kind":
                                    plugin_kind = str(literal)
                                else:
                                    plugin_version = str(literal)
                break
        if not class_found or plugin_kind != kind or plugin_version != metadata["version"]:
            raise AgentUpdateError("The downloaded file does not identify the expected bot and manifest version. Nothing was installed.")

        target_file = target_file.resolve()
        if not target_file.is_file() or target_file.parent.name != "agents":
            raise AgentUpdateError("The target is not an installed agent plugin file.")
        original = target_file.read_bytes()
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
                temp_name = temp.name
            os.replace(temp_name, target_file)
            temp_name = None
            actual_kind, actual_version = reload_plugin(kind)
            if actual_kind != kind or actual_version != metadata["version"]:
                raise AgentUpdateError("The installed plugin did not reload with the expected version.")
        except Exception as exc:
            # Roll back atomically if module reloading/validation fails.
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-rollback-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(original)
                temp.flush()
                os.fsync(temp.fileno())
                rollback_name = temp.name
            os.replace(rollback_name, target_file)
            try:
                reload_plugin(kind)
            except Exception:
                pass
            if isinstance(exc, AgentUpdateError):
                raise
            raise AgentUpdateError(f"The update could not be loaded and was rolled back ({type(exc).__name__}).") from None
        finally:
            if temp_name:
                try:
                    Path(temp_name).unlink(missing_ok=True)
                except OSError:
                    pass

        return {
            "ok": True,
            "kind": kind,
            "previous_version": installed_version,
            "installed_version": metadata["version"],
            "changelog": metadata["changelog"],
        }
