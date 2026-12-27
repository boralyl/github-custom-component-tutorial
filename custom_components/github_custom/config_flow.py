"""Config flow for the GitHub Custom component."""

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_PATH
from homeassistant.core import callback
import probatio

from .api import (
    CannotConnect,
    InvalidAuth,
    RepoNotFound,
    async_get_repository,
    async_get_user,
    create_client,
)
from .const import CONF_REPO_ID, DOMAIN, SUBENTRY_TYPE_REPOSITORY

USER_SCHEMA = probatio.Schema({probatio.Required(CONF_ACCESS_TOKEN): str})
REPOSITORY_SCHEMA = probatio.Schema({probatio.Required(CONF_PATH): str})


class GithubCustomConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a GitHub account."""

    VERSION = 2

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the subentry types an account can hold."""
        return {SUBENTRY_TYPE_REPOSITORY: RepositorySubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for an access token and create the account entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            access_token = user_input[CONF_ACCESS_TOKEN].strip()
            client = create_client(self.hass, access_token)
            try:
                user = await async_get_user(client)
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(str(user.id))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user.login, data={CONF_ACCESS_TOKEN: access_token}
                )

        return self.async_show_form(
            step_id="user", data_schema=USER_SCHEMA, errors=errors
        )


class RepositorySubentryFlow(ConfigSubentryFlow):
    """Add a repository to a GitHub account."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for a repository path and create the repository subentry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = create_client(self.hass, self._get_entry().data[CONF_ACCESS_TOKEN])
            try:
                repository = await async_get_repository(client, user_input[CONF_PATH])
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except RepoNotFound:
                errors["base"] = "repo_not_found"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                # Home Assistant aborts if the account already has this unique ID.
                return self.async_create_entry(
                    title=repository.path,
                    data={CONF_PATH: repository.path, CONF_REPO_ID: repository.id},
                    unique_id=str(repository.id),
                )

        return self.async_show_form(
            step_id="user", data_schema=REPOSITORY_SCHEMA, errors=errors
        )
