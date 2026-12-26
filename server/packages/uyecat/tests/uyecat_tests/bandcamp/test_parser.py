import json
from collections.abc import Callable

import pytest

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampRelease,
    BandcampSearchHit,
    ListedRelease,
)
from uyecat.domain.errors import (
    BandcampParseError,
)
from uyecat.infra.bandcamp.parser import (
    HtmlBandcampParser,
    embedded_data,
    parse_listing,
    parse_release,
)
from uyecat_tests.bandcamp.conftest import (
    FROZEN_NOW,
    document,
    load,
)


def account() -> BandcampAccount | None:
    return HtmlBandcampParser().parse_account(
        document("account", "https://label.example.com/music")
    )


def test_account_page_is_read_from_data_band_and_location() -> None:
    parsed = account()

    assert parsed == BandcampAccount(
        id=100,
        is_label=True,
        host="label.example.com",
        name="Example Label",
        location="Oslo",
        fetched_at=FROZEN_NOW,
    )


def test_account_host_follows_the_requested_url_not_the_markup() -> None:
    parsed = HtmlBandcampParser().parse_account(
        document("account", "https://shop.example.org/music")
    )

    assert parsed is not None
    assert parsed.host == "shop.example.org"


def test_legacy_account_without_data_band_falls_back_to_markup_and_meta() -> None:
    parsed = HtmlBandcampParser().parse_account(
        document("account_legacy", "https://legacy.bandcamp.com")
    )

    assert parsed is not None
    assert (parsed.id, parsed.name, parsed.location, parsed.is_label) == (
        77,
        "Legacy",
        "Berlin",
        False,
    )
    assert parsed.host == "legacy.bandcamp.com"


def test_a_release_page_of_a_site_is_read_as_its_account_not_the_seller() -> None:
    parsed = HtmlBandcampParser().parse_account(
        document("single_release", "https://label.example.com/album/only")
    )

    assert parsed == BandcampAccount(
        id=100,
        is_label=False,
        host="label.example.com",
        name="Example Label",
        location="Oslo",
        fetched_at=FROZEN_NOW,
    )


def test_an_account_on_a_release_page_is_not_named_after_the_release() -> None:
    parsed = HtmlBandcampParser().parse_account(
        BandcampDocument(
            url="https://label.example.com/album/only",
            body='<title>Only | Band</title><meta property="og:title" content="Only, by Band">'
            "<div data-band='{\"id\": 100}'></div>",
        )
    )

    assert parsed is not None
    assert parsed.name == ""


def test_a_release_page_without_data_band_is_not_read_as_an_account() -> None:
    assert (
        HtmlBandcampParser().parse_account(
            document("album", "https://label.example.com/album/five")
        )
        is None
    )


def test_a_page_without_account_markers_returns_none() -> None:
    assert (
        HtmlBandcampParser().parse_account(document("not_release", "https://label.example.com"))
        is None
    )


def test_an_account_does_not_take_the_id_of_an_artist_in_its_grid() -> None:
    page = BandcampDocument(
        url="https://label.example.com/music",
        body='<title>Music | Label</title><meta property="og:title" content="Label">'
        '<li data-item-id="album-6" data-band-id="200"><a href="/album/six">Six</a></li>',
    )

    assert HtmlBandcampParser().parse_account(page) is None


def test_malformed_account_json_is_a_parse_error() -> None:
    broken = BandcampDocument(
        url="https://label.example.com", body='<div data-band="{not json}"></div>'
    )

    with pytest.raises(BandcampParseError):
        HtmlBandcampParser().parse_account(broken)


def test_listing_merges_client_items_and_rendered_items_without_duplicates() -> None:
    page = HtmlBandcampParser().parse_listing(
        document("listing", "https://label.example.com/music")
    )

    assert (page.has_more, page.total_pages) == (False, 1)
    assert [release.key for release in page.releases] == [
        (BandcampItemType.album, 5),
        (BandcampItemType.track, 5),
        (BandcampItemType.album, 6),
    ]
    album, track, six = page.releases
    assert (album.title, album.artist, album.account_id) == ("Five", "Band", 200)
    assert album.url == "https://label.example.com/album/five"
    assert track.title == "Five (single)"
    assert track.url == "https://label.example.com/track/five"
    # The duplicate rendered album-5 entry did not replace the client item.
    assert six.title == "Six"
    assert six.artist == "Another Band"
    assert six.account_id == 100
    assert six.url == "https://label.example.com/album/six"


