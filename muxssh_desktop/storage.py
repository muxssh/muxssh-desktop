"""Local JSON config persistence, SSH Key vault, and OS keyring credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from typing import Any

import asyncssh

from .models import (
    CommandSnippet,
    HostProfile,
    SSHKeyRecord,
    TerminalPreferences,
    WorkspaceTabBlueprint,
    new_id,
)

try:
    import keyring as _keyring
except Exception:  # pragma: no cover - optional runtime fallback
    _keyring = None


DEFAULT_SNIPPETS = [
    CommandSnippet(id="default-git", title="Git Status", command="git status -sb", append_newline=True),
    CommandSnippet(id="default-tmux", title="List tmux", command="tmux ls", append_newline=True),
    CommandSnippet(id="default-codex", title="Start Codex", command="codex", append_newline=True),
]


def _chmod_private(path: Path, is_dir: bool = False) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_private(path.parent, is_dir=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    _chmod_private(tmp_path, is_dir=False)
    os.replace(tmp_path, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


class ConfigStore:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or (Path.home() / ".muxssh-desktop")).expanduser().resolve()
        self.keys_dir = self.base_dir / "keys"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        _chmod_private(self.base_dir, is_dir=True)
        _chmod_private(self.keys_dir, is_dir=True)

        self._hosts_path = self.base_dir / "hosts.json"
        self._keys_path = self.base_dir / "keys.json"
        self._snippets_path = self.base_dir / "snippets.json"
        self._prefs_path = self.base_dir / "preferences.json"
        self._workspace_path = self.base_dir / "workspace.json"

    def load_hosts(self) -> list[HostProfile]:
        raw = _read_json(self._hosts_path, [])
        if not isinstance(raw, list):
            return []
        return [HostProfile.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_hosts(self, hosts: list[HostProfile]) -> None:
        _atomic_write_json(self._hosts_path, [h.to_dict() for h in hosts])

    def load_managed_keys(self) -> list[SSHKeyRecord]:
        raw = _read_json(self._keys_path, [])
        if not isinstance(raw, list):
            return []
        return [SSHKeyRecord.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_managed_keys(self, keys: list[SSHKeyRecord]) -> None:
        _atomic_write_json(self._keys_path, [k.to_dict() for k in keys])

    def load_snippets(self) -> list[CommandSnippet]:
        if not self._snippets_path.exists():
            defaults = [CommandSnippet(**s.to_dict()) for s in DEFAULT_SNIPPETS]
            self.save_snippets(defaults)
            return defaults
        raw = _read_json(self._snippets_path, [])
        if not isinstance(raw, list):
            return []
        return [CommandSnippet.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_snippets(self, snippets: list[CommandSnippet]) -> None:
        _atomic_write_json(self._snippets_path, [s.to_dict() for s in snippets])

    def load_preferences(self) -> TerminalPreferences:
        raw = _read_json(self._prefs_path, None)
        return TerminalPreferences.from_dict(raw)

    def save_preferences(self, prefs: TerminalPreferences) -> None:
        _atomic_write_json(self._prefs_path, prefs.to_dict())

    def load_workspace_blueprint(self) -> list[WorkspaceTabBlueprint]:
        raw = _read_json(self._workspace_path, [])
        if not isinstance(raw, list):
            return []
        return [
            WorkspaceTabBlueprint.from_dict(item)
            for item in raw
            if isinstance(item, dict) and item.get("host_id")
        ]

    def save_workspace_blueprint(self, tabs: list[WorkspaceTabBlueprint]) -> None:
        _atomic_write_json(self._workspace_path, [t.to_dict() for t in tabs])


class KeyVault:
    MAX_IMPORT_BYTES = 64 * 1024

    def __init__(self, store: ConfigStore) -> None:
        self.store = store

    def list_all_keys(self) -> list[SSHKeyRecord]:
        managed = self.store.load_managed_keys()
        system_keys = self.discover_system_keys()
        return managed + system_keys

    def find_key(self, key_id: str) -> SSHKeyRecord | None:
        if not key_id:
            return None
        for key in self.list_all_keys():
            if key.id == key_id:
                return key
        return None

    def generate_ed25519_key(self, name: str) -> SSHKeyRecord:
        key_id = new_id()
        key = asyncssh.generate_private_key("ssh-ed25519")
        clean_name = name.strip() or f"MuxSSH-Ed25519-{key_id[:6]}"
        return self._persist_managed_key(key_id=key_id, name=clean_name, key=key)

    def import_private_key(
        self, name: str, pem_text: str, passphrase: str | None = None
    ) -> SSHKeyRecord:
        raw = pem_text.encode("utf-8", errors="strict")
        if not raw.strip() or len(raw) > self.MAX_IMPORT_BYTES:
            raise ValueError("Invalid private key length (must be 1B..64KB).")
        try:
            key = asyncssh.import_private_key(pem_text, passphrase=passphrase or None)
        except Exception as exc:
            raise ValueError(f"Failed to parse private key: {exc}") from exc
        key_id = new_id()
        clean_name = name.strip() or f"Imported-{key_id[:6]}"
        return self._persist_managed_key(key_id=key_id, name=clean_name, key=key)

    def _persist_managed_key(
        self, key_id: str, name: str, key: asyncssh.SSHKey
    ) -> SSHKeyRecord:
        private_path = self.store.keys_dir / f"{key_id}.key"
        private_bytes = key.export_private_key("openssh")
        with open(private_path, "wb") as f:
            f.write(private_bytes)
        _chmod_private(private_path, is_dir=False)

        public_key = key.export_public_key("openssh").decode("utf-8").strip()
        fingerprint = key.get_fingerprint("sha256")
        algo = key.get_algorithm().replace("ssh-", "").upper()
        record = SSHKeyRecord(
            id=key_id,
            name=name,
            algorithm=algo,
            fingerprint=fingerprint,
            public_key=public_key,
            private_key_path=str(private_path),
            managed=True,
        )
        keys = self.store.load_managed_keys()
        keys.insert(0, record)
        self.store.save_managed_keys(keys)
        return record

    def delete_managed_key(self, key_id: str) -> bool:
        keys = self.store.load_managed_keys()
        remaining = [k for k in keys if k.id != key_id]
        if len(remaining) == len(keys):
            return False
        target = next((k for k in keys if k.id == key_id), None)
        if target and target.private_key_path:
            p = Path(target.private_key_path)
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        self.store.save_managed_keys(remaining)
        return True

    def load_private_key_for_host(self, profile: HostProfile) -> asyncssh.SSHKey:
        if profile.key_file_path.strip():
            path = Path(profile.key_file_path.strip()).expanduser()
            return asyncssh.read_private_key(str(path))
        record = self.find_key(profile.ssh_key_id)
        if record is None or not record.private_key_path:
            raise ValueError("No valid SSH key configured for this host.")
        return asyncssh.read_private_key(record.private_key_path)

    @staticmethod
    def discover_system_keys() -> list[SSHKeyRecord]:
        ssh_dir = Path.home() / ".ssh"
        try:
            if not ssh_dir.is_dir():
                return []
        except OSError:
            return []
        candidates = ("id_ed25519", "id_ecdsa", "id_rsa")
        found: list[SSHKeyRecord] = []
        for fname in candidates:
            priv = ssh_dir / fname
            try:
                if not priv.is_file():
                    continue
            except OSError:
                continue
            pub_file = ssh_dir / f"{fname}.pub"
            public_key = ""
            fingerprint = ""
            algorithm = fname.replace("id_", "").upper()
            try:
                has_pub = pub_file.is_file()
            except OSError:
                has_pub = False
            if has_pub:
                try:
                    public_key = pub_file.read_text(encoding="utf-8", errors="replace").strip()
                    pub_obj = asyncssh.import_public_key(public_key)
                    fingerprint = pub_obj.get_fingerprint("sha256")
                    algorithm = pub_obj.get_algorithm().replace("ssh-", "").upper()
                except Exception:
                    pass
            else:
                try:
                    priv_obj = asyncssh.read_private_key(str(priv))
                    public_key = priv_obj.export_public_key("openssh").decode("utf-8").strip()
                    fingerprint = priv_obj.get_fingerprint("sha256")
                    algorithm = priv_obj.get_algorithm().replace("ssh-", "").upper()
                except Exception:
                    pass
            found.append(
                SSHKeyRecord(
                    id=f"system:{fname}",
                    name=f"~/.ssh/{fname}",
                    algorithm=algorithm,
                    fingerprint=fingerprint,
                    public_key=public_key,
                    private_key_path=str(priv),
                    managed=False,
                    created_at="",
                )
            )
        return found


class CredentialVault:
    SERVICE_NAME = "MuxSSH-Desktop"

    def __init__(self, use_keyring: bool = True) -> None:
        self._memory_cache: dict[str, str] = {}
        self.keyring_available = False
        if use_keyring and _keyring is not None:
            try:
                backend = _keyring.get_keyring()
                name = type(backend).__name__.lower()
                if "fail" not in name and "null" not in name:
                    self.keyring_available = True
            except Exception:
                self.keyring_available = False

    def get_password(self, host_id: str) -> str | None:
        if host_id in self._memory_cache:
            return self._memory_cache[host_id]
        if self.keyring_available and _keyring is not None:
            try:
                pw = _keyring.get_password(self.SERVICE_NAME, host_id)
                if pw is not None:
                    self._memory_cache[host_id] = pw
                return pw
            except Exception:
                return None
        return None

    def set_password(self, host_id: str, password: str) -> bool:
        self._memory_cache[host_id] = password
        if self.keyring_available and _keyring is not None:
            try:
                _keyring.set_password(self.SERVICE_NAME, host_id, password)
                return True
            except Exception:
                return False
        return False

    def delete_password(self, host_id: str) -> None:
        self._memory_cache.pop(host_id, None)
        if self.keyring_available and _keyring is not None:
            try:
                _keyring.delete_password(self.SERVICE_NAME, host_id)
            except Exception:
                pass

    def has_saved_password(self, host_id: str) -> bool:
        return self.get_password(host_id) is not None
