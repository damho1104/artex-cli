class CliError(Exception):
    """사용자에게 그대로 보여 줄 오류."""

    exit_code = 1


class UsageError(CliError):
    exit_code = 2


class LoginRequired(CliError):
    exit_code = 3


class ApiError(CliError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