def test_listing_without_client_items_reads_the_rendered_grid() -> None:
    page = parse_listing(document("listing_fallback", "https://label.example.com/music"))

    assert [(r.item_type, r.id, r.title, r.artist, r.account_id) for r in page.releases] == [
        (BandcampItemType.album, 7, "Seven", "Seven Band", 300),
        (BandcampItemType.track, 7, "Seven single", "", 300),
    ]
    assert [r.url for r in page.releases] == [
        "https://label.example.com/album/seven",
        "https://custom.example/track/seven",
    ]


def test_a_listed_release_with_an_unreadable_link_has_no_url() -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music",
            body='<ol data-client-items=\'[{"type": "album", "id": 5, '
            '"page_url": "https://[x/album/five"}]\'></ol>',
        )
    )

    assert [(release.id, release.url) for release in page.releases] == [(5, "")]


def test_listing_with_malformed_client_items_is_a_parse_error() -> None:
    broken = BandcampDocument(
        url="https://label.example.com/music", body='<ol data-client-items="[oops"></ol>'
    )

    with pytest.raises(BandcampParseError):
        parse_listing(broken)


def test_listing_reads_next_page_links_and_the_highest_page_number() -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music",
            body="<div data-band='{\"id\": 100}'></div>"
            '<ol data-client-items=\'[{"type": "album", "id": 5}]\'></ol>'
            '<nav><a href="?page=1">1</a><a rel="next" href="?page=2">2</a>'
            '<a href="?page=4">4</a></nav>',
        )
    )

    assert (page.has_more, page.total_pages) == (True, 4)


@pytest.mark.parametrize(
    "link",
    [
        '<a href="https://blog.example.com/music?page=400">news</a>',
        '<a href="/merch?page=400">merch</a>',
        '<a rel="next" href="/music">next</a>',
        '<link rel="next" href="https://label.example.com/music?page=1">',
    ],
)
def test_only_a_later_page_of_this_listing_continues_it(link: str) -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music/",
            body="<div data-band='{\"id\": 100}'></div>"
            f'<ol data-client-items=\'[{{"type": "album", "id": 5}}]\'></ol>{link}',
        )
    )

    assert (page.has_more, page.total_pages) == (False, 1)


def test_listing_without_a_next_link_on_a_later_page_has_no_more() -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music?page=2",
            body="<div data-band='{\"id\": 100}'></div>"
            '<ol data-client-items=\'[{"type": "album", "id": 5}]\'></ol>'
            '<nav><a href="?page=1">1</a></nav>',
        )
    )

    assert (page.has_more, page.total_pages) == (False, 2)


def test_listing_accepts_short_types_and_links_on_the_item_element() -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music",
            body="<ol data-client-items='["
            '{"type": "a", "id": 10, "title": "Ten"},'
            '{"type": "t", "id": 11, "title": "Eleven"}]\'></ol>'
            '<a data-item-id="album-12" data-band-id="100" href="/album/twelve">'
            '<p class="title">Twelve</p></a>'
            '<li data-item-id="track-13" data-band-id="100" data-url="/track/thirteen">'
            '<p class="title">Thirteen</p></li>',
        )
    )

    assert [(release.item_type, release.id, release.url) for release in page.releases] == [
        (BandcampItemType.album, 10, ""),
        (BandcampItemType.track, 11, ""),
        (BandcampItemType.album, 12, "https://label.example.com/album/twelve"),
        (BandcampItemType.track, 13, "https://label.example.com/track/thirteen"),
    ]


def test_listing_with_release_links_but_no_readable_items_is_a_parse_error() -> None:
    document = BandcampDocument(
        url="https://label.example.com/music",
        body='<div data-band=\'{"id": 100}\'></div><a href="/album/five">Five</a>',
    )

    with pytest.raises(BandcampParseError, match="links to releases"):
        parse_listing(document)


