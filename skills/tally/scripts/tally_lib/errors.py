"""Exception types mapped to CLI exit codes."""

EXIT_OK = 0
EXIT_GATE = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 3
EXIT_FAILED = 4


class TallyError(Exception):
    exit_code = EXIT_FAILED
    code = "failed"

    def __init__(self, message, code=None):
        super().__init__(message)
        if code:
            self.code = code


class UsageError(TallyError):
    """Bad command line arguments or unusable option values."""

    exit_code = EXIT_USAGE
    code = "usage_error"


class BlockedError(TallyError):
    """A boundary, authorization or capability prevents the operation."""

    exit_code = EXIT_BLOCKED
    code = "blocked"


class InputError(TallyError):
    """The input is unusable (unsupported format, unreadable, empty)."""

    exit_code = EXIT_FAILED
    code = "unusable_input"
