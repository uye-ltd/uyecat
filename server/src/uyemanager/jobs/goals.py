"""What each goal takes: sources, a subject, a depth and options. Data, for a form that adapts."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final

from uyecat.domain.models import (
    AlbumGroup,
    DeepScope,
    TaskSource,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    InvalidJobError,
    JobRequest,
    OptionValue,
)


class SubjectKind(StrEnum):
    """What a goal is about, and so what the preview looks for."""

    artist = "artist"
    label = "label"
    playlist = "playlist"
    # The Spotify account that is logged in; there is nothing to choose.
    me = "me"
    bandcamp_account = "bandcamp_account"
    bandcamp_release = "bandcamp_release"


class OptionType(StrEnum):
    flag = "flag"
    number = "number"
    choice = "choice"
    # Any of the choices, at least one.
    choices = "choices"


@dataclass(frozen=True, slots=True)
class OptionSpec:
    name: str
    type: OptionType
    default: OptionValue
    help: str
    choices: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    # Of use only at this depth.
    depth: Depth | None = None


@dataclass(frozen=True, slots=True)
class GoalSpec:
    help: str
    # Several may be chosen; each works by itself.
    sources: Mapping[TaskSource, tuple[OptionSpec, ...]]
    subject: SubjectKind | None = None
    depths: tuple[Depth, ...] = ()
    repeatable: bool = True


REFETCH: Final = OptionSpec(
    "refetch",
    OptionType.flag,
    False,
    "Fetch again what is stored already. Repeats look only for what is new",
)
_FIRST_YEAR, _LAST_YEAR = 1900, 2100


def _groups(*default: AlbumGroup, depth: Depth | None = None) -> OptionSpec:
    return OptionSpec(
        "include_groups",
        OptionType.choices,
        tuple(group.value for group in default),
        "Kinds of releases to collect",
        choices=tuple(AlbumGroup),
        depth=depth,
    )


def _full_tracks(default: bool, depth: Depth | None = None) -> OptionSpec:
    return OptionSpec(
        "full_tracks",
        OptionType.flag,
        default,
        "Read every track for its ISRC; about five times as many requests",
        depth=depth,
    )


def _year(name: str, help_: str) -> OptionSpec:
    return OptionSpec(name, OptionType.number, None, help_, minimum=_FIRST_YEAR, maximum=_LAST_YEAR)


_OWN_RELEASES = (AlbumGroup.album, AlbumGroup.single, AlbumGroup.compilation)
_SCOPE = OptionSpec(
    "scope",
    OptionType.choice,
    DeepScope.primary.value,
    "Whose releases to collect: those of the first artist credited, or of all of them",
    choices=tuple(DeepScope),
    depth=Depth.releases,
)
_OF_A_SET = (
    _groups(AlbumGroup.album, AlbumGroup.single, depth=Depth.releases),
    _full_tracks(False, depth=Depth.releases),
    REFETCH,
)
_BOTH_DEPTHS = (Depth.listed, Depth.releases)

GOALS: Final[Mapping[Goal, GoalSpec]] = {
    Goal.artist_releases: GoalSpec(
        "All releases of an artist",
        {
            TaskSource.spotify: (_groups(*_OWN_RELEASES), _full_tracks(True), REFETCH),
            TaskSource.discogs: (REFETCH,),
            TaskSource.bandcamp: (
                OptionSpec(
                    "strict",
                    OptionType.flag,
                    False,
                    "Leave out what the artist released together with others on their pages",
                ),
                REFETCH,
            ),
        },
        subject=SubjectKind.artist,
    ),
    Goal.artist_appearances: GoalSpec(
        "Every record an artist appears on",
        {
            TaskSource.spotify: (_full_tracks(True), REFETCH),
            TaskSource.discogs: (REFETCH,),
            TaskSource.bandcamp: (REFETCH,),
        },
        subject=SubjectKind.artist,
    ),
    Goal.label_releases: GoalSpec(
        "All releases of a label",
        {
            TaskSource.spotify: (
                OptionSpec(
                    "exact", OptionType.flag, False, "Tell apart different spellings of the label"
                ),
                _year("year_from", "The first year to search"),
                _year("year_to", "The last year to search"),
                _full_tracks(True),
                REFETCH,
            ),
            TaskSource.discogs: (REFETCH,),
            TaskSource.bandcamp: (REFETCH,),
        },
        subject=SubjectKind.label,
    ),
    Goal.followed_artists: GoalSpec(
        "The artists I follow", {TaskSource.spotify: _OF_A_SET}, depths=_BOTH_DEPTHS
    ),
    Goal.own_playlists: GoalSpec(
        "The artists in my own playlists",
        {TaskSource.spotify: (_SCOPE, *_OF_A_SET)},
        subject=SubjectKind.me,
        depths=_BOTH_DEPTHS,
    ),
    Goal.saved_albums: GoalSpec(
        "My saved albums", {TaskSource.spotify: (_SCOPE, *_OF_A_SET)}, depths=_BOTH_DEPTHS
    ),
    Goal.saved_tracks: GoalSpec(
        "My saved tracks", {TaskSource.spotify: (_SCOPE, *_OF_A_SET)}, depths=_BOTH_DEPTHS
    ),
    Goal.playlist: GoalSpec(
        "One playlist",
        {TaskSource.spotify: (_SCOPE, *_OF_A_SET)},
        subject=SubjectKind.playlist,
        depths=_BOTH_DEPTHS,
    ),
    Goal.bandcamp_account: GoalSpec(
        "Everything on a Bandcamp page",
        {TaskSource.bandcamp: (REFETCH,)},
        subject=SubjectKind.bandcamp_account,
    ),
    Goal.bandcamp_release: GoalSpec(
        "One Bandcamp release",
        {TaskSource.bandcamp: ()},
        subject=SubjectKind.bandcamp_release,
        repeatable=False,
    ),
}


def complete(request: JobRequest) -> JobRequest:
    """Check a request against its goal and fill in the defaults."""
    spec = GOALS[request.goal]
    if not request.sources:
        raise InvalidJobError("choose at least one source")
    if foreign := [s.value for s in request.sources if s not in spec.sources]:
        raise InvalidJobError(f"{', '.join(foreign)} cannot do this")
    if spec.depths and request.depth not in spec.depths:
        raise InvalidJobError(f"choose a depth: {', '.join(spec.depths)}")
    if spec.subject:
        if missing := [s.value for s in request.sources if s not in request.subjects]:
            raise InvalidJobError(f"nothing chosen in {', '.join(missing)}")
        for source in request.sources:
            _check_key(source, request.subjects[source].key)
    sources = tuple(source for source in spec.sources if source in request.sources)
    options = {
        source: _complete_options(spec.sources[source], request.options.get(source, {}))
        for source in sources
    }
    return replace(
        request,
        sources=sources,
        subjects={s: request.subjects[s] for s in sources} if spec.subject else {},
        depth=request.depth if spec.depths else None,
        options=options,
    )


def _check_key(source: TaskSource, key: str) -> None:
    """Refuse a key that no step could run with."""
    if not key.strip():
        raise InvalidJobError("the subject has no key")
    if source is TaskSource.discogs and not key.isdecimal():
        raise InvalidJobError("a Discogs subject is known by its number")
    if source is TaskSource.bandcamp and not key.startswith(("http://", "https://")):
        raise InvalidJobError("a Bandcamp subject is known by its address")


def _complete_options(
    specs: tuple[OptionSpec, ...], given: Mapping[str, OptionValue]
) -> dict[str, OptionValue]:
    if unknown := given.keys() - {spec.name for spec in specs}:
        raise InvalidJobError(f"no such option here: {', '.join(sorted(unknown))}")
    values = {spec.name: _checked(spec, given.get(spec.name, spec.default)) for spec in specs}
    first, last = values.get("year_from"), values.get("year_to")
    if (first is None) is not (last is None):
        raise InvalidJobError("give both years or neither")
    if isinstance(first, int) and isinstance(last, int) and first > last:
        raise InvalidJobError("the first year is after the last one")
    return values


def _checked(spec: OptionSpec, value: OptionValue) -> OptionValue:
    if value == spec.default:
        return spec.default
    match spec.type, value:
        case OptionType.flag, bool():
            return value
        case OptionType.number, int() if not isinstance(value, bool):
            low, high = spec.minimum, spec.maximum
            if (low is None or value >= low) and (high is None or value <= high):
                return value
        case OptionType.choice, str() if value in spec.choices:
            return value
        case OptionType.choices, tuple() | list() if value and set(value) <= set(spec.choices):
            return tuple(choice for choice in spec.choices if choice in value)
    raise InvalidJobError(f"{spec.name} cannot be {value!r}")


def refusal(goal: Goal, source: TaskSource, *, allow_undocumented: bool) -> str | None:
    """Say why this server takes no job of this goal from this source, if it does not."""
    if goal is Goal.label_releases and source is TaskSource.spotify and not allow_undocumented:
        return (
            "Spotify has no documented search by label; set UYECAT_ALLOW_UNDOCUMENTED=true on the "
            "server to use it, or leave Spotify out"
        )
    return None
