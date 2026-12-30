"""One error type. `code` tells the agent what to do; `message` never holds secrets."""

BAD_INPUT = "BAD_INPUT"
NEED_SETUP = "NEED_SETUP"
NEED_LOGIN = "NEED_LOGIN"
BLOCKED = "BLOCKED"
RATE_LIMITED = "RATE_LIMITED"
NOT_FOUND = "NOT_FOUND"
SITE_CHANGED = "SITE_CHANGED"
TIMEOUT = "TIMEOUT"
BUSY = "BUSY"


class ReachError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
