"""
异步 DAG 进度追踪器。

使用 tqdm 实现多行并发进度条。通过 run_dag() 注入到各 Op 实例，
Op 在循环体内调用 tracker.update() 推进进度。

设计：DummyTracker 作为 BaseOp 的缺省 tracker，所有方法为空操作。
Op 内部无需任何 if 守卫，直接调用 self.tracker.update() 即可。
"""
from __future__ import annotations

# [原代码] 修改前：
# from typing import Optional
# [修改后]
import time
from typing import Any, Callable, Optional

from loguru import logger
from tqdm import tqdm


class DummyTracker:
    """空操作追踪器，作为 BaseOp.tracker 的缺省值。

    所有方法均为 no-op。
    """

    def pre_register(self, name: str) -> None:
        pass

    def create_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
        unit: str = "imgs",
    ) -> None:
        pass

    def update(self, name: str, n: int = 1) -> None:
        pass

    def set_description(self, name: str, desc: str) -> None:
        pass

    def reset_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
    ) -> None:
        pass

    def close_bar(self, name: str) -> None:
        pass

    def close_all(self) -> None:
        pass


class EventTracker(DummyTracker):
    """把进度转成字典事件交给 emit，供 --events 和后台任务使用。

    同一阶段默认最多每 0.5 秒一条；开始和完成必定发出。percent 是全部限速
    节点的平均完成度，与界面进度条算法一致，完成前最多 99。
    """

    def __init__(self, emit: Callable[[dict[str, Any]], None],
                 interval_s: float = 0.5) -> None:
        self._emit = emit
        self._interval = interval_s
        self._started = time.monotonic()
        self._names: set[str] = set()
        self._bars: dict[str, dict[str, Any]] = {}
        self._last: dict[str, float] = {}

    def pre_register(self, name: str) -> None:
        self._names.add(name)

    def create_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
        unit: str = "imgs",
    ) -> None:
        self._names.add(name)
        self._bars[name] = {"total": total, "done": 0, "title": desc or name}
        self._send(name, force=True)

    def update(self, name: str, n: int = 1) -> None:
        bar = self._bars.get(name)
        if bar is not None:
            bar["done"] = min(bar["done"] + n, bar["total"])
            self._send(name, force=bar["done"] >= bar["total"])

    def set_description(self, name: str, desc: str) -> None:
        if name in self._bars:
            self._bars[name]["title"] = desc

    def reset_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
    ) -> None:
        self.create_bar(name, total, desc)

    def _send(self, name: str, *, force: bool) -> None:
        now = time.monotonic()
        if not force and now - self._last.get(name, 0.0) < self._interval:
            return
        self._last[name] = now
        bar = self._bars[name]
        done = sum(b["done"] / b["total"] for b in self._bars.values()
                   if b["total"] > 0)
        self._emit({
            "event": "progress",
            "stage": name,
            "title": bar["title"],
            "done": bar["done"],
            "total": bar["total"],
            "percent": min(int(done / max(len(self._names), 1) * 100), 99),
            "elapsed_s": round(now - self._started, 1),
        })


class ProgressTracker(DummyTracker):
    """DAG 全局进度追踪器，管理多个 tqdm 进度条。"""

    def __init__(self) -> None:
        self._bars: dict[str, tqdm] = {}
        self._position: int = 0  # 下一个 bar 的行号

    def create_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
        unit: str = "imgs",
    ) -> None:
        """为一个 Op 创建进度条。"""
        bar = tqdm(
            total=total,
            desc=desc or name,
            unit=unit,
            position=self._position,
            dynamic_ncols=True,
            leave=True,
        )
        self._bars[name] = bar
        self._position += 1

    def update(self, name: str, n: int = 1) -> None:
        """推进指定 Op 的进度。"""
        bar = self._bars.get(name)
        if bar is not None:
            bar.update(n)

    def set_description(self, name: str, desc: str) -> None:
        """更新进度条描述文字（用于阶段切换）。"""
        bar = self._bars.get(name)
        if bar is not None:
            bar.set_description(desc)

    def reset_bar(
        self,
        name: str,
        total: int,
        desc: Optional[str] = None,
    ) -> None:
        """重置进度条（用于 SigmaClipping 的阶段切换）。"""
        bar = self._bars.get(name)
        if bar is not None:
            bar.reset(total=total)
            if desc:
                bar.set_description(desc)

    def close_bar(self, name: str) -> None:
        """关闭单个进度条。"""
        bar = self._bars.pop(name, None)
        if bar is not None:
            bar.close()

    def close_all(self) -> None:
        """关闭所有进度条。"""
        for bar in self._bars.values():
            bar.close()
        self._bars.clear()
        self._position = 0


