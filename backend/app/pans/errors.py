class LoginRejected(Exception):
    pass


class ProviderClosed(Exception):
    def __init__(self) -> None:
        super().__init__("暂未开放")


class PathNotFound(Exception):
    pass


class WrongPassword(Exception):
    pass


class InvalidLink(Exception):
    pass


class DuplicateName(Exception):
    pass


class RateLimited(Exception):
    pass


class TransferFailed(Exception):
    pass


class RiskVerifyRequired(Exception):
    """Baidu filemanager returned errno=132 and needs SMS/email verification."""

    def __init__(
        self,
        authwidget: dict[str, str],
        channels: dict | None = None,
        message: str = "百度要求安全验证后才能继续操作",
    ) -> None:
        super().__init__(message)
        self.authwidget = authwidget
        self.channels = channels or {}
        self.message = message


class NotAFile(Exception):
    pass


class UploadCancelled(Exception):
    pass
