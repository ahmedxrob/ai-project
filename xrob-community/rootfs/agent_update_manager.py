"""Discover and update XROB directly from its fixed GitHub repository.

No sidecar manifest is required. The repository's Git tree is the index, and
bot metadata (kind/version) lives in each bot's canonical Python module.
"""
from __future__ import annotations

import ast
import hashlib
import os
import re
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import httpx


GITHUB_OWNER = "ahmedxrob"
GITHUB_REPOSITORY = "ai-project"
GITHUB_BRANCH = "main"
APP_DIRECTORY = "xrob-community"
GITHUB_API_TREE_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPOSITORY}"
    f"/git/trees/{GITHUB_BRANCH}?recursive=1"
)
GITHUB_RAW_ROOT = (
    f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPOSITORY}"
    f"/{GITHUB_BRANCH}/{APP_DIRECTORY}/"
)
_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_MAX_TREE_BYTES = 7 * 1024 * 1024
_MAX_SOURCE_BYTES = 512 * 1024
_MAX_APP_FILE_BYTES = 2 * 1024 * 1024


class AgentUpdateError(RuntimeError):
    """An update source, metadata, or plugin validation error."""


def version_tuple(value: str) -> tuple[int, int, int]:
    match = _VERSION_RE.fullmatch(str(value or "").strip())
    if not match:
        raise AgentUpdateError("Versions must use stable semantic format, for example 1.2.3.")
    return tuple(int(part) for part in match.groups())


def git_blob_sha(content: bytes) -> str:
    """Return the SHA-1 Git uses for a blob; this matches GitHub tree entries."""
    header = b"blob " + str(len(content)).encode("ascii") + b"\0"
    return hashlib.sha1(header + content).hexdigest()


def _class_metadata(source: bytes, filename: str) -> dict[str, str]:
    try:
        text = source.decode("utf-8")
        tree = ast.parse(text, filename=filename)
        compile(tree, filename, "exec")
    except (UnicodeDecodeError, SyntaxError):
        raise AgentUpdateError(f"{filename} is not valid UTF-8 Python source.") from None

    cls = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Agent"), None)
    if cls is None:
        raise AgentUpdateError(f"{filename} does not define an Agent class.")
    values: dict[str, str] = {}
    for statement in cls.body:
        if isinstance(statement, ast.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, ast.AnnAssign):
            targets, value = [statement.target], statement.value
        else:
            continue
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in {
                "kind", "plugin_version", "display_name", "description", "icon"
            }:
                try:
                    literal = ast.literal_eval(value)
                except (ValueError, TypeError):
                    continue
                if isinstance(literal, (str, int, float)):
                    values[target.id] = str(literal)
    kind = values.get("kind", "").strip()
    version = values.get("plugin_version", "").strip()
    if not _KIND_RE.fullmatch(kind) or kind == "base":
        raise AgentUpdateError(f"{filename} has an invalid Agent.kind value.")
    version_tuple(version)
    values["kind"] = kind
    values["plugin_version"] = version
    values.setdefault("display_name", kind.replace("_", " ").title())
    values.setdefault("description", "A specialist in your XROB Community.")
    values.setdefault("icon", "✧")
    return values


