"""Version 1 private-feed wire contract; no resume or JD fields."""
from datetime import date, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Text = Annotated[str, StringConstraints(min_length=1)]
def checked_https(value):
    parsed = urlsplit(value)
    if not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in value):
        raise ValueError('Expected an HTTPS URL without credentials or whitespace.')
    return value


URL = Annotated[str, StringConstraints(pattern=r'^https://', min_length=9),
                AfterValidator(checked_https), Field(json_schema_extra={'format': 'uri'})]
SourceID = Annotated[str, StringConstraints(pattern=r'^github-repo:[0-9]+$')]


class Wire(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


    @model_validator(mode='after')
    def aware_timestamps(self):
        for value in self.__dict__.values():
            if isinstance(value, datetime) and (value.tzinfo is None or value.utcoffset().total_seconds() != 0):
                raise ValueError('Feed timestamps must use UTC.')
        return self


class Asset(Wire):
    name: Annotated[str, StringConstraints(pattern=r'^v1-(sources|recent|jobs-[a-z0-9-]+-[0-9a-f]{64})\.json$')]
    sha256: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    bytes: int = Field(ge=1)
    count: int = Field(ge=0)


class SourcesAsset(Asset):
    name: Literal['v1-sources.json']


class RecentAsset(Asset):
    name: Literal['v1-recent.json']


class ShardAsset(Asset):
    name: Annotated[str, StringConstraints(pattern=r'^v1-jobs-[a-z0-9-]+-[0-9a-f]{64}\.json$')]
    count: int = Field(ge=0, le=1000)


class Manifest(Wire):
    schema_version: Literal[1]
    snapshot_id: Text
    generated_at: datetime
    listing_count: int = Field(ge=0)
    sources: SourcesAsset
    recent: RecentAsset
    shards: list[ShardAsset]


class Source(Wire):
    id: SourceID
    repository: Annotated[str, StringConstraints(pattern=r'^jobright-ai/[^/]+$')]
    url: URL
    classification: Literal['job_feed', 'directory', 'unrelated', 'unsupported']
    health: Literal['healthy', 'stale', 'error', 'unknown']
    last_checked_at: datetime | None
    last_updated_at: datetime | None
    listing_count: int = Field(ge=0)
    error: str | None


class Sources(Wire):
    schema_version: Literal[1]
    snapshot_id: Text
    generated_at: datetime
    sources: list[Source]


class Sponsorship(Wire):
    status: Literal['explicit', 'historical', 'not_offered', 'unknown']
    evidence_text: str | None
    source_url: URL | None


class Listing(Wire):
    id: Text
    company: Text | None
    title: Text
    locations: list[Text]
    work_model: Literal['remote', 'hybrid', 'onsite', 'unknown']
    categories: list[Text]
    career_level: Literal['internship', 'new_grad', 'entry', 'mid', 'senior', 'exec', 'unknown']
    posting_url: URL
    source_ids: list[SourceID] = Field(min_length=1)
    source_urls: list[URL] = Field(min_length=1)
    source_posted_date: date | None
    source_posted_raw: str | None
    source_posted_precision: Literal['day', 'unknown']
    source_posted_year_inferred: bool
    first_seen_at: datetime
    last_seen_at: datetime
    listed_in_source: bool
    sponsorship: Sponsorship

    @field_validator('locations', 'categories', 'source_ids', 'source_urls')
    @classmethod
    def unique(cls, value):
        if len(value) != len(set(value)):
            raise ValueError('Duplicate array values')
        return value


class Shard(Wire):
    schema_version: Literal[1]
    listings: list[Listing] = Field(max_length=1000)


class Recent(Wire):
    schema_version: Literal[1]
    snapshot_id: Text
    generated_at: datetime
    window_start: datetime
    listing_ids: list[Text]
