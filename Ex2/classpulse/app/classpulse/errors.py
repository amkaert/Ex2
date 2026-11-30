"""One exception type for everything the user can cause (wrong code, empty comment, ...)."""


class AppError(ValueError):
    """An expected problem. Its message is shown to the user as-is."""


def to_int(value, message):
    """Converts user input to a whole number, or raises AppError(message)."""
    if isinstance(value, bool):
        raise AppError(message)
    if isinstance(value, float) and not value.is_integer():
        raise AppError(message)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise AppError(message) from None
