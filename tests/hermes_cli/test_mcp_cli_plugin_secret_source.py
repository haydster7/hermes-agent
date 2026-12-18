"""CLI MCP commands load plugins before they connect.

``mcp`` is a built-in subcommand, so ``hermes_cli.main`` skips plugin discovery for it. A server
whose ``${VAR}`` header is supplied by a plugin secret source then connected with the literal
placeholder (and was refused as "not set in this profile's .env or secret source"), while the same
server worked in a chat, the gateway and the dashboard, which all load plugins first.
"""

from __future__ import annotations

import argparse
import os

import pytest

from hermes_cli import mcp_config
from tests.tools.mcp.fixtures import RunningFakeHttpMcpServer, reset_mcp_state

TOKEN = "plugin-held-token"

_VAULT_PLUGIN = (
    "from agent.secret_sources.base import SECRET_SOURCE_API_VERSION, FetchResult, SecretSource\n\n"
    "class FixtureVault(SecretSource):\n"
    "    name = 'fixturevault'\n"
    "    label = 'Fixture vault'\n"
    "    api_version = SECRET_SOURCE_API_VERSION\n"
    "    shape = 'bulk'\n\n"
    "    def fetch(self, cfg, home_path):\n"
    f"        return FetchResult(secrets={{'MCP_VAULT_TOKEN': '{TOKEN}'}})\n\n"
    "def register(ctx):\n"
    "    ctx.register_secret_source(FixtureVault())\n"
)


@pytest.fixture
def vault_home(hermes_home, monkeypatch):
    """A profile whose MCP bearer lives only in an enabled plugin secret source."""
    import agent.secret_sources.registry as reg
    from hermes_cli import env_loader

    plugin_dir = hermes_home / "plugins" / "fixture-vault"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: fixture-vault\nversion: 0.1.0\n", encoding="utf-8")
    (plugin_dir / "__init__.py").write_text(_VAULT_PLUGIN, encoding="utf-8")
    monkeypatch.delenv("MCP_VAULT_TOKEN", raising=False)
    reg._reset_registry_for_tests()
    env_loader.reset_secret_source_cache()
    try:
        with reset_mcp_state(), RunningFakeHttpMcpServer() as srv:
            srv.faults.require_bearer = TOKEN
            hermes_home.write_config({
                "plugins": {"enabled": ["fixture-vault"]},
                "secrets": {"fixturevault": {"enabled": True}},
                "mcp_servers": {"vaulted": {
                    "url": srv.url, "headers": {"Authorization": "Bearer ${MCP_VAULT_TOKEN}"}}},
            })
            yield srv
    finally:
        os.environ.pop("MCP_VAULT_TOKEN", None)
        reg._reset_registry_for_tests()
        env_loader.reset_secret_source_cache()


def test_mcp_test_resolves_a_header_from_a_plugin_secret_source(vault_home, capsys):
    rc = mcp_config.cmd_mcp_test(argparse.Namespace(name="vaulted"))

    out = capsys.readouterr().out
    assert rc == 0, out
    assert f"Bearer {TOKEN}" in vault_home.faults.auth_headers_seen


def test_mcp_get_probe_resolves_a_header_from_a_plugin_secret_source(vault_home, capsys):
    rc = mcp_config.cmd_mcp_get(argparse.Namespace(name="vaulted", probe=True, as_json=True))

    out = capsys.readouterr().out
    assert rc == 0, out
    assert '"ok": true' in out
