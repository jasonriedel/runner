"""Host inventory management backed by a YAML file."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import re
import yaml


@dataclass
class HostConfig:
    hostname: str
    groups: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    ssh_user: Optional[str] = None
    ssh_port: int = 22
    jump_host: Optional[str] = None


class Inventory:
    """Loads and queries a YAML-based host inventory."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._hosts: list[HostConfig] = []
        self._load()

    def _load(self) -> None:
        """Parse the YAML inventory file."""
        if not self.path.exists():
            return

        try:
            raw = yaml.safe_load(self.path.read_text()) or {}
        except Exception:
            return

        groups_data = raw.get("groups", {})
        if not isinstance(groups_data, dict):
            return

        # Track hosts across groups to avoid duplicates while preserving group membership
        host_map: dict[str, HostConfig] = {}

        for group_name, group_body in groups_data.items():
            if not isinstance(group_body, dict):
                continue

            hosts_list = group_body.get("hosts", []) or []
            group_tags = group_body.get("tags", []) or []
            group_vars = group_body.get("vars", {}) or {}

            ssh_user = group_vars.get("ssh_user")
            ssh_port = int(group_vars.get("ssh_port", 22))
            jump_host = group_vars.get("jump_host")

            for hostname in hosts_list:
                if not hostname:
                    continue
                hostname = str(hostname)

                if hostname in host_map:
                    # Host already seen — just add this group and any new tags
                    hc = host_map[hostname]
                    if group_name not in hc.groups:
                        hc.groups.append(group_name)
                    for tag in group_tags:
                        if tag not in hc.tags:
                            hc.tags.append(tag)
                else:
                    hc = HostConfig(
                        hostname=hostname,
                        groups=[group_name],
                        tags=list(group_tags),
                        ssh_user=ssh_user,
                        ssh_port=ssh_port,
                        jump_host=jump_host,
                    )
                    host_map[hostname] = hc

        self._hosts = list(host_map.values())

    def all_hosts(self) -> list[HostConfig]:
        """Return all hosts in the inventory."""
        return list(self._hosts)

    def get_group(self, group: str) -> list[HostConfig]:
        """Return hosts that belong to the given group."""
        return [h for h in self._hosts if group in h.groups]

    def get_by_tags(self, tags: list[str]) -> list[HostConfig]:
        """Return hosts that have ANY of the given tags."""
        tag_set = set(tags)
        return [h for h in self._hosts if tag_set.intersection(h.tags)]

    def get_by_regex(self, pattern: str) -> list[HostConfig]:
        """Return hosts whose hostname matches the given regex pattern."""
        try:
            compiled = re.compile(pattern)
        except re.error:
            return []
        return [h for h in self._hosts if compiled.search(h.hostname)]

    def get_by_hostnames(self, hostnames: list[str]) -> list[HostConfig]:
        """
        Return HostConfig objects for the given list of hostnames.
        Creates ad-hoc HostConfig entries for hosts not found in the inventory.
        """
        known = {h.hostname: h for h in self._hosts}
        result: list[HostConfig] = []
        for name in hostnames:
            if name in known:
                result.append(known[name])
            else:
                result.append(HostConfig(hostname=name))
        return result

    def list_groups(self) -> list[str]:
        """Return all group names defined in the inventory."""
        groups: set[str] = set()
        for h in self._hosts:
            groups.update(h.groups)
        return sorted(groups)

    def list_tags(self) -> list[str]:
        """Return all tags defined in the inventory."""
        tags: set[str] = set()
        for h in self._hosts:
            tags.update(h.tags)
        return sorted(tags)