def test_a_listing_answered_with_the_only_release_lists_it() -> None:
    page = parse_listing(document("single_release", "https://label.example.com/album/only"))

    assert (page.has_more, page.total_pages) == (False, 1)
    assert page.releases == (
        ListedRelease(
            item_type=BandcampItemType.album,
            id=8,
            url="https://label.example.com/album/only",
            title="Only",
            artist="Band",
            account_id=200,
        ),
    )


def test_an_empty_music_page_is_an_empty_listing() -> None:
    page = parse_listing(
        BandcampDocument(
            url="https://label.example.com/music",
            body="<div data-band='{\"id\": 100}'></div>"
            '<div data-tralbum=\'{"current": {}}\'></div><ol id="music-grid"></ol>',
        )
    )

    assert page.releases == ()


def test_album_page_is_read_with_children_tags_and_label() -> None:
    release = HtmlBandcampParser().parse_release(
        document("album", "https://label.example.com/album/five")
    )

    assert isinstance(release, BandcampRelease)
    assert (release.item_type, release.id, release.account_id) == (
        BandcampItemType.album,
        5,
        100,
    )
    assert (release.title, release.artist) == ("Five", "Band")
    assert str(release.release_date) == "2020-05-01"
    assert (release.upc, release.label, release.art_id) == (
        "0123456789012",
        "Example Label",
        55,
    )
    assert release.url == "https://label.example.com/album/five"
    assert release.tags == ("ambient", "drone")
    assert [
        (t.id, t.title, t.number, t.artist, t.isrc, t.duration_seconds) for t in release.tracks
    ] == [
        (501, "One", 1, "", "", 61),
        (502, "Two", 2, "Guest", "GB0000000002", 62),
    ]
    assert release.fetched_at == FROZEN_NOW


def test_track_page_is_keyed_in_the_track_id_space_and_uses_current_isrc() -> None:
    release = HtmlBandcampParser().parse_release(
        document("track", "https://label.example.com/track/five")
    )

    assert release is not None
    assert (release.item_type, release.id, release.account_id) == (
        BandcampItemType.track,
        5,
        100,
    )
    assert release.title == "Five (single)"
    assert release.artist == "Band"
    assert release.label == "Example Label"
    # Missing release_date falls back to the album release date shown on the page.
    assert str(release.release_date) == "2020-05-01"
    assert [(t.id, t.isrc, t.duration_seconds) for t in release.tracks] == [(5, "GB1234567890", 33)]


def test_release_without_tralbum_falls_back_to_embed_and_json_ld() -> None:
    release = HtmlBandcampParser().parse_release(
        BandcampDocument(
            url="https://label.example.com/album/embedded",
            body='<div data-embed=\'{"tralbum_param": {"name": "a", "value": 42}, '
            '"art_id": 8, "artist": "Embed Band", "album_title": "Embedded", '
            '"band_id": 100}\'></div>'
            '<script type="application/ld+json">'
            '{"@type": "MusicAlbum", "name": "Embedded", '
            '"byArtist": {"name": "Embed Band"}, "datePublished": "2021-02-03", '
            '"keywords": ["ambient"], "recordLabel": {"name": "Example Label"}, '
            '"track": [{"name": "One", "position": 1, "duration": "PT1M2S"}, '
            '{"name": "Two", "duration": "PT2M"}]}</script>',
        )
    )

    assert release is not None
    assert (release.item_type, release.id, release.account_id) == (
        BandcampItemType.album,
        42,
        100,
    )
    assert (release.title, release.artist, release.art_id) == ("Embedded", "Embed Band", 8)
    assert str(release.release_date) == "2021-02-03"
    assert (release.label, release.tags) == ("Example Label", ("ambient",))
    assert [(track.title, track.number, track.duration_seconds) for track in release.tracks] == [
        ("One", 1, 62),
        ("Two", 2, 120),
    ]


def test_missing_optional_fields_get_defaults() -> None:
    release = HtmlBandcampParser().parse_release(
        document("missing_fields", "https://label.example.com/album/missing")
    )

    assert release is not None
    assert (release.item_type, release.id, release.account_id) == (
        BandcampItemType.album,
        9,
        100,
    )
    assert (release.title, release.artist, release.release_date, release.upc) == ("", "", None, "")
    assert (release.label, release.art_id, release.tags, release.tracks) == ("", None, (), ())


