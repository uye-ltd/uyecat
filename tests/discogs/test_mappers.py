from spotify_scraper.infra.discogs import mappers
from spotify_scraper.infra.discogs.schemas import (
    ArtistReleasesSchema,
    ReleaseSchema,
    VersionsSchema,
)


def test_unknown_years_ids_and_quantities_become_none() -> None:
    release = mappers.release(
        ReleaseSchema.model_validate(
            {
                "id": 1,
                "year": 0,
                "master_id": 0,
                "artists": [{"id": 0, "name": "Various", "anv": "VA"}],
                "labels": [{"id": 0, "name": "Not On Label"}],
                "formats": [{"name": "CD", "qty": "x"}, {"name": "LP", "qty": "2"}],
            }
        )
    )

    assert release.year is None
    assert release.master_id is None
    assert release.artists[0].artist_id is None
    assert release.artists[0].anv == "VA"
    assert release.labels[0].label_id is None
    assert [f.qty for f in release.formats] == [None, 2]


def test_disambiguated_names_are_kept_raw() -> None:
    release = mappers.release(
        ReleaseSchema.model_validate({"id": 1, "artists": [{"id": 5, "name": "Artist (2)"}]})
    )

    assert release.artists[0].name == "Artist (2)"


def test_index_tracks_are_flattened_in_print_order() -> None:
    release = mappers.release(
        ReleaseSchema.model_validate(
            {
                "id": 1,
                "tracklist": [
                    {
                        "position": "1",
                        "type_": "index",
                        "title": "Suite",
                        "sub_tracks": [
                            {"position": "1.a", "type_": "track", "title": "Part A"},
                            {"position": "1.b", "type_": "track", "title": "Part B"},
                        ],
                    },
                    {"position": "2", "type_": "track", "title": "Next"},
                ],
            }
        )
    )

    assert [(t.position, t.type) for t in release.tracks] == [
        ("1", "index"),
        ("1.a", "track"),
        ("1.b", "track"),
        ("2", "track"),
    ]


def test_artist_listing_ignores_unknown_item_types() -> None:
    page = mappers.artist_listing(
        ArtistReleasesSchema.model_validate(
            {
                "pagination": {"page": 3, "pages": 9},
                "releases": [
                    {"id": 1, "type": "master", "role": "Main", "main_release": 7, "year": 0},
                    {"id": 2, "type": "release", "role": "TrackAppearance", "year": 1999},
                    {"id": 3, "type": "mystery", "role": "Main"},
                ],
            }
        )
    )

    assert (page.page, page.total_pages) == (3, 9)
    assert [(m.id, m.year, m.main_release_id) for m in page.masters] == [(1, None, 7)]
    assert [(r.id, r.role) for r in page.releases] == [(2, "TrackAppearance")]


def test_version_year_comes_from_the_released_text() -> None:
    page = mappers.versions_listing(
        VersionsSchema.model_validate(
            {"versions": [{"id": 1, "released": "1997-06-16"}, {"id": 2, "released": ""}]}
        )
    )

    assert [(r.id, r.year) for r in page.releases] == [(1, 1997), (2, None)]
