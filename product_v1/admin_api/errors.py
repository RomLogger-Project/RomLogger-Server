"""Uniform JSON errors for the management API. Messages never carry secrets."""


class AdminHTTPError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def unauthorized() -> AdminHTTPError:
    return AdminHTTPError(401, "unauthorized", "認証が必要です")


def forbidden() -> AdminHTTPError:
    return AdminHTTPError(403, "forbidden", "この操作は許可されていません")


def not_found(what: str = "対象") -> AdminHTTPError:
    return AdminHTTPError(404, "not_found", f"{what}が見つかりません")


def bad_request(message: str, code: str = "invalid_request") -> AdminHTTPError:
    return AdminHTTPError(422, code, message)
