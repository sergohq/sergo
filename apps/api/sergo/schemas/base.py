"""The base of the response models, and the small shapes every resource uses."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    """Base of the response models.

    A field with a default is still always present in a response, so the schema marks it
    required. The types generated for the console then read `x: T | null` instead of
    `x?: T | undefined`.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


# The default of a PATCH field that cannot be null. Nothing reads it: a field that was not sent
# is left out of `sent()` and of `model_fields_set`
NOT_SENT: Any = None


def _without_defaults(schema: dict) -> None:
    # A field left out of a PATCH stays as it is, so it has no default to document
    for field in schema.get("properties", {}).values():
        field.pop("default", None)


class Patch(BaseModel):
    """Base of the PATCH bodies. Only the fields sent are changed.

    A field typed `T | None` can be emptied with null. A field typed `T`, with NOT_SENT as its
    default, cannot: null answers 422 like any other value of the wrong type. A field the model
    does not have is refused as well, so a misspelled name is not ignored silently.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra=_without_defaults)

    def sent(self) -> dict[str, Any]:
        """Returns the fields the request carried, null included."""
        return self.model_dump(exclude_unset=True)


class Error(Model):
    """The shape of every error response, whatever the status.

    A request that does not fit the schema answers 422 `invalid_request`, with the reason for
    each field joined into `message`.
    """

    code: str = Field(description="A stable name for what went wrong, such as `not_found` or `read_only_key`. "
                                  "Branch on this, not on the message")
    message: str = Field(description="One line for a person: what went wrong and who can do what about it")


ProcessingStatus = Literal["none", "queued", "running", "done", "failed"]
Role = Literal["user", "admin"]
UserStatus = Literal["pending", "active", "deactivated"]


class PersonRef(Model):
    """A reference to a person.

    Requests name a person by username alone; responses carry this pair. A key gets the name
    only, because a username is usually an email address.
    """

    username: str | None = Field(description="The person's username — it may be an email address. Null when you "
                                             "call with a key: keys see people's names only")
    name: str = Field(description="The person's display name")


class Ref(Model):
    """A reference to another resource.

    When that resource was deleted, `name` is None and only the id is left.
    """

    id: str
    name: str | None = Field(None, description="Its name, or null if it was deleted")
