"""Tests for the config flow."""

from collections.abc import Generator
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import ClientError
from gidgethub import (
    BadRequest,
    GitHubBroken,
    GraphQLAuthorizationFailure,
    QueryError,
    RateLimitExceeded,
)
from homeassistant.config_entries import SOURCE_USER, ConfigSubentryData
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_PATH
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.github_custom.const import (
    CONF_REPO_ID,
    DOMAIN,
    SUBENTRY_TYPE_REPOSITORY,
)

USER = {"login": "boralyl", "id": 1234567, "type": "User"}
REPOSITORY = {
    "repository": {"databaseId": 12888993, "nameWithOwner": "home-assistant/core"}
}


def query_error(error_type: str) -> QueryError:
    """Return the error gidgethub raises for a 200 response with errors."""
    return QueryError({"errors": [{"type": error_type, "message": "message"}]})


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[AsyncMock]:
    """Don't set up the entries the flows create."""
    with patch(
        "custom_components.github_custom.async_setup_entry", return_value=True
    ) as setup_entry:
        yield setup_entry


@pytest.fixture
def mock_github_api() -> Generator[MagicMock]:
    """Mock the client class, to check how the flows create clients."""
    with patch(
        "custom_components.github_custom.api.GitHubAPI", autospec=True
    ) as github_api:
        yield github_api


@pytest.fixture
def mock_github_client(mock_github_api: MagicMock) -> MagicMock:
    """Return a mocked client that knows one account and one repository."""
    client = mock_github_api.return_value
    client.getitem.return_value = USER
    client.graphql.return_value = REPOSITORY
    return client


@pytest.fixture
def mock_config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return an account entry with no repositories."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="boralyl",
        unique_id="1234567",
        version=2,
        data={CONF_ACCESS_TOKEN: "token"},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.usefixtures("mock_github_client")
async def test_user_flow(
    hass: HomeAssistant, mock_setup_entry: AsyncMock, mock_github_api: MagicMock
) -> None:
    """Test an account entry is created from a valid token, without whitespace."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: " token\n"}
    )
    await hass.async_block_till_done()

    assert mock_github_api.call_args.kwargs["oauth_token"] == "token"
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "boralyl"
    assert result["data"] == {CONF_ACCESS_TOKEN: "token"}
    assert result["result"].unique_id == "1234567"
    assert result["result"].version == 2
    assert not result["result"].subentries
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        pytest.param(
            BadRequest(HTTPStatus.UNAUTHORIZED), "invalid_auth", id="bad_token"
        ),
        pytest.param(RateLimitExceeded(None), "cannot_connect", id="rate_limited"),
        pytest.param(
            GitHubBroken(HTTPStatus.BAD_GATEWAY), "cannot_connect", id="github_broken"
        ),
        pytest.param(ClientError(), "cannot_connect", id="client_error"),
        pytest.param(TimeoutError(), "cannot_connect", id="timeout"),
        pytest.param(ValueError(), "cannot_connect", id="malformed_json"),
    ],
)
async def test_user_flow_error_then_recovery(
    hass: HomeAssistant,
    mock_github_client: MagicMock,
    side_effect: Exception,
    error: str,
) -> None:
    """Test each error is shown on the form, and the flow can still finish."""
    mock_github_client.getitem.side_effect = side_effect
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "token"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_github_client.getitem.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "token"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    "response",
    [
        pytest.param("<html></html>", id="html"),
        pytest.param(None, id="empty"),
        pytest.param({}, id="missing_keys"),
    ],
)
async def test_user_flow_unusable_response(
    hass: HomeAssistant, mock_github_client: MagicMock, response: str | dict | None
) -> None:
    """Test a successful response that isn't a user is shown as an error."""
    mock_github_client.getitem.return_value = response
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "token"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.usefixtures("mock_github_client", "mock_config_entry")
async def test_user_flow_duplicate_account(hass: HomeAssistant) -> None:
    """Test a second token for the same account aborts."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: "another-token"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_repository_flow(
    hass: HomeAssistant,
    mock_github_api: MagicMock,
    mock_github_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test a subentry stores GitHub's spelling of the path, not the user's."""
    result = await hass.config_entries.subentries.async_init(
        (mock_config_entry.entry_id, SUBENTRY_TYPE_REPOSITORY),
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: " Home-Assistant/Core "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_github_api.call_args.kwargs["oauth_token"] == "token"
    variables = mock_github_client.graphql.call_args.kwargs
    assert variables == {"owner": "Home-Assistant", "name": "Core"}

    (subentry,) = mock_config_entry.subentries.values()
    assert subentry.subentry_type == SUBENTRY_TYPE_REPOSITORY
    assert subentry.title == "home-assistant/core"
    assert subentry.unique_id == "12888993"
    assert subentry.data == {CONF_PATH: "home-assistant/core", CONF_REPO_ID: 12888993}


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        pytest.param(query_error("NOT_FOUND"), "repo_not_found", id="not_found"),
        pytest.param(query_error("FORBIDDEN"), "repo_not_found", id="forbidden"),
        pytest.param(query_error("RATE_LIMITED"), "cannot_connect", id="rate_limited"),
        pytest.param(
            GraphQLAuthorizationFailure({"message": "Bad credentials"}),
            "invalid_auth",
            id="bad_token",
        ),
        pytest.param(ClientError(), "cannot_connect", id="client_error"),
        pytest.param(TimeoutError(), "cannot_connect", id="timeout"),
        pytest.param(ValueError(), "cannot_connect", id="malformed_json"),
    ],
)
async def test_repository_flow_error_then_recovery(
    hass: HomeAssistant,
    mock_github_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    side_effect: Exception,
    error: str,
) -> None:
    """Test each error is shown on the form, and the flow can still finish."""
    mock_github_client.graphql.side_effect = side_effect
    result = await hass.config_entries.subentries.async_init(
        (mock_config_entry.entry_id, SUBENTRY_TYPE_REPOSITORY),
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: "home-assistant/core"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_github_client.graphql.side_effect = None
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: "home-assistant/core"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("path", ["core", "/core", "home-assistant/", "a/b/c"])
async def test_repository_flow_malformed_path(
    hass: HomeAssistant,
    mock_github_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    path: str,
) -> None:
    """Test a path that isn't owner/name is refused without asking GitHub."""
    result = await hass.config_entries.subentries.async_init(
        (mock_config_entry.entry_id, SUBENTRY_TYPE_REPOSITORY),
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: path}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "repo_not_found"}
    mock_github_client.graphql.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [
        pytest.param({"repository": None}, id="null_repository"),
        pytest.param({}, id="missing_keys"),
    ],
)
async def test_repository_flow_unusable_response(
    hass: HomeAssistant,
    mock_github_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    response: dict[str, None],
) -> None:
    """Test a successful response that isn't a repository is shown as an error."""
    mock_github_client.graphql.return_value = response
    result = await hass.config_entries.subentries.async_init(
        (mock_config_entry.entry_id, SUBENTRY_TYPE_REPOSITORY),
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: "home-assistant/core"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.usefixtures("mock_github_client")
async def test_repository_flow_duplicate_repository(hass: HomeAssistant) -> None:
    """Test a repository the account already has aborts."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="1234567",
        version=2,
        data={CONF_ACCESS_TOKEN: "token"},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_PATH: "home-assistant/core", CONF_REPO_ID: 12888993},
                subentry_type=SUBENTRY_TYPE_REPOSITORY,
                title="home-assistant/core",
                unique_id="12888993",
            )
        ],
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_REPOSITORY),
        context={"source": SOURCE_USER},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_PATH: "home-assistant/core"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(entry.subentries) == 1
