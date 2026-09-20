from unittest.mock import patch

from spotify_scraper.main import main


def test_main_calls_startup_sequence() -> None:
    with (
        patch("spotify_scraper.main.setup_logging") as mock_logging,
        patch("spotify_scraper.main.get_console") as mock_console,
        patch("spotify_scraper.main.app") as mock_app,
    ):
        main()
        mock_logging.assert_called_once()
        mock_console.assert_called_once()
        mock_app.assert_called_once()