def test_release_without_a_seller_is_a_parse_error() -> None:
    broken = BandcampDocument(
        url="https://label.example.com/album/x",
        body='<div data-tralbum=\'{"item_type":"album","id":1,"current":{"id":1}}\'></div>',
    )

    with pytest.raises(BandcampParseError):
        HtmlBandcampParser().parse_release(broken)


def test_a_bandcamp_page_without_release_data_is_none() -> None:
    page = BandcampDocument(
        url="https://label.example.com/album/missing",
        body="<div data-band='{\"id\": 100}'></div>",
    )

    assert HtmlBandcampParser().parse_release(page) is None


@pytest.mark.parametrize("parse", [parse_release, parse_listing])
def test_a_page_that_is_not_bandcamps_is_a_parse_error(
    parse: Callable[[BandcampDocument], object],
) -> None:
    with pytest.raises(BandcampParseError, match="not a Bandcamp page"):
        parse(document("not_release", "https://label.example.com/album/missing"))


def test_html_search_page_is_parsed_with_credits_and_pagination() -> None:
    page = HtmlBandcampParser().parse_search_page(
        BandcampDocument(
            url="https://bandcamp.com/search?q=Four+Tet&item_type=a",
            body=load("search_html"),
            content_type="text/html",
        )
    )

    assert (page.has_more, page.total_pages) == (True, 6)
    assert page.hits == (
        BandcampSearchHit(
            kind=BandcampEntityType.album,
            id=5,
            name="Five",
            url="https://label.example.com/album/five",
            account_name="Band",
        ),
        BandcampSearchHit(
            kind=BandcampEntityType.track,
            id=30,
            name="Song",
            url="https://label.example.com/track/song",
            account_name="Band",
            album_name="Album Five",
        ),
        BandcampSearchHit(
            kind=BandcampEntityType.track,
            id=31,
            name="Alone",
            url="https://label.example.com/track/alone",
            account_name="Band",
        ),
        BandcampSearchHit(
            kind=BandcampEntityType.account,
            id=100,
            name="Example Label",
            url="https://label.example.com",
            is_label=True,
            location="Oslo",
        ),
        BandcampSearchHit(
            kind=BandcampEntityType.account,
            id=101,
            name="Example Band",
            url="https://band.example.com",
            location="London",
        ),
    )


def test_html_search_page_on_the_last_page_has_no_more() -> None:
    page = HtmlBandcampParser().parse_search_page(
        BandcampDocument(
            url="https://bandcamp.com/search?q=Four+Tet&item_type=a&page=6",
            body=load("search_html"),
            content_type="text/html",
        )
    )

    assert (page.has_more, page.total_pages) == (False, 6)


def search_document(body: str) -> BandcampDocument:
    return BandcampDocument(
        url="https://bandcamp.com/search?q=x", body=body, content_type="text/html"
    )


def test_a_search_without_hits_is_an_empty_page() -> None:
    page = HtmlBandcampParser().parse_search_page(search_document(load("search_empty")))

    assert (page.hits, page.has_more) == ((), False)


def test_a_search_with_only_fans_is_not_an_error() -> None:
    body = (
        '<div class="results"><ul class="result-items">'
        '<li class="searchresult data-search" data-search=\'{"type": "f", "id": 9}\'></li>'
        "</ul></div>"
    )

    assert HtmlBandcampParser().parse_search_page(search_document(body)).hits == ()


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("<html><title>Just a moment...</title></html>", "no results block"),
        ("<html><h1>Down for maintenance</h1></html>", "no results block"),
        ("", "no results block"),
        (
            '<div class="results"><li class="searchresult data-search"></li>'
            '<li class="searchresult data-search" data-search="nonsense"></li>'
            '<li class="searchresult data-search" data-search="[1]"></li></div>',
            "no readable data",
        ),
    ],
)
def test_a_page_that_is_not_a_search_result_is_a_parse_error(body: str, message: str) -> None:
    with pytest.raises(BandcampParseError, match=message):
        HtmlBandcampParser().parse_search_page(search_document(body))


