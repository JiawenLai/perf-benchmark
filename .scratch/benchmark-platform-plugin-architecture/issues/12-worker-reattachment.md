# 12 — 恢复观察仍存活的 worker

**What to build:** Web Host 重启后根据持久状态重新发现并观察仍运行的 worker，不创建重复 Trial。

**Blocked by:** 08 — 实现独立 Run worker 生命周期; 10 — 实现 Web 控制面的 Run API; 11 — 通过 SSE 发布 Run 状态和持久化事件

**Status:** resolved

- [x] Host 重启后能列出运行中、已完成和异常的 Run。
- [x] 仍存活 worker 可重新建立观察连接。
- [x] 不会因重新加载 Web plugin 或 API 而重新创建 ComponentGraph。
- [x] 已退出 worker 的状态来自持久事实和终止记录。
- [x] 重连测试证明不会产生重复 Attempt。

## Resolution evidence

Commit `0bbc88c` persists worker descriptors and terminal records, supports
observation reattachment without reassembly, and derives exited-worker state
from durable records. `tests/test_worker_supervisor.py` covers Host restart,
live attachment, immutable graph identity, terminal discovery, and no duplicate
Attempt creation.
