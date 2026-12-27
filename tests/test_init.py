"""Tests for setting up and unloading an account entry."""

from types import MappingProxyType
from unittest.mock import patch

from gidgethub import GitHubException
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_PATH
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.github_custom.const import (
    CONF_REPO_ID,
    DOMAIN,
    SUBENTRY_TYPE_REPOSITORY,
)


async def test_adding_a_repository_adds_its_sensor(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test an empty account loads, and reloads when a repository is added."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="1234567",
        version=2,
        data={CONF_ACCESS_TOKEN: "token"},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.github_custom.sensor.GitHubAPI", autospec=True
    ) as github:
        github.return_value.getitem.side_effect = GitHubException
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert not er.async_entries_for_config_entry(entity_registry, entry.entry_id)

        subentry = ConfigSubentry(
            data=MappingProxyType(
                {CONF_PATH: "home-assistant/core", CONF_REPO_ID: 12888993}
            ),
            subentry_type=SUBENTRY_TYPE_REPOSITORY,
            title="home-assistant/core",
            unique_id="12888993",
        )
        hass.config_entries.async_add_subentry(entry, subentry)
        await hass.async_block_till_done()

    (sensor,) = er.async_entries_for_config_entry(entity_registry, entry.entry_id)
    assert sensor.unique_id == "home-assistant/core"
    assert sensor.config_subentry_id == subentry.subentry_id

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
