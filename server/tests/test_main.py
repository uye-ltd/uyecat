from unittest.mock import patch

from uyecat.main import main


def test_main_calls_startup_sequence() -> None:
    with (
        patch("uyecat.main.setup_logging") as mock_logging,
        patch("uyecat.main.get_console") as mock_console,
        patch("uyecat.main.app") as mock_app,
    ):
        main()
        mock_logging.assert_called_once()
        mock_console.assert_called_once()
        mock_app.assert_called_once()
