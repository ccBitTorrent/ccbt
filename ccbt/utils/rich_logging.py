"""Rich logging integration for ccBitTorrent.

Provides Rich-based logging handlers and formatters with i18n support.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, ClassVar, Optional

if TYPE_CHECKING:
    from rich.console import Console

try:
    from rich.console import Console as RichConsole
    from rich.logging import RichHandler as _RichHandler
    from rich.markup import escape as _rich_escape
    from rich.text import Text

    _RICH_AVAILABLE = True
    RichHandler = _RichHandler  # type: ignore[assignment]
except ImportError:
    _RICH_AVAILABLE = False

    # Fallback classes
    class RichHandler(logging.Handler):  # type: ignore[misc]
        """Fallback RichHandler when rich is not available."""

    def _rich_escape(text: str) -> str:
        return text

    RichConsole = None  # type: ignore[assignment,misc]
    Text = None  # type: ignore[assignment,misc]


from ccbt.utils.style_policy import (
    LOG_ACTION_PATTERNS,
    color_for_log_level,
    colorize_action_text,
    format_log_method_name,
)


class CorrelationRichHandler(RichHandler):  # type: ignore[misc]
    """RichHandler with correlation ID support and enhanced formatting.

    Note: Icons/emojis have been removed per user preference.
    Method names are colored pink (#ff69b4), action text is colored bright cyan,
    and ALL_CAPS words (like HANDSHAKE_COMPLETE, MESSAGE) are colored orange.
    """

    # Icons removed - no longer using emojis in log messages
    LEVEL_ICONS: ClassVar[dict[str, str]] = {}

    # Colors for log levels
    LEVEL_COLORS: ClassVar[dict[str, str]] = {
        "DEBUG": color_for_log_level("DEBUG"),
        "TRACE": color_for_log_level("TRACE"),
        "INFO": color_for_log_level("INFO"),
        "WARNING": color_for_log_level("WARNING"),
        "ERROR": color_for_log_level("ERROR"),
        "CRITICAL": color_for_log_level("CRITICAL"),
    }

    # Patterns for action text that should be colored bright cyan
    ACTION_PATTERNS: ClassVar[tuple[str, ...]] = LOG_ACTION_PATTERNS

    def __init__(
        self,
        *args: Any,
        console: Optional[Console] = None,
        show_colors: bool = True,
        **kwargs: Any,
    ) -> None:
        """Initialize RichHandler with correlation ID filter.

        Args:
            *args: Positional arguments for RichHandler
            console: Optional Rich Console instance
            show_colors: Whether to use colors for log levels
            **kwargs: Keyword arguments for RichHandler

        """
        if not _RICH_AVAILABLE:
            # Fallback to StreamHandler if Rich not available
            super().__init__(*args, **kwargs)
            return

        # Set default console if not provided
        if console is None:
            import os
            import sys

            is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
            force_rich = os.environ.get("CCBT_FORCE_RICH") == "1"
            console = RichConsole(
                file=sys.stdout,
                markup=True,
                force_terminal=bool(is_tty or force_rich),
                no_color=not (is_tty or force_rich),
                legacy_windows=False,
                color_system="auto" if (is_tty or force_rich) else None,
            )

        self.show_colors = show_colors

        # CRITICAL: RichHandler does NOT process markup by default
        # We must pass markup=True to RichHandler constructor to enable markup processing
        # This allows Rich markup like [#ff69b4]text[/#ff69b4] to be rendered
        # Only set if not already in kwargs to avoid duplicate argument error
        if "markup" not in kwargs:
            kwargs["markup"] = True  # Enable Rich markup processing in RichHandler

        super().__init__(*args, console=console, **kwargs)  # type: ignore[misc]

    def _colorize_action_text(self, message: str) -> str:
        """Colorize action/operation text in the message with bright cyan.

        Also colorizes ALL_CAPS words (like HANDSHAKE_COMPLETE, MESSAGE) in orange.

        Args:
            message: Original log message

        Returns:
            Message with action text and ALL_CAPS words colorized

        """
        if not _RICH_AVAILABLE:
            return message

        return colorize_action_text(message)

    def emit(self, record: logging.LogRecord) -> None:
        """Emit a log record with correlation ID, method name coloring, and action text coloring."""
        orig_msg = record.msg
        orig_args = record.args
        try:
            # Add correlation ID to record (lazy import to avoid circular dependency)
            if not hasattr(record, "correlation_id"):
                try:
                    from ccbt.utils.logging_config import correlation_id

                    record.correlation_id = correlation_id.get() or "no-correlation-id"
                except ImportError:
                    record.correlation_id = "no-correlation-id"

            # Process message with colorization if Rich is available
            if _RICH_AVAILABLE:
                original_msg = record.getMessage()
                func_name = getattr(record, "funcName", "unknown")

                # Escape literal brackets in runtime values (torrent names like
                # `[AppDoze]`, list reprs, IPv6 `[::1]`) BEFORE injecting Rich
                # markup tags so RichHandler never raises MarkupError!
                safe_msg = (
                    original_msg
                    if getattr(record, "rich_markup", False)
                    else _rich_escape(original_msg)
                )
                colored_msg = self._colorize_action_text(safe_msg)
                method_name = format_log_method_name(func_name)
                if method_name and method_name != colored_msg:
                    formatted_msg = f"{method_name} {colored_msg}"
                else:
                    formatted_msg = colored_msg

                record.msg = formatted_msg
                record.args = ()

            super().emit(record)
        except Exception:
            self.handleError(record)
        finally:
            # Restore original record payload so downstream file handlers / caplog
            # never see injected [#ff69b4] Rich markup tags.
            record.msg = orig_msg
            record.args = orig_args

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802  # Override parent method
        """Handle errors during logging to prevent circular errors."""
        import sys

        try:
            plain = strip_rich_markup(record.getMessage())
            sys.stderr.write(f"{record.levelname} {record.name}: {plain}\n")
            sys.stderr.flush()
        except Exception:
            pass


class RichFormatter(logging.Formatter):
    """Formatter that preserves Rich markup in log messages."""

    def __init__(
        self,
        *args: Any,
        preserve_rich_markup: bool = True,
        **kwargs: Any,
    ) -> None:
        """Initialize Rich formatter.

        Args:
            *args: Positional arguments for Formatter
            preserve_rich_markup: Whether to preserve Rich markup in messages
            **kwargs: Keyword arguments for Formatter

        """
        super().__init__(*args, **kwargs)
        self.preserve_rich_markup = preserve_rich_markup

    def format(self, record: logging.LogRecord) -> str:
        """Format log record, preserving Rich markup if enabled."""
        # Get the formatted message
        message = super().format(record)

        # If preserving Rich markup, ensure it's not stripped
        if self.preserve_rich_markup and _RICH_AVAILABLE:
            # Rich markup is already in the message, just return it
            return message

        return message


def strip_rich_markup(text: str) -> str:
    """Strip Rich markup from text for file logging.

    Args:
        text: Text with Rich markup

    Returns:
        Text without Rich markup

    """
    if not _RICH_AVAILABLE:
        return text

    # Remove Rich markup tags like [red], [bold], etc.
    # Pattern matches [tag], [tag=value], [/tag]
    pattern = r"\[/?[^\]]+\]"
    return re.sub(pattern, "", text)


class FileFormatter(logging.Formatter):
    """Formatter for file output that strips Rich markup."""

    def format(self, record: logging.LogRecord) -> str:
        """Format log record, stripping Rich markup for file output."""
        # First format normally
        formatted = super().format(record)

        # Strip Rich markup for file output
        return strip_rich_markup(formatted)


def create_rich_handler(
    console: Optional[Console] = None,
    level: int = logging.INFO,
    show_path: bool = False,
    rich_tracebacks: bool = True,
    show_colors: bool = True,
) -> logging.Handler:
    """Create a RichHandler with correlation ID support and method name coloring.

    Args:
        console: Optional Rich Console instance
        level: Log level
        show_path: Whether to show file paths in log output
        rich_tracebacks: Whether to use rich tracebacks
        show_colors: Whether to use colors for log levels

    Returns:
        Configured RichHandler instance

    Note:
        Icons/emojis have been removed. Method names are colored pink.
        Action text (like "PIECE_MANAGER:", "Sent 1 REQUEST") is colored bright cyan.
        ALL_CAPS words (like HANDSHAKE_COMPLETE, MESSAGE) are colored orange.

    """
    if not _RICH_AVAILABLE:
        # Fallback to StreamHandler
        import sys

        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(level)
        return handler

    if console is None:
        import os
        import sys

        is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        force_rich = os.environ.get("CCBT_FORCE_RICH") == "1"
        console = RichConsole(
            file=sys.stdout,
            force_terminal=bool(is_tty or force_rich),
            force_interactive=False,
            no_color=not (is_tty or force_rich),
            width=None if is_tty else 200,
            legacy_windows=False,
            markup=True,
        )

    return CorrelationRichHandler(
        console=console,
        level=level,
        show_path=show_path,
        rich_tracebacks=rich_tracebacks,
        show_colors=show_colors,
    )


# i18n logging helpers
def log_info_translated(
    logger: logging.Logger,
    message: str,
    *args: Any,
    **kwargs: Any,
) -> None:
    """Log an info message with i18n translation and Rich markup support.

    Args:
        logger: Logger instance
        message: Message to translate and log (supports Rich markup)
        *args: Format arguments
        **kwargs: Additional logging arguments

    """
    try:
        from ccbt.i18n import _

        translated = _(message)
        logger.info(translated, *args, **kwargs)
    except Exception:
        # Fallback if i18n not available
        logger.info(message, *args, **kwargs)


def log_error_translated(
    logger: logging.Logger,
    message: str,
    *args: Any,
    **kwargs: Any,
) -> None:
    """Log an error message with i18n translation and Rich markup support.

    Args:
        logger: Logger instance
        message: Message to translate and log (supports Rich markup)
        *args: Format arguments
        **kwargs: Additional logging arguments

    """
    try:
        from ccbt.i18n import _

        translated = _(message)
        logger.error(translated, *args, **kwargs)
    except Exception:
        # Fallback if i18n not available
        logger.exception(message, *args, **kwargs)


def log_warning_translated(
    logger: logging.Logger,
    message: str,
    *args: Any,
    **kwargs: Any,
) -> None:
    """Log a warning message with i18n translation and Rich markup support.

    Args:
        logger: Logger instance
        message: Message to translate and log (supports Rich markup)
        *args: Format arguments
        **kwargs: Additional logging arguments

    """
    try:
        from ccbt.i18n import _

        translated = _(message)
        logger.warning(translated, *args, **kwargs)
    except Exception:
        # Fallback if i18n not available
        logger.warning(message, *args, **kwargs)


def log_debug_translated(
    logger: logging.Logger,
    message: str,
    *args: Any,
    **kwargs: Any,
) -> None:
    """Log a debug message with i18n translation and Rich markup support.

    Args:
        logger: Logger instance
        message: Message to translate and log (supports Rich markup)
        *args: Format arguments
        **kwargs: Additional logging arguments

    """
    try:
        from ccbt.i18n import _

        translated = _(message)
        logger.debug(translated, *args, **kwargs)
    except Exception:
        # Fallback if i18n not available
        logger.debug(message, *args, **kwargs)