@pytest.mark.parametrize(
    ("path", "name", "title"),
    [("track/one", "t", "One"), ("album/five", "a", "Five")],
)
def test_embed_fallback_reads_an_item_list_of_json_ld_tracks(
    path: str, name: str, title: str
) -> None:
    embed = {
        "tralbum_param": {"name": name, "value": 42},
        "band_id": 100,
        "title": "One",
        "album_title": "Five",
    }
    tracks = [
        {
            "@type": "ListItem",
            "position": 3,
            "item": {
                "@type": "MusicRecording",
                "name": "One",
                "duration": "P00H01M05S",
                "additionalProperty": [
                    {"@type": "PropertyValue", "name": "duration_secs", "value": 65},
                    {"@type": "PropertyValue", "name": "track_id", "value": 501},
                ],
            },
        },
        {"@type": "ListItem", "position": 4, "item": {"name": "Two"}},
        {"position": 5, "item": {"name": "Three", "additionalProperty": "track_id"}},
        {"position": 6, "item": {"name": "Four", "additionalProperty": [7, {"name": "track_id"}]}},
    ]
    json_ld = {"track": {"@type": "ItemList", "itemListElement": tracks}}

    release = parse_release(
        BandcampDocument(
            url=f"https://label.example.com/{path}",
            body=f"<div data-embed='{json.dumps(embed)}'></div>"
            f'<script type="application/ld+json">{json.dumps(json_ld)}</script>',
        )
    )

    assert release is not None
    assert release.title == title
    assert [(t.id, t.title, t.number, t.duration_seconds) for t in release.tracks] == [
        (501, "One", 3, 65),
        (None, "Two", 4, None),
        (None, "Three", 5, None),
        (None, "Four", 6, None),
    ]


def test_a_broken_json_ld_block_is_skipped() -> None:
    release = parse_release(
        BandcampDocument(
            url="https://label.example.com/album/five",
            body='<div data-tralbum=\'{"id": 5, "item_type": "album", "band_id": 100}\'></div>'
            '<script type="application/ld+json">{oops</script>'
            '<script type="application/ld+json">{"keywords": ["drone"]}</script>',
        )
    )

    assert release is not None
    assert release.tags == ("drone",)


@pytest.mark.parametrize("broken", ["{oops", "[1]"])
def test_a_broken_data_embed_is_skipped(broken: str) -> None:
    release = parse_release(
        BandcampDocument(
            url="https://label.example.com/album/five",
            body=f"<div data-embed='{broken}'></div>"
            '<div data-embed=\'{"tralbum_param": {"name": "a", "value": 5}, '
            '"band_id": 100, "art_id": 8}\'></div>',
        )
    )

    assert release is not None
    assert (release.id, release.art_id) == (5, 8)


@pytest.mark.parametrize("account", ["", "<div data-band='{\"id\": 100}'></div>"])
def test_a_broken_data_embed_does_not_read_as_no_release(account: str) -> None:
    page = BandcampDocument(
        url="https://label.example.com/album/five",
        body=f"{account}<div data-embed='{{oops'></div>",
    )

    with pytest.raises(BandcampParseError, match="malformed data-embed"):
        parse_release(page)


def test_parser_object_exposes_all_three_ports() -> None:
    parser = HtmlBandcampParser()
    doc = document("album", "https://label.example.com/album/five")

    assert parser.parse_release(doc) is not None
    assert parser.parse_listing(document("listing")) is not None
    assert parser.parse_account(document("account")) is not None
    assert parser.parse_search_page(search_document(load("search_html"))).hits


def test_only_what_a_page_shows_is_given_out_for_reading() -> None:
    body = (
        '<script type="application/ld+json">{"name": "Five"}</script>'
        """<div data-band='{"id": 1, "name": "Label"}'></div>"""
        """<div data-tralbum='{"trackinfo": [{"file": "https://play.example/x"}]}'></div>"""
    )

    assert embedded_data(body) == {
        "ld_json": [{"name": "Five"}],
        "band": {"id": 1, "name": "Label"},
    }
    assert embedded_data("<html></html>") == {}
