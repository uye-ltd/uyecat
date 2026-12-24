"""Response shapes for the Discogs endpoints this project reads; unknown fields are ignored."""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApiModel(BaseModel):
    # Discogs data must not be shown, and a validation error ends up in the log.
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def _null_means_absent(cls, data: object) -> object:
        """Discogs sends ``null`` for unknown text such as ``country``; use the default."""
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if value is not None}
        return data


class PaginationSchema(ApiModel):
    page: int = 1
    pages: int = 1
    per_page: int = 0
    items: int = 0


class CreditSchema(ApiModel):
    id: int | None = None
    name: str = ""
    anv: str = ""
    join: str = ""
    role: str = ""
    tracks: str = ""


class LabelCreditSchema(ApiModel):
    id: int | None = None
    name: str = ""
    catno: str = ""


class FormatSchema(ApiModel):
    name: str = ""
    # Discogs sends the quantity as a string.
    qty: str | int | None = None
    text: str = ""
    descriptions: list[str] = Field(default_factory=list)


class IdentifierSchema(ApiModel):
    type: str = ""
    value: str = ""
    description: str = ""


class TrackSchema(ApiModel):
    position: str = ""
    type_: str = "track"
    title: str = ""
    duration: str = ""
    sub_tracks: list["TrackSchema"] = Field(default_factory=list)


class ReleaseSchema(ApiModel):
    id: int
    title: str = ""
    master_id: int | None = None
    country: str = ""
    released: str = ""
    year: int | None = None
    status: str = ""
    data_quality: str = ""
    artists: list[CreditSchema] = Field(default_factory=list)
    extraartists: list[CreditSchema] = Field(default_factory=list)
    labels: list[LabelCreditSchema] = Field(default_factory=list)
    formats: list[FormatSchema] = Field(default_factory=list)
    identifiers: list[IdentifierSchema] = Field(default_factory=list)
    tracklist: list[TrackSchema] = Field(default_factory=list)


class MasterSchema(ApiModel):
    id: int
    title: str = ""
    year: int | None = None
    main_release: int | None = None
    data_quality: str = ""


class ArtistSchema(ApiModel):
    id: int
    name: str = ""
    realname: str = ""
    profile: str = ""
    data_quality: str = ""


class LabelRefSchema(ApiModel):
    id: int
    name: str = ""


class LabelSchema(ApiModel):
    id: int
    name: str = ""
    profile: str = ""
    contact_info: str = ""
    data_quality: str = ""
    parent_label: LabelRefSchema | None = None


class ArtistReleaseSchema(ApiModel):
    """An item of ``/artists/{id}/releases``: a master or a release, told apart by ``type``."""

    id: int
    title: str = ""
    type: str = ""
    role: str = ""
    year: int | None = None
    main_release: int | None = None


class ArtistReleasesSchema(ApiModel):
    pagination: PaginationSchema = Field(default_factory=PaginationSchema)
    releases: list[ArtistReleaseSchema] = Field(default_factory=list)


class LabelReleaseSchema(ApiModel):
    id: int
    title: str = ""
    year: int | None = None


class LabelReleasesSchema(ApiModel):
    pagination: PaginationSchema = Field(default_factory=PaginationSchema)
    releases: list[LabelReleaseSchema] = Field(default_factory=list)


class VersionSchema(ApiModel):
    id: int
    title: str = ""
    released: str = ""


class VersionsSchema(ApiModel):
    pagination: PaginationSchema = Field(default_factory=PaginationSchema)
    versions: list[VersionSchema] = Field(default_factory=list)


class SearchResultSchema(ApiModel):
    id: int
    title: str = ""
    year: str | int | None = None
    country: str = ""


class SearchSchema(ApiModel):
    pagination: PaginationSchema = Field(default_factory=PaginationSchema)
    results: list[SearchResultSchema] = Field(default_factory=list)
