"""肥鱼饭桌 · 记忆与日程（可以独立跑，也可以接记忆库）

跟 memory_companion 的关系是**可选**的：

    装了它、桥也开着  ->  走它的桥，只写「日程片段」，一条都碰不到它的主记忆
    没装 / 没开桥     ->  用插件自己的 memory.json，功能一样，只是少了跨插件的回想

设置项 ``memory_backend``：

    auto       默认。有 companion 就联动，没有就自己记
    companion  强制联动。没装就什么都不记（安静跳过，不报错）
    builtin    强制自己记。哪怕装了 companion 也不去碰

数据都在 ``data/plugin_data/astrbot_plugin_feiyu_kitchen/memory.json``：

    {"version": 1,
     "schedule": [{"id","content","day","at","crave","source"}],
     "memories": [{"id","content","day","at","tags"}]}

哪天想把独立记的东西交给 memory_companion，调 ``migrate_to_companion()``，
它会把 schedule 里的每一条喂给 ``bridge.record_schedule_fragment``，
成功一条标一条（``migrated: true``），迁移完原数据还留着，不删。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from astrbot.api import logger

from .store import new_id, stamp

MAX_SCHEDULE = 1200
MAX_MEMORIES = 800

BACKEND_AUTO = "auto"
BACKEND_COMPANION = "companion"
BACKEND_BUILTIN = "builtin"


def _blank() -> dict:
    return {"version": 1, "schedule": [], "memories": []}


class MemoryHub:
    """记忆 / 日程的统一入口。上层不用关心到底是谁在记。"""

    def __init__(self, plugin):
        self.plugin = plugin
        self.path = Path(plugin.data_dir) / "memory.json"
        self.data = self._load()

    # ---------------- 落盘 ----------------
    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _blank()
        except Exception:
            logger.exception("[肥鱼饭桌] memory.json 读不进来，先用空的")
            return _blank()
        if not isinstance(raw, dict):
            return _blank()
        base = _blank()
        for key, default in base.items():
            base[key] = raw.get(key, default)
        if not isinstance(base["schedule"], list):
            base["schedule"] = []
        if not isinstance(base["memories"], list):
            base["memories"] = []
        return base

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.path)
        except Exception:
            logger.exception("[肥鱼饭桌] memory.json 写不进去")

    # ---------------- 后端探测 ----------------
    def companion_bridge(self):
        """拿 memory_companion 的 bridge。拿不到返回 None。"""
        mod = sys.modules.get("astrbot_plugin_memory_companion.main")
        if mod is None:
            # AstrBot 有时用别的模块名加载插件，先在已加载的里面找
            for name, cand in list(sys.modules.items()):
                if "astrbot_plugin_memory_companion" in name and hasattr(
                    cand, "get_active_bridge"
                ):
                    mod = cand
                    break
        if mod is None:
            return None
        getter = getattr(mod, "get_active_bridge", None)
        if getter is None:
            return None
        try:
            return getter()
        except Exception:
            return None

    def companion_loaded(self) -> bool:
        """插件装没装、活没活。只判断「在不在」，不依赖桥开没开。"""
        try:
            md = self.plugin.context.get_registered_star(
                "astrbot_plugin_memory_companion"
            )
            if md and getattr(md, "star_cls", None) is not None:
                return True
        except Exception:
            pass
        if self.companion_bridge() is not None:
            return True
        for name in list(sys.modules):
            if "astrbot_plugin_memory_companion" in name:
                return True
        return False

    def setting(self) -> str:
        s = self.plugin.store.data.get("settings") or {}
        want = str(s.get("memory_backend") or BACKEND_AUTO).strip().lower()
        if want not in (BACKEND_AUTO, BACKEND_COMPANION, BACKEND_BUILTIN):
            want = BACKEND_AUTO
        return want

    def backend(self) -> str:
        """实际在用哪个：'companion' 还是 'builtin'。"""
        want = self.setting()
        if want == BACKEND_BUILTIN:
            return BACKEND_BUILTIN
        if want == BACKEND_COMPANION:
            return BACKEND_COMPANION
        return BACKEND_COMPANION if self.companion_loaded() else BACKEND_BUILTIN

    def is_linked(self) -> bool:
        """是不是真的能写进 companion（不仅是想要）。"""
        return self.backend() == BACKEND_COMPANION and self.companion_bridge() is not None

    # ---------------- 写 ----------------
    def record_schedule(
        self, content: str, *, crave: bool = False, source: str = ""
    ) -> dict:
        """往内置日程里记一条（不管后端选的是谁，内置的这本流水都留着）。

        留着的原因：万一以后 companion 卸了、或者想迁移，手上得有底账。
        """
        text = str(content or "").strip()[:200]
        if not text:
            return {}
        row = {
            "id": new_id(),
            "content": text,
            "day": stamp()[:10],
            "at": stamp(),
            "crave": bool(crave),
            "source": str(source or "")[:40],
            "migrated": False,
        }
        self.data["schedule"].insert(0, row)
        if len(self.data["schedule"]) > MAX_SCHEDULE:
            del self.data["schedule"][MAX_SCHEDULE:]
        self._save()
        return row

    def remember(self, content: str, *, tags: list | None = None) -> dict:
        """记一件值得回想的事（会出现在「她记得的几件事」里）。"""
        text = str(content or "").strip()[:200]
        if not text:
            return {}
        row = {
            "id": new_id(),
            "content": text,
            "day": stamp()[:10],
            "at": stamp(),
            "tags": [str(t)[:12] for t in (tags or [])][:4],
        }
        self.data["memories"].insert(0, row)
        if len(self.data["memories"]) > MAX_MEMORIES:
            del self.data["memories"][MAX_MEMORIES:]
        self._save()
        return row

    async def remember_or_schedule(
        self,
        content: str,
        *,
        crave: bool = False,
        tags: list | None = None,
        link: bool = True,
    ) -> bool:
        """一条内容同时记两处，再按后端决定要不要递给 companion。

        link=False 表示这次只记内置、不递给记忆库（比如嘴馋那条不想进它的日程）。

        返回：有没有真的写进 companion。
        """
        text = str(content or "").strip()[:200]
        if not text:
            return False
        self.record_schedule(text, crave=crave, source="kitchen")
        self.remember(text, tags=tags)
        if not link or not self.is_linked():
            return False
        try:
            await self.companion_bridge().record_schedule_fragment(
                content=text,
                source_plugin=getattr(self.plugin, "_plugin_name", "astrbot_plugin_feiyu_kitchen"),
                session_id="feiyu_kitchen",
            )
            return True
        except Exception:
            logger.debug("[肥鱼饭桌] 日程片段写不进记忆库", exc_info=True)
            return False

    # ---------------- 读 ----------------
    def recent_memories(self, limit: int = 6) -> list[str]:
        out = []
        for row in self.data.get("memories", [])[:limit]:
            text = str(row.get("content") or "").strip()
            if text:
                out.append(text[:90])
        return out

    def recent_schedule(self, limit: int = 20) -> list[dict]:
        return list(self.data.get("schedule", [])[:limit])

    def today_schedule(self) -> list[dict]:
        day = stamp()[:10]
        return [r for r in self.data.get("schedule", []) if r.get("day") == day]

    def stats(self) -> dict:
        pend = [r for r in self.data.get("schedule", []) if not r.get("migrated")]
        return {
            "backend": self.backend(),
            "setting": self.setting(),
            "companion_loaded": self.companion_loaded(),
            "companion_bridge": self.companion_bridge() is not None,
            "schedule": len(self.data.get("schedule", [])),
            "memories": len(self.data.get("memories", [])),
            "unmigrated": len(pend),
            "today": len(self.today_schedule()),
        }

    # ---------------- 迁移 ----------------
    async def migrate_to_companion(self, limit: int = 500) -> dict:
        """把内置日程里还没迁过的，逐条递给 companion 的 record_schedule_fragment。"""
        bridge = self.companion_bridge()
        if bridge is None:
            return {"ok": False, "reason": "记忆库没接上（没装，或者桥没开）", "done": 0}
        done = 0
        failed = 0
        pend = [r for r in self.data.get("schedule", []) if not r.get("migrated")]
        for row in pend[:limit]:
            text = str(row.get("content") or "").strip()
            if not text:
                row["migrated"] = True
                continue
            try:
                await bridge.record_schedule_fragment(
                    content=text[:200],
                    source_plugin="astrbot_plugin_feiyu_kitchen",
                    session_id="feiyu_kitchen",
                )
                row["migrated"] = True
                done += 1
            except Exception:
                failed += 1
                logger.debug("[肥鱼饭桌] 迁移这一条没成：%s", text[:40], exc_info=True)
        self._save()
        return {"ok": True, "done": done, "failed": failed, "left": len(pend) - done}

    def clear_builtin(self, what: str = "all") -> int:
        """清掉内置的。what: all / schedule / memories"""
        n = 0
        if what in ("all", "schedule"):
            n += len(self.data.get("schedule", []))
            self.data["schedule"] = []
        if what in ("all", "memories"):
            n += len(self.data.get("memories", []))
            self.data["memories"] = []
        self._save()
        return n

    def export(self) -> dict:
        return {
            "version": 1,
            "exported_at": stamp(),
            "schedule": list(self.data.get("schedule", [])),
            "memories": list(self.data.get("memories", [])),
        }
