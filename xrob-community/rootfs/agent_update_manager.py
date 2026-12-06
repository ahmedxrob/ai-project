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

    async def check_all(self, local_agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
        tree = await self._tree(refresh=True)
        remote_bots = await self._remote_bots(tree)
        local_kinds = set(local_agents)
        remote_kinds = set(remote_bots)
        bot_results: list[dict[str, Any]] = []

        for kind in sorted(local_kinds | remote_kinds):
            local = local_agents.get(kind)
            remote = remote_bots.get(kind)
            if local and remote:
                local_path = Path(local["path"]).resolve()
                try:
                    local_sha = git_blob_sha(local_path.read_bytes())
                except OSError:
                    local_sha = ""
                changed = bool(local_sha and local_sha != remote["git_sha"])
                local_version = str(local.get("version") or "0.0.0")
                remote_version = remote["plugin_version"]
                newer = version_tuple(remote_version) > version_tuple(local_version)
                older = version_tuple(remote_version) < version_tuple(local_version)
                available = changed and not older
                status = "update_available" if available else "remote_older" if older else "up_to_date"
                note = (
                    "Bot code has changed in GitHub." if available and newer else
                    "GitHub code differs but its version was not increased." if available else
                    "GitHub version is older; automatic downgrade is blocked." if older else
                    "This bot is up to date."
                )
                bot_results.append({
                    "kind": kind, "name": remote["display_name"], "icon": remote["icon"],
                    "installed": True, "installed_version": local_version,
                    "latest_version": remote_version, "available": available,
                    "code_changed": changed, "status": status, "message": note,
                    "repo_path": remote["repo_path"],
                })
            elif remote:
                bot_results.append({
                    "kind": kind, "name": remote["display_name"], "icon": remote["icon"],
                    "installed": False, "installed_version": None,
                    "latest_version": remote["plugin_version"], "available": True,
                    "code_changed": True, "status": "new_bot", "message": "A new bot is available in the repository.",
                    "repo_path": remote["repo_path"],
                })
            else:
                bot_results.append({
                    "kind": kind, "name": str(local.get("name") or kind), "icon": str(local.get("icon") or "✧"),
                    "installed": True, "installed_version": str(local.get("version") or "0.0.0"),
                    "latest_version": None, "available": False,
                    "code_changed": False, "status": "removed_upstream",
                    "message": "This bot is no longer in GitHub. The local bot and its data were kept safe.",
                    "repo_path": None,
                })

        app_file_changes = await self._compare_app_files(tree)
        remote_app_version = await self._remote_app_version(tree)
        local_app_version = self.app_version
        version_newer = version_tuple(remote_app_version) > version_tuple(local_app_version)
        version_older = version_tuple(remote_app_version) < version_tuple(local_app_version)
        app_available = version_newer or bool(app_file_changes and not version_older)
        app_message = (
            f"XROB Community v{remote_app_version} is available. Rebuild the Home Assistant app to apply it."
            if version_newer else
            "App files differ in GitHub, but the app version was not increased. Review the release before rebuilding."
            if app_file_changes and not version_older else
            "The GitHub branch is older than this installation; no app downgrade will be offered."
            if version_older else
            "The app is up to date."
        )
        return {
            "ok": True,
            "source": {
                "repository": f"{GITHUB_OWNER}/{GITHUB_REPOSITORY}",
                "branch": GITHUB_BRANCH,
                "directory": APP_DIRECTORY,
            },
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
            "app": {
                "installed_version": local_app_version,
                "latest_version": remote_app_version,
                "available": app_available,
                "requires_rebuild": app_available,
                "files_changed": app_file_changes,
                "message": app_message,
            },
            "bots": bot_results,
            "summary": {
                "bot_updates": sum(1 for x in bot_results if x["status"] == "update_available"),
                "new_bots": sum(1 for x in bot_results if x["status"] == "new_bot"),
                "removed_bots": sum(1 for x in bot_results if x["status"] == "removed_upstream"),
                "app_update": app_available,
            },
        }

    async def _compare_app_files(self, tree: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
        remote_paths = {
            path for path in tree
            if path.startswith("rootfs/") and not path.startswith("rootfs/agents/")
        }
        local_paths: set[str] = set()
        for item in self.app_dir.rglob("*"):
            if not item.is_file() or "__pycache__" in item.parts:
                continue
            relative = item.relative_to(self.app_dir).as_posix()
            if relative.startswith("agents/") or relative.startswith("."):
                continue
            local_paths.add("rootfs/" + relative)
        changes: list[dict[str, str]] = []
        for path in sorted(remote_paths | local_paths):
            remote = tree.get(path)
            local_path = self.app_dir / path[len("rootfs/"):] if path.startswith("rootfs/") else None
            if remote is None:
                changes.append({"path": path, "status": "removed_upstream"})
            elif local_path is None or not local_path.is_file():
                changes.append({"path": path, "status": "new_in_repository"})
            else:
                try:
                    local_content = local_path.read_bytes()
                except OSError:
                    local_content = b""
                if len(local_content) > _MAX_APP_FILE_BYTES:
                    raise AgentUpdateError(f"Local app file {path} is unexpectedly large; update scan stopped.")
                if git_blob_sha(local_content) != str(remote["sha"]):
                    changes.append({"path": path, "status": "changed"})
        return changes

    async def _remote_app_version(self, tree: dict[str, dict[str, Any]]) -> str:
        item = tree.get("config.yaml")
        if not item:
            raise AgentUpdateError(f"The GitHub {APP_DIRECTORY}/config.yaml file is missing.")
        content = await self._raw_file("config.yaml", str(item["sha"]), 128 * 1024)
        match = re.search(rb"(?m)^version\s*:\s*['\"]?([0-9]+\.[0-9]+\.[0-9]+)['\"]?\s*$", content)
        if not match:
            raise AgentUpdateError("Could not read a semantic version from GitHub config.yaml.")
        version = match.group(1).decode("ascii")
        version_tuple(version)
        return version

    async def download_bot(self, kind: str) -> dict[str, Any]:
        if not _KIND_RE.fullmatch(kind):
            raise AgentUpdateError("Invalid bot type.")
        tree = await self._tree(refresh=True)
        remote_bots = await self._remote_bots(tree)
        remote = remote_bots.get(kind)
        if not remote:
            raise AgentUpdateError(f"The {kind} bot is not present in the GitHub repository.")
        return remote

    async def install(
        self,
        kind: str,
        installed_version: str,
        target_file: Path,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        remote = await self.download_bot(kind)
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
