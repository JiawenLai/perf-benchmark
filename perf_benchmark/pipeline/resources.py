"""Register one close action, with optional early release and error preservation."""

from contextlib import AsyncExitStack
import logging

logger = logging.getLogger(__name__)


def own(scope: AsyncExitStack, close):
    pending = AsyncExitStack()
    pending.push_async_callback(close)

    async def unwind(exc_type, error, traceback):
        try:
            await pending.aclose()
        except BaseException:
            if error is None:
                raise
            logger.exception("resource close failed while handling %s", type(error).__name__)

    scope.push_async_exit(unwind)
    return pending.aclose
