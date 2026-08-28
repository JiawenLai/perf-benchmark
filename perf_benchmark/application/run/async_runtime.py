import asyncio
from typing import Callable, ParamSpec, TypeVar


_P = ParamSpec("_P")
_T = TypeVar("_T")


async def run_blocking(
    action: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs
) -> _T:
    task = asyncio.create_task(asyncio.to_thread(action, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    finally:
        await task
