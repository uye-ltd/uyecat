class NullProgressReporter:
    """No-op reporter used when the caller does not render progress."""

    def set_total(self, total: int) -> None:  # noqa: ARG002
        return

    def advance(self, step: int = 1) -> None:  # noqa: ARG002
        return
