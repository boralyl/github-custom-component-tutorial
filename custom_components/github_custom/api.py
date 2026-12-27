"""GitHub API calls and the errors they can raise."""

from dataclasses import dataclass
from http import HTTPStatus

from aiohttp import ClientError
from gidgethub import (
    BadRequest,
    GitHubException,
    GraphQLAuthorizationFailure,
    QueryError,
)
from gidgethub.aiohttp import GitHubAPI
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

REPOSITORY_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { databaseId nameWithOwner }
}
"""

# gidgethub lets these through for a malformed body or an unknown status code, and
# reading a response of the wrong shape raises them too.
UNUSABLE_RESPONSE = (ValueError, KeyError, TypeError)


class InvalidAuth(Exception):
    """GitHub rejected the access token."""


class RepoNotFound(Exception):
    """The repository doesn't exist, or the token can't see it."""


class CannotConnect(Exception):
    """GitHub couldn't be reached, or couldn't answer."""


@dataclass(frozen=True, slots=True)
class GitHubUser:
    """The account an access token belongs to."""

    id: int
    login: str


@dataclass(frozen=True, slots=True)
class GitHubRepository:
    """A repository, as GitHub identifies it."""

    id: int
    path: str


def create_client(hass: HomeAssistant, access_token: str) -> GitHubAPI:
    """Create a GitHub client that uses Home Assistant's shared session."""
    return GitHubAPI(
        async_get_clientsession(hass),
        "github_custom (Home Assistant)",
        oauth_token=access_token,
    )


async def async_get_user(gh: GitHubAPI) -> GitHubUser:
    """Return the account the client's token belongs to."""
    try:
        user = await gh.getitem("/user")
        return GitHubUser(id=user["id"], login=user["login"])
    except BadRequest as err:
        if err.status_code == HTTPStatus.UNAUTHORIZED:
            raise InvalidAuth from err
        raise CannotConnect from err
    except (ClientError, TimeoutError, GitHubException, *UNUSABLE_RESPONSE) as err:
        raise CannotConnect from err


async def async_get_repository(gh: GitHubAPI, path: str) -> GitHubRepository:
    """Look up a repository by its `owner/name` path."""
    owner, _, name = path.strip().partition("/")
    if not owner or not name or "/" in name:
        raise RepoNotFound
    try:
        data = await gh.graphql(REPOSITORY_QUERY, owner=owner, name=name)
        repository = data["repository"]
        return GitHubRepository(
            id=repository["databaseId"], path=repository["nameWithOwner"]
        )
    except GraphQLAuthorizationFailure as err:
        raise InvalidAuth from err
    # GitHub answers 200 for a repository that's missing or off limits, so
    # gidgethub raises QueryError, which isn't a BadRequest.
    except QueryError as err:
        if err.response["errors"][0].get("type") in ("NOT_FOUND", "FORBIDDEN"):
            raise RepoNotFound from err
        raise CannotConnect from err
    except (ClientError, TimeoutError, GitHubException, *UNUSABLE_RESPONSE) as err:
        raise CannotConnect from err