class AgentUpdateManager:
    """Read the repository tree and update one bot without a static manifest."""

    def __init__(self, app_dir: Path, app_version: str) -> None:
        self.app_dir = Path(app_dir).resolve()
        self.app_version = str(app_version or "0.0.0").strip()
        version_tuple(self.app_version)
        self._tree_cache: dict[str, dict[str, Any]] | None = None

    async def _get_json(self, url: str) -> dict[str, Any]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "XROB-Community-Updater",
        }
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False, headers=headers) as client:
                response = await client.get(url)
                response.raise_for_status()
                if len(response.content) > _MAX_TREE_BYTES:
                    raise AgentUpdateError("GitHub returned an unexpectedly large repository tree.")
                payload = response.json()
        except AgentUpdateError:
            raise
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise AgentUpdateError("The configured GitHub repository or branch was not found.") from None
            if exc.response.status_code == 403:
                raise AgentUpdateError("GitHub rate limit or access restriction reached. Try again later.") from None
            raise AgentUpdateError(f"GitHub returned HTTP {exc.response.status_code}.") from None
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentUpdateError(f"Could not read the GitHub repository ({type(exc).__name__}).") from None
        if not isinstance(payload, dict):
            raise AgentUpdateError("GitHub returned an unexpected repository response.")
        return payload

    async def _tree(self, refresh: bool = True) -> dict[str, dict[str, Any]]:
        if not refresh and self._tree_cache is not None:
            return self._tree_cache
        payload = await self._get_json(GITHUB_API_TREE_URL)
        if payload.get("truncated"):
            raise AgentUpdateError("GitHub's repository tree was truncated; no update was attempted.")
        raw_tree = payload.get("tree")
        if not isinstance(raw_tree, list):
            raise AgentUpdateError("GitHub's repository tree is missing its file list.")
        prefix = APP_DIRECTORY + "/"
        tree: dict[str, dict[str, Any]] = {}
        for item in raw_tree:
            if not isinstance(item, dict) or item.get("type") != "blob":
                continue
            path = str(item.get("path") or "")
            if path.startswith(prefix) and isinstance(item.get("sha"), str):
                tree[path[len(prefix):]] = item
        if not tree:
            raise AgentUpdateError(f"The GitHub repository does not contain {APP_DIRECTORY}/.")
        self._tree_cache = tree
        return tree

    async def _raw_file(self, relative_path: str, expected_sha: str, limit: int = _MAX_SOURCE_BYTES) -> bytes:
        pure = PurePosixPath(relative_path)
        if (
            not relative_path
            or relative_path.startswith("/")
            or "\\" in relative_path
            or any(part in {"", ".", ".."} for part in pure.parts)
        ):
            raise AgentUpdateError("GitHub returned an unsafe repository file path.")
        url = GITHUB_RAW_ROOT + quote(relative_path, safe="/")
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "XROB-Community-Updater"}) as client:
                response = await client.get(url)
                response.raise_for_status()
                final = urlsplit(str(response.url))
                if final.scheme != "https" or final.hostname != "raw.githubusercontent.com" or final.username or final.password:
                    raise AgentUpdateError("GitHub redirected the download to an untrusted host. The file was blocked.")
                content = response.content
        except AgentUpdateError:
            raise
        except httpx.HTTPStatusError as exc:
            raise AgentUpdateError(f"GitHub could not download {relative_path} (HTTP {exc.response.status_code}).") from None
        except httpx.HTTPError as exc:
            raise AgentUpdateError(f"Could not download {relative_path} ({type(exc).__name__}).") from None
        if len(content) > limit:
            raise AgentUpdateError(f"{relative_path} is larger than the allowed download size.")
        if git_blob_sha(content) != expected_sha:
            raise AgentUpdateError(f"GitHub content verification failed for {relative_path}. Nothing was installed.")
        return content

    async def _remote_bots(self, tree: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        prefix = "rootfs/agents/"
        candidates = [
            (path, item) for path, item in tree.items()
            if path.startswith(prefix) and path.count("/") == 2 and path.endswith(".py")
            and PurePosixPath(path).name != "__init__.py"
            and not PurePosixPath(path).stem.startswith("_")
        ]
        result: dict[str, dict[str, Any]] = {}
        for path, item in candidates:
            content = await self._raw_file(path, str(item["sha"]), _MAX_SOURCE_BYTES)
            meta = _class_metadata(content, path)
            kind = meta["kind"]
            if kind in result:
                raise AgentUpdateError(f"The GitHub repository contains duplicate bot kind '{kind}'.")
            result[kind] = {
                **meta,
                "repo_path": path,
                "filename": PurePosixPath(path).name,
                "git_sha": str(item["sha"]),
                "content": content,
            }
        return result


    async def check_one(self, kind: str, local: dict[str, Any]) -> dict[str, Any]:
        """Check only the selected installed bot's canonical source file."""
        if not _KIND_RE.fullmatch(kind):
            raise AgentUpdateError("Invalid bot type.")
        tree = await self._tree(refresh=True)
        local_path = Path(local.get("path") or "").resolve()
        agents_dir = (self.app_dir / "agents").resolve()
        if local_path.parent != agents_dir or local_path.suffix != ".py":
            raise AgentUpdateError("The selected bot is not installed from a canonical plugin file.")
        relative_path = f"rootfs/agents/{local_path.name}"
        item = tree.get(relative_path)
        if not item:
            return {
                "kind": kind, "name": str(local.get("name") or kind),
                "icon": str(local.get("icon") or "✧"), "installed": True,
                "installed_version": str(local.get("version") or "0.0.0"),
                "latest_version": None, "available": False, "code_changed": False,
                "status": "removed_upstream",
                "message": "This bot file is not in GitHub anymore. Your installed bot and its data are safe.",
            }
        content = await self._raw_file(relative_path, str(item["sha"]), _MAX_SOURCE_BYTES)
        remote = _class_metadata(content, relative_path)
        if remote["kind"] != kind:
            raise AgentUpdateError("The selected GitHub file now declares a different bot identity. Update blocked.")
        local_version = str(local.get("version") or "0.0.0")
        remote_version = remote["plugin_version"]
        try:
            local_sha = git_blob_sha(local_path.read_bytes())
        except OSError:
            raise AgentUpdateError("The installed bot file could not be read. No update was attempted.") from None
        changed = local_sha != str(item["sha"])
        newer = version_tuple(remote_version) > version_tuple(local_version)
        older = version_tuple(remote_version) < version_tuple(local_version)
        available = changed and not older
        status = "update_available" if available else "remote_older" if older else "up_to_date"
        message = (
            "A newer bot version is available." if available and newer else
            "GitHub code differs but its plugin version was not increased." if available else
            "GitHub version is older; automatic downgrade is blocked." if older else
            "This bot is up to date."
        )
        return {
            "kind": kind, "name": remote.get("display_name", kind), "icon": remote.get("icon", "✧"),
            "installed": True, "installed_version": local_version, "latest_version": remote_version,
            "available": available, "code_changed": changed, "status": status, "message": message,
            "repo_path": relative_path,
        }

    async def download_bot(self, kind: str, preferred_filename: str | None = None) -> dict[str, Any]:
        if not _KIND_RE.fullmatch(kind):
            raise AgentUpdateError("Invalid bot type.")
        tree = await self._tree(refresh=True)
        prefix = "rootfs/agents/"
        candidates = [
            (f"{prefix}{preferred_filename}", tree.get(f"{prefix}{preferred_filename}"))
        ] if preferred_filename else []
        if not candidates or not candidates[0][1]:
            candidates = [
                (path, item) for path, item in tree.items()
                if path.startswith(prefix) and path.count("/") == 2 and path.endswith(".py")
                and PurePosixPath(path).name != "__init__.py"
                and not PurePosixPath(path).stem.startswith("_")
            ]
        for path, item in candidates:
            if not item:
                continue
            content = await self._raw_file(path, str(item["sha"]), _MAX_SOURCE_BYTES)
            meta = _class_metadata(content, path)
            if meta["kind"] == kind:
                return {**meta, "repo_path": path, "filename": PurePosixPath(path).name,
                        "git_sha": str(item["sha"]), "content": content}
            if preferred_filename:
                raise AgentUpdateError("The selected GitHub file now declares a different bot identity. Update blocked.")
        raise AgentUpdateError(f"The {kind} bot is not present in the GitHub repository.")

    async def install(
        self,
        kind: str,
        installed_version: str,
        target_file: Path,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        remote = await self.download_bot(kind, preferred_filename=Path(target_file).name)
        if version_tuple(remote["plugin_version"]) < version_tuple(installed_version):
            raise AgentUpdateError("The GitHub bot version is older than the installed version. Downgrade blocked.")
        target_file = Path(target_file).resolve()
        agents_dir = (self.app_dir / "agents").resolve()
        if target_file.parent != agents_dir or target_file.suffix != ".py" or not target_file.is_file():
            raise AgentUpdateError("The target is not an installed bot source file.")
        if git_blob_sha(target_file.read_bytes()) == remote["git_sha"]:
            raise AgentUpdateError("This bot is already up to date.")
        return await self._write_and_reload(remote, target_file, installed_version, reload_plugin)

    async def install_new(
        self,
        kind: str,
        target_dir: Path,
        reload_new_plugin: Callable[[Path, str], tuple[str, str]],
    ) -> dict[str, Any]:
        remote = await self.download_bot(kind)
        agents_dir = Path(target_dir).resolve()
        filename = remote["filename"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.py", filename):
            raise AgentUpdateError("The new bot has an unsafe Python filename. Installation blocked.")
        target_file = (agents_dir / filename).resolve()
        if target_file.parent != agents_dir or target_file.exists():
            raise AgentUpdateError("A local bot file already uses this filename. Resolve the conflict before installing.")
        metadata = _class_metadata(remote["content"], filename)
        if metadata["kind"] != kind:
            raise AgentUpdateError("The downloaded bot's identity did not match the requested bot.")
        return await self._write_new_and_load(remote, target_file, reload_new_plugin)

    async def _write_and_reload(
        self,
        remote: dict[str, Any],
        target_file: Path,
        previous_version: str,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        content = remote["content"]
        original = target_file.read_bytes()
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
                temp_name = temp.name
            os.replace(temp_name, target_file)
            temp_name = None
            actual_kind, actual_version = reload_plugin(remote["kind"])
            if actual_kind != remote["kind"] or actual_version != remote["plugin_version"]:
                raise AgentUpdateError("The updated bot did not reload with the expected identity and version.")
        except Exception as exc:
            self._restore(target_file, original)
            try:
                reload_plugin(remote["kind"])
            except Exception:
                pass
            if isinstance(exc, AgentUpdateError):
                raise
            raise AgentUpdateError(f"The bot update failed and was rolled back ({type(exc).__name__}).") from None
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
        return {
            "ok": True,
            "kind": remote["kind"],
            "previous_version": previous_version,
            "installed_version": remote["plugin_version"],
            "message": "Bot updated successfully. Other bot modules were left untouched.",
        }

    async def _write_new_and_load(
        self,
        remote: dict[str, Any],
        target_file: Path,
        reload_new_plugin: Callable[[Path, str], tuple[str, str]],
    ) -> dict[str, Any]:
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(remote["content"])
                temp.flush()
                os.fsync(temp.fileno())
                temp_name = temp.name
            os.replace(temp_name, target_file)
            temp_name = None
            actual_kind, actual_version = reload_new_plugin(target_file, remote["kind"])
            if actual_kind != remote["kind"] or actual_version != remote["plugin_version"]:
                raise AgentUpdateError("The new bot did not load with the expected identity and version.")
        except Exception as exc:
            target_file.unlink(missing_ok=True)
            if isinstance(exc, AgentUpdateError):
                raise
            raise AgentUpdateError(f"The new bot could not be loaded; its file was removed ({type(exc).__name__}).") from None
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
        return {
            "ok": True,
            "kind": remote["kind"],
            "installed_version": remote["plugin_version"],
            "filename": target_file.name,
            "message": "New bot installed. Configure its Telegram token to bring it online.",
        }

    @staticmethod
    def _restore(target_file: Path, original: bytes) -> None:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-rollback-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
            temp.write(original)
            temp.flush()
            os.fsync(temp.fileno())
            rollback_name = temp.name
        os.replace(rollback_name, target_file)
