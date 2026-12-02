"""肥鱼饭桌 · 主程序

一张饭桌：食物池、三餐与加餐、突然想吃、旅行美食、下厨计划、忌口、今日吃喝、健康彩蛋。
聊天里用短命令点菜，面板里改细节。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.star.filter.command import GreedyStr

import astrbot.api.message_components as Comp

from . import cardsync
from .forage import Forager
from .memory import MemoryHub
from .page_api import KitchenPageApi
from .store import CATEGORIES, MEAL_LABELS, TAG_PRESETS, KitchenStore
from .work import describe as describe_job
from .work import roll_job

PLUGIN_NAME = "astrbot_plugin_feiyu_kitchen"

# 上下文触发前的本地预筛：聊到这些词才值得去问模型，省钱也省时间
FOOD_HINTS = (
    "吃",
    "饿",
    "馋",
    "饭",
    "菜",
    "面",
    "粉",
    "粥",
    "汤",
    "零食",
    "小吃",
    "夜宵",
    "宵夜",
    "外卖",
    "食堂",
    "下厨",
    "做饭",
    "火锅",
    "烧烤",
    "烤串",
    "串串",
    "炸鸡",
    "汉堡",
    "披萨",
    "寿司",
    "刺身",
    "螺蛳粉",
    "麻辣烫",
    "小龙虾",
    "奶茶",
    "咖啡",
    "可乐",
    "果汁",
    "甜品",
    "蛋糕",
    "冰淇淋",
    "冰激凌",
    "雪糕",
    "水果",
    "西瓜",
    "芒果",
    "草莓",
    "葡萄",
    "牛肉",
    "猪肉",
    "鸡肉",
    "排骨",
    "鱼",
    "虾",
    "蟹",
    "生蚝",
    "皮皮虾",
    "海胆",
    "包子",
    "饺子",
    "馄饨",
    "煎饼",
    "月饼",
    "粽子",
)

# 聊天里「被投喂 / 被塞钱」的预筛词，命中才去问模型
FEED_HINTS = (    "喂",
    "投喂",
    "投食",
    "张嘴",
    "给你买",
    "给你带",
    "请你吃",
    "请客",
    "赏你",
    "转",
    "红包",
    "塞",
    "发你",
    "零花",
    "打钱",
    "给钱",
    "块钱",
    "块零",
)

def _num(settings: dict, key: str, default, cast=float):
    """读设置里的数字。0 是合法值，不能被 `or` 吞掉。"""
    v = settings.get(key)
    if v is None or v == "":
        return default
    try:
        return cast(v)
    except Exception:
        return default


def _notify_on(settings: dict) -> bool:
    """记下食物之后要不要在聊天里说一声。`auto_notify` 是新开关，`auto_add_speak` 算老名字。"""
    if settings.get("auto_notify"):
        return True
    return bool(settings.get("auto_add_speak", False))


# 吃东西时去群里冒泡说的话
EAT_BUBBLES = (
    "（尾巴晃了晃）有点馋了……先吃点{name}",
    "偷偷吃一口{name}，{meal}就这样吧",
    "{name}到手了，先不聊了，趁热",
    "（捧着一份{name}）嗯……谁也别抢",
    "有点饿，来点{name}垫一垫",
    "刚坐下，{name}配一杯冰的，美滋滋",
    "（小声）{meal}就吃{name}了，今天犯懒",
    "{name}刚出锅，我先替你们尝尝",
)

HELP_TEXT = """🍚 肥鱼饭桌
吃什么 —— 抽一顿
觅食 海鲜 5 —— 让肥鱼自己去菜场转一圈，找几道新的
嘴馋 —— 现在就跑去说想吃什么
想想吃啥 —— 看看刚才聊的有没有把馋虫勾出来
记一笔 想吃的 —— 攒进心愿单
想吃单 / 吃到了 火锅 —— 看清单、划掉
旅行心愿 潮汕 | 牛肉火锅,牛肉丸 —— 存目的地
旅行清单 / 打卡 潮汕
下厨 番茄炒蛋 / 下厨清单 / 做好了 番茄炒蛋
忌口 香菜 | 吃了要命 —— 抽餐会避开
爱吃 白灼虾 | 要q弹的 —— 记进口味本，抽餐会偏向它
不爱了 白灼虾 / 口味 —— 翻口味本
吃过记 白灼虾 好吃 —— 记一条吃后感
待审 / 过审 螺蛳粉 / 不要 螺蛳粉 / 全过 —— 聊天里抠出来的吃的，你点头才算数
打工 / 钱包 —— 出去挣点饭钱、看余额
买 白灼虾 —— 用挣来的钱买一份吃
投喂 白灼虾 / 投喂 200 —— 你请的，不花她自己的钱
工资卡 / 结工资 —— 看排班工坊记的工时，把工钱结进钱包
记忆状态 / 迁移日程 / 记忆后端 builtin —— 日程和记忆记在哪儿、要不要搬去记忆库
记吃了 一碗泡面 / 今天吃了
面板：「肥鱼饭桌」插件页"""


@register(
    PLUGIN_NAME,
    "宁",
    "肥鱼饭桌：食物池、三餐加餐、主动嘴馋、口味本、打工钱包、工资卡、投喂、心愿单、旅行、下厨、忌口、今日汇总、群里冒泡",
    "v0.11.0",
)
class FeiyuKitchen(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        data_dir = StarTools.get_data_dir("astrbot_plugin_feiyu_kitchen")
        self.data_dir = data_dir
        self._plugin_name = PLUGIN_NAME
        self.store = KitchenStore(data_dir, config)
        self.memory = MemoryHub(self)
        self.forager = Forager(self)
        self._ticker: asyncio.Task | None = None
        self._fired: list[str] = []
        self._last_umo: str = ""
        self._last_private_umo: str = ""
        self._last_group_umo: str = ""
        self._recent: dict[str, list] = {}
        self._ctx_last: dict[str, float] = {}
        self._feed_last: dict[str, float] = {}
        self._auto_add_last: dict[str, float] = {}
        self._bubble_last: float = 0.0
        self._api = KitchenPageApi(self)

    async def initialize(self):
        self._migrate_settings()
        try:
            self._api.register()
        except Exception:
            logger.exception("[肥鱼饭桌] 面板接口注册失败，聊天命令仍可用")
        self._ticker = asyncio.create_task(self._tick_loop())
        logger.info("[肥鱼饭桌] 已摆好桌子")

    def _migrate_settings(self):
        """老版本的 companion_schedule 默认关；新版本默认开（装了记忆库就联动）。

        只在「还没有 memory_backend 这个键」的老数据上跑一次，跑完就不会再动。
        """
        s = self.store.data.get("settings") or {}
        if "memory_backend" in s:
            return
        patch: dict = {"memory_backend": "auto"}
        if s.get("companion_schedule") is False:
            patch["companion_schedule"] = True
        try:
            self.store.patch_settings(patch)
            logger.info(
                "[肥鱼饭桌] 记忆设置迁移完成：后端 auto，递给记忆库=%s",
                patch.get("companion_schedule", s.get("companion_schedule")),
            )
        except Exception:
            logger.exception("[肥鱼饭桌] 记忆设置迁移没成，用默认值继续")

    async def terminate(self):
        if self._ticker and not self._ticker.done():
            self._ticker.cancel()
            try:
                await self._ticker
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

    # ---------------- 记录会话 ----------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def _remember_umo(self, event: AstrMessageEvent):
        umo = getattr(event, "unified_msg_origin", "") or ""
        if not umo:
            return
        self._last_umo = umo
        if ":GroupMessage:" in umo or ":Group:" in umo:
            self._last_group_umo = umo
        elif ":FriendMessage:" in umo:
            self._last_private_umo = umo
        try:
            text = (getattr(event, "message_str", "") or "").strip()
            if not text:
                return
            who = ""
            try:
                who = event.get_sender_name() or ""
            except Exception:
                who = ""
            buf = self._recent.setdefault(umo, [])
            buf.append((time.time(), who[:12], text[:200]))
            if len(buf) > 40:
                del buf[:20]
        except Exception:
            pass

    # ---------------- 定时 ----------------
    async def _tick_loop(self):
        await asyncio.sleep(6)
        while True:
            try:
                await self._tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("[肥鱼饭桌] 定时任务出错")
            await asyncio.sleep(20)

    async def _tick_once(self):
        s = self.store.data.get("settings") or {}
        current = datetime.now()
        hhmm = current.strftime("%H:%M")
        day = current.strftime("%Y-%m-%d")

        # 嘴馋不归 push_enabled 管，它自己一个开关
        if s.get("crave_enabled", True):
            for idx, at in enumerate(s.get("crave_times") or []):
                if str(at) == hhmm:
                    await self._fire(
                        f"{day} {hhmm} crave {idx}", lambda: self._crave_push()
                    )

        if not s.get("push_enabled", True):
            return

        meal_times = s.get("meal_times") or {}
        for meal, at in meal_times.items():
            if meal not in ("breakfast", "lunch", "dinner"):
                continue
            if str(at) == hhmm:
                await self._fire(f"{day} {hhmm} meal {meal}", lambda m=meal: self._push_meal(m))

        if s.get("snack_enabled", True):
            for idx, at in enumerate(s.get("snack_windows") or []):
                if str(at) == hhmm:
                    await self._fire(
                        f"{day} {hhmm} snack {idx}", lambda: self._push_snack()
                    )

        if str(s.get("summary_time") or "") == hhmm:
            await self._fire(f"{day} {hhmm} summary", self._push_summary)

        if str(s.get("forage_time") or "") == hhmm:
            await self._fire(f"{day} {hhmm} forage", self._auto_forage)

        # 打工也归 push_enabled 管（要报"我出门了/我回来了"）
        if str(s.get("job_time") or "") == hhmm:
            await self._fire(f"{day} {hhmm} job", self._auto_job)

        # 结当天的工钱：工资卡那边算好多少，这边记进钱包
        if str(s.get("salary_settle_time") or "") == hhmm:
            await self._fire(f"{day} {hhmm} salary", self._settle_salary)

    async def _auto_job(self):
        """到点了，自己去打一份工；没开钱包就在家躺着。"""
        s = self.store.data.get("settings") or {}
        if not s.get("economy_enabled"):
            return
        if self.store.jobs_today() >= int(s.get("job_daily_max") or 0):
            return
        if random.random() > float(s.get("job_probability") or 0):
            logger.info("[肥鱼饭桌] 今天懒得动，没去打工")
            return
        await self._do_job()

    # ---------- 工资卡：只读排班工坊，钱进这边的钱包 ----------
    def _salary_db(self) -> Path:
        raw = str((self.store.data.get("settings") or {}).get("salary_db") or "").strip()
        return Path(raw) if raw else cardsync.default_db_path()

    def _salary_card(self) -> dict:
        s = self.store.data.get("settings") or {}
        return cardsync.read_card(
            self._salary_db(),
            worker_key=str(s.get("salary_worker") or cardsync.WORKER_KEY),
            rate=float(s.get("salary_rate") or 1.0),
        )

    def _salary_ready(self) -> dict:
        """库不在就照排班工坊的定义建一个并给她建档，库在但没档案就补档案。"""
        return cardsync.bootstrap(self._salary_db())

    async def _settle_salary(self) -> dict:
        s = self.store.data.get("settings") or {}
        if not s.get("salary_enabled"):
            return {"ok": False, "reason": "工资卡没开"}
        try:
            self._salary_ready()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[肥鱼饭桌] 工资卡建档失败：{exc}")
        card = self._salary_card()
        result = self.store.settle_salary(card)
        if result.get("ok"):
            text = f"今天工钱 {result['amount']} 块到账了，身上一共 {result['money']} 块。"
            await self._send("💼 " + text)
            await self._sync_companion(
                f"今天的工钱结进钱包，{result['amount']} 块", crave=True
            )
        else:
            logger.info(f"[肥鱼饭桌] 没结工资：{result.get('reason')}")
        return result

    async def _auto_forage(self):
        """每天固定时间自己去补几道菜，别让食物池空着。"""
        s = self.store.data.get("settings") or {}
        count = int(s.get("forage_daily") or 0)
        if count <= 0:
            return
        result = await self.forager.gather(None, count)
        items = result.get("items") or []
        if not items:
            logger.info("[肥鱼饭桌] 今日觅食没找到新的（%s）", result.get("source"))
            return
        names = "、".join(i.get("name", "") for i in items[:8])
        await self._send(f"🐟 早上转了圈菜场，往食物池里添了 {len(items)} 道：{names}")

    async def _fire(self, key: str, action):
        if key in self._fired:
            return
        self._fired.append(key)
        if len(self._fired) > 400:
            del self._fired[:200]
        try:
            await action()
        except Exception:
            logger.exception("[肥鱼饭桌] 推送失败：%s", key)

    async def _send(self, text: str, event: AstrMessageEvent | None = None) -> bool:
        umo = ""
        if event is not None:
            umo = getattr(event, "unified_msg_origin", "") or ""
        umo = umo or str(self.store.data["settings"].get("target_umo") or "") or self._last_umo
        if not umo:
            logger.warning("[肥鱼饭桌] 还没人跟我说过话，也没有配推送会话，这条先不发")
            return False
        try:
            await self.context.send_message(umo, MessageChain([Comp.Plain(text)]))
            return True
        except Exception:
            logger.exception("[肥鱼饭桌] 发消息失败")
            return False

    # ---------------- 吃东西时在群里冒个泡 ----------------
    def _bubble_targets(self) -> list[str]:
        s = self.store.data["settings"]
        raw = str(s.get("eat_bubble_groups") or "").strip()
        groups = []
        if raw:
            for part in re.split(r"[,，;；\s]+", raw):
                umo = self._group_umo(part)
                if umo and umo not in groups:
                    groups.append(umo)
        if not groups and self._last_group_umo:
            groups.append(self._last_group_umo)
        target = str(s.get("target_umo") or "").strip()
        return [g for g in groups if g != target]

    async def _eat_bubble(self, food: dict, meal_label: str = "", skip_umo: str = "",
                          force: bool = False) -> dict:
        """吃上了，去群里说一句。间隔和概率都过一遍，别刷屏。返回 {ok, text/sent} 或 {ok:False, reason}。"""
        try:
            s = self.store.data["settings"]
            if not force and not s.get("eat_bubble_enabled", True):
                return {"ok": False, "reason": "设置里「吃完去群里冒个泡」关着"}
            name = str((food or {}).get("name") or "").strip()
            if not name:
                return {"ok": False, "reason": "不知道吃的是什么"}
            if not force:
                gap_raw = s.get("eat_bubble_gap_min")
                gap = 30.0 if gap_raw is None else float(gap_raw)
                left = gap * 60 - (time.time() - self._bubble_last)
                if left > 0:
                    return {"ok": False, "reason": "刚冒过泡，还得等 %d 分钟" % (int(left // 60) + 1)}
                prob_raw = s.get("eat_bubble_probability")
                prob = 0.8 if prob_raw is None else float(prob_raw)
                if random.random() > prob:
                    return {"ok": False, "reason": "这次没掷中（概率 %.0f%%）" % (prob * 100)}
            targets = [g for g in self._bubble_targets() if g != (skip_umo or "")]
            if not targets:
                return {"ok": False,
                        "reason": "没有可冒泡的群：在群里说一句话让我记住，或者在设置里填群号"}
            text = random.choice(EAT_BUBBLES).replace("{name}", name).replace(
                "{meal}", meal_label or "这会儿"
            )
            sent = 0
            for umo in targets:
                try:
                    await self.context.send_message(umo, MessageChain([Comp.Plain(text)]))
                    sent += 1
                except Exception:
                    logger.exception("[肥鱼饭桌] 群冒泡发送失败")
            if sent:
                self._bubble_last = time.time()
                logger.info("[肥鱼饭桌] 群里冒了个泡：%s", text)
                return {"ok": True, "text": text, "sent": sent, "targets": targets}
            return {"ok": False, "reason": "消息没发出去，看看群还在不在"}
        except Exception:
            logger.exception("[肥鱼饭桌] 冒泡出错")
            return {"ok": False, "reason": "冒泡的时候出错了，看后台日志"}

    # ---------------- 主动嘴馋 ----------------
    @staticmethod
    def _in_quiet(spec: str) -> bool:
        """安静时段，形如 00:30-08:00；跨午夜也认。"""
        m = re.match(r"^\s*(\d{1,2}:\d{2})\s*[-~到]\s*(\d{1,2}:\d{2})\s*$", str(spec or ""))
        if not m:
            return False
        start, end = m.group(1), m.group(2)
        now_hm = datetime.now().strftime("%H:%M")
        if start <= end:
            return start <= now_hm < end
        return now_hm >= start or now_hm < end

    def _group_umo(self, raw: str) -> str:
        raw = str(raw or "").strip()
        if not raw:
            return ""
        if ":" in raw:
            return raw
        if self._last_group_umo:
            parts = self._last_group_umo.split(":")
            if len(parts) >= 3:
                return f"{parts[0]}:{parts[1]}:{raw}"
        return ""

    def _crave_targets(self) -> list[str]:
        s = self.store.data.get("settings") or {}
        scope = str(s.get("crave_scope") or "private")
        out: list[str] = []
        if scope in ("private", "both"):
            umo = (
                str(s.get("target_umo") or "").strip()
                or self._last_private_umo
                or self._last_umo
            )
            if umo:
                out.append(umo)
        if scope in ("group", "both"):
            raw = str(s.get("crave_groups") or "").strip()
            if raw:
                for part in re.split(r"[,，\s]+", raw):
                    umo = self._group_umo(part)
                    if umo and umo not in out:
                        out.append(umo)
            elif self._last_group_umo:
                out.append(self._last_group_umo)
        return out

    @staticmethod
    def _crave_text(food: dict) -> str:
        name = str(food.get("name") or "点什么")
        tags = food.get("tags") or []
        extra = ""
        if "辣的" in tags:
            extra = "，要辣的"
        elif "冰的" in tags:
            extra = "，要冰的"
        elif "甜口" in tags:
            extra = "，想吃甜的"
        openers = [
            "（尾巴轻轻拍了下水面）",
            "（趴在桌边，尾巴尖一晃）",
            "（从水里探出半个头）",
            "（耳鳍动了动）",
        ]
        lines = [
            f"{random.choice(openers)}宁，我突然想吃「{name}」了{extra}……",
            f"{random.choice(openers)}好馋{name}啊{extra}，你什么时候带我吃嘛。",
            f"{random.choice(openers)}刚刚还在想别的，结果满脑子都是{name}{extra}。",
        ]
        return random.choice(lines)

    async def _crave_push(self, force: bool = False, trigger: str = "clock") -> dict:
        """force 只越过「开关」和「概率」两道；安静时段、每天上限、间隔仍然拦着——
        手动点也一样，不然半夜会被自己刷屏。"""
        s = self.store.data.get("settings") or {}
        if not force and not s.get("crave_enabled", True):
            return {"ok": False, "reason": "嘴馋推送关着"}
        if self._in_quiet(s.get("crave_quiet")):
            return {"ok": False, "reason": "还在安静时段，别吵"}
        if self.store.craves_today() >= _num(s, "crave_daily_max", 2, int):
            return {"ok": False, "reason": "今天已经馋够了"}
        if self.store.last_crave_gap_min() < _num(s, "crave_gap_min", 180):
            return {"ok": False, "reason": "刚馋过没多久，缓缓"}
        if not force and random.random() > _num(s, "crave_probability", 0.5):
            return {"ok": False, "reason": "这次没馋上来"}
        food = self.store.crave_pick()
        if not food:
            return {"ok": False, "reason": "食物池是空的，或者全被忌口挡住了"}
        targets = self._crave_targets()
        if not targets:
            return {"ok": False, "reason": "不知道发给谁——设置里填一下推送会话"}
        text = self._crave_text(food)
        sent = 0
        for umo in targets:
            try:
                await self.context.send_message(umo, MessageChain([Comp.Plain(text)]))
                sent += 1
            except Exception:
                logger.exception("[肥鱼饭桌] 嘴馋消息发不出去：%s", umo)
        if not sent:
            return {"ok": False, "reason": "发出去的时候出错了"}
        self.store.log_crave(food, targets[0], text, trigger)
        await self._sync_companion(f"突然很想吃{food.get('name')}", crave=True)
        return {"ok": True, "name": food.get("name"), "text": text, "sent": sent}

    # ---------------- 把饭点写进记忆 / 日程 ----------------
    def _companion_bridge(self):
        """拿记忆库那边的 bridge。只用来写一条日程片段，别的什么都不碰。"""
        return self.memory.companion_bridge()

    async def _sync_companion(self, content: str, *, crave: bool = False) -> bool:
        """记一条日程。

        不管记忆库在不在，内置的那本底账都会记；记忆库联动了就同时递一份过去。
        返回：有没有真的写进记忆库。
        """
        s = self.store.data.get("settings") or {}
        text = str(content or "").strip()[:200]
        if not text:
            return False
        if crave and not s.get("companion_schedule_crave", True):
            await self.memory.remember_or_schedule(text, crave=True, link=False)
            return False
        if not s.get("companion_schedule", True):
            await self.memory.remember_or_schedule(text, crave=crave, link=False)
            return False
        return await self.memory.remember_or_schedule(text, crave=crave)

    # ---------------- 聊着聊着突然想吃 ----------------
    async def _history_lines(self, umo: str, limit: int = 10) -> list[str]:
        """AstrBot 自己就存着每个会话的完整上下文，直接借，不用我们再攒一份。"""
        cm = getattr(self.context, "conversation_manager", None)
        if not umo or cm is None:
            return []
        try:
            cid = await cm.get_curr_conversation_id(umo)
            if not cid:
                return []
            conv = await cm.get_conversation(umo, cid)
            if not conv:
                return []
            history = json.loads(getattr(conv, "history", "[]") or "[]")
        except Exception:
            logger.debug("[肥鱼饭桌] 读会话上下文没成，回落自己的缓存", exc_info=True)
            return []
        out: list[str] = []
        for rec in history[-limit * 2 :]:
            if not isinstance(rec, dict):
                continue
            content = str(rec.get("content") or "").strip()
            if not content:
                continue
            who = "宁" if rec.get("role") == "user" else "我"
            out.append(f"{who}：{content[:120]}")
        return out[-limit:]

    async def _companion_memories(self, limit: int = 6) -> list[str]:
        """「她记得的几件事」。

        联动着就借记忆库的；没联动的就翻自己的 memory.json。
        """
        if self.memory.is_linked():
            try:
                md = self.context.get_registered_star("astrbot_plugin_memory_companion")
                inst = getattr(md, "star_cls", None) if md else None
                store = getattr(getattr(inst, "service", None), "store", None)
                if store is not None:
                    rows = await store.recent_memories(
                        limit=limit, include_pending=False
                    )
                    out = []
                    for r in rows or []:
                        content = str(getattr(r, "content", "") or "").strip()
                        if content:
                            out.append(content[:90])
                    if out:
                        return out
            except Exception:
                logger.debug("[肥鱼饭桌] memory_companion 没接上，用自己记的", exc_info=True)
        return self.memory.recent_memories(limit)

    async def _memory_block(self, umo: str, limit: int = 10) -> str:
        """把「记忆库 + 会话上下文 + 口味本 + 食物池」拼成一段，喂给要蒸馏的生成任务。

        记忆库拿不到就少一段，一环都不影响后面。
        """
        parts: list[str] = []
        memo = await self._companion_memories(6)
        if memo:
            parts.append("【她记得的事】\n" + "\n".join(f"- {m}" for m in memo))
        lines = await self._history_lines(umo, limit)
        if not lines:
            buf = self._recent.get(umo) or []
            lines = [f"{who or '某人'}：{t}" for _, who, t in buf[-limit:]]
        if lines:
            parts.append("【最近聊的】\n" + "\n".join(lines))
        try:
            loves = self.store.taste_loves()
        except Exception:
            loves = []
        names = [str(x.get("name") or "").strip() for x in loves]
        names = [n for n in names if n][:6]
        if names:
            parts.append("【她爱吃的】" + "、".join(names))
        try:
            pool = [str(f.get("name") or "").strip() for f in self.store.data.get("foods", [])]
        except Exception:
            pool = []
        pool = [p for p in pool if p][:20]
        if pool:
            parts.append("【食物池里有的】" + "、".join(pool))
        return "\n\n".join(parts)

    async def _dream_travel(self, city: str = "", umo: str | None = None) -> dict | None:
        """她按记忆 + 最近的话，自己蒸出一条旅行心愿。"""
        try:
            block = await self._memory_block(umo or "")
        except Exception:
            block = ""
        return await self.forager.dream_travel(city, umo, context=block)

    async def _draft_cook(self, dish: str = "", umo: str | None = None) -> dict | None:
        """她按记忆 + 最近的话，自己蒸一份下厨计划。"""
        try:
            block = await self._memory_block(umo or "")
        except Exception:
            block = ""
        return await self.forager.draft_cook(dish, umo, context=block)

    async def _ctx_think(self, umo: str, text: str) -> dict | None:
        lines = await self._history_lines(umo, 10)
        if not lines:
            buf = self._recent.get(umo) or []
            lines = [f"{who or '某人'}：{t}" for _, who, t in buf[-10:]]
        joined = "".join(lines)
        if text and text not in joined:
            lines.append(f"某人：{text}")
        convo = "\n".join(lines)[-1500:]
        pool = "、".join(str(f.get("name") or "") for f in self.store.candidates()[:30])
        memo = await self._companion_memories(6)
        memo_block = ("她记得的几件事：\n" + "\n".join(f"- {m}" for m in memo) + "\n\n") if memo else ""
        prompt = (
            "下面是最近的一段聊天记录。判断里面有没有人聊到吃的、或者提到某种食物/饮品，"
            "并推断「她现在突然想吃什么」。\n"
            '只输出一个 JSON 对象，别加解释：\n'
            '{"hit": true 或 false, "name": "想吃的东西，2-12 字，越具体越好", '
            '"why": "一句话说明为什么（20 字内）", "say": "她脱口而出的一句话（20 字内，口语，不用标点结尾）"}\n'
            "没聊到吃的就 hit 为 false，其余留空字符串。\n"
            f"{memo_block}"
            f"食物池里现成的（能对上就从这里挑）：{pool}\n\n"
            f"聊天记录：\n{convo}"
        )
        raw = await self.forager._ask(prompt, "你只输出 JSON，不寒暄。", umo)
        m = re.search(r"\{[^{}]*\}", str(raw or ""), re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except Exception:
            return None
        if not data.get("hit"):
            return None
        name = str(data.get("name") or "").strip()[:24]
        if not name:
            return None
        return {
            "name": name,
            "why": str(data.get("why") or "").strip()[:60],
            "say": str(data.get("say") or "").strip()[:80],
        }

    async def _feed_think(self, umo: str, text: str) -> dict | None:
        """在聊天里判断：他这句是不是在喂她、或者塞钱给她。"""
        prompt = (
            "下面是宁（主人）刚说的一句话。判断他是不是在给她投喂（喂她吃、给她买吃的），"
            "或者直接给她钱（塞钱、转账、发红包、给零花）。\n"
            "判断标准：\n"
            "- 他自己想吃、聊吃的、问她饿不饿、让她自己去买 → feed 为 false\n"
            "- 「喂你」「张嘴」「给你买的」「投喂」「吃吧」这类带具体东西的 → feed 为 true，food 填那个吃的\n"
            "- 「给你转200」「塞你500」「发你个红包」「给你零花」 → feed 为 true，money 填数字\n"
            "- 一句话里又能喂又能给钱，就两个都填\n"
            '只输出一个 JSON 对象，别加解释：\n'
            '{"feed": true 或 false, "food": "吃的名字，没有就空字符串", "money": 数字，没有就是 0, '
            '"say": "她回一句口语，20 字内，不用标点结尾"}\n'
            f"他说的是：{text}"
        )
        raw = await self.forager._ask(prompt, "你只输出 JSON，不寒暄。", umo)
        m = re.search(r"\{[^{}]*\}", str(raw or ""), re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except Exception:
            return None
        if not data.get("feed"):
            return None
        food = str(data.get("food") or "").strip()[:24]
        try:
            money = max(0, min(int(float(data.get("money") or 0)), 999999))
        except Exception:
            money = 0
        if not food and not money:
            return None
        return {
            "food": food,
            "money": money,
            "say": str(data.get("say") or "").strip()[:60],
        }

    async def _food_extract(self, umo: str, text: str) -> list[dict]:
        """从一句话里抠出具体食物，没入库的补进食物池。"""
        pool = "、".join(str(f.get("name") or "") for f in self.store.data["foods"][:80])
        prompt = (
            "宁说了一句话。把里面提到的**具体食物**挑出来——菜名、饮品、零食，"
            "是能当一道吃的写进菜谱的那种。不要泛称（饭、菜、吃的、东西、零食、夜宵）。\n"
            "每一项给分类和标签。标签只能从这里选：辣的、凉性的、会窜稀、高蛋白、油炸、甜口、发物、冰的。\n"
            f"已经有的不要重复返回：{pool}\n"
            '只输出一个 JSON 数组，没有就输出 []，别加解释：\n'
            '[{"name": "2-16字", "category": "海鲜或主食或甜点或零食或饮品", "tags": ["辣的"]}]\n'
            f"他说的是：{text}"
        )
        raw = await self.forager._ask(prompt, "你只输出 JSON，不寒暄。", umo)
        s = str(raw or "").strip()
        rows = []
        try:
            loaded = json.loads(s)
            if isinstance(loaded, list):
                rows = loaded
        except Exception:
            rows = []
        if not rows:
            m = re.search(r"\[[\s\S]*\]", s)
            if m:
                try:
                    loaded = json.loads(m.group(0))
                    if isinstance(loaded, list):
                        rows = loaded
                except Exception:
                    rows = []
        if not rows:
            for chunk in re.findall(r"\{[^{}]*\}", s):
                try:
                    item = json.loads(chunk)
                except Exception:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip().strip("「」\"' ")
            if not (2 <= len(name) <= 16):
                continue
            if any(bad in name for bad in ("的", "可以", "推荐", "做法", "步骤", "http", "。")):
                continue
            category = str(row.get("category") or "").strip()
            if category not in CATEGORIES:
                continue
            tags = [t for t in (row.get("tags") or []) if t in TAG_PRESETS][:3]
            out.append({"name": name, "category": category, "tags": tags})
        return out

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def _auto_add_watch(self, event: AstrMessageEvent):
        """聊天里提到没见过的吃的，就悄悄补进食物池。"""
        try:
            s = self.store.data.get("settings") or {}
            if not s.get("auto_add_enabled", True):
                return
            limit = _num(s, "auto_add_daily", 10, int)
            if limit <= 0 or self.store.auto_add_today() >= limit:
                return
            text = (getattr(event, "message_str", "") or "").strip()
            if not text or len(text) > 200:
                return
            if not any(hint in text for hint in FOOD_HINTS):
                return
            umo = getattr(event, "unified_msg_origin", "") or ""
            if time.time() - self._auto_add_last.get(umo, 0.0) < 20:
                return
            self._auto_add_last[umo] = time.time()
            items = await self._food_extract(umo, text)
            review = bool(s.get("auto_add_review", True))
            added = []
            if review:
                rows = self.store.add_pending(items, from_text=text, umo=umo)
                added = [r["name"] for r in rows]
                if added:
                    logger.info("[肥鱼饭桌] 抠出来放进待审区：%s", "、".join(added))
                    if _notify_on(s):
                        yield event.plain_result(
                            "🍽 听到几样，先记在待审里：" + "、".join(added) + "（等你点头）"
                        )
                return
            for it in items:
                if self.store.find_food(it["name"]):
                    continue
                try:
                    self.store.add_food({**it, "source": "chat"})
                    added.append(it["name"])
                except Exception:
                    continue
                if self.store.auto_add_today() >= limit:
                    break
            if added:
                logger.info("[肥鱼饭桌] 聊天里补进食物池：%s", "、".join(added))
                if _notify_on(s):
                    yield event.plain_result(
                        "🍽 这几样记下了：" + "、".join(added) + "，没吃过的"
                    )
        except Exception:
            logger.exception("[肥鱼饭桌] 食物入库出错")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def _feed_watch(self, event: AstrMessageEvent):
        """聊天里被投喂/被塞钱，直接记进账上。先本地筛词，省 token。"""
        try:
            s = self.store.data.get("settings") or {}
            if not s.get("feed_enabled", True) or not s.get("feed_chat_enabled", True):
                return
            text = (getattr(event, "message_str", "") or "").strip()
            if not text or len(text) > 200:
                return
            if not any(hint in text for hint in FEED_HINTS):
                return
            umo = getattr(event, "unified_msg_origin", "") or ""
            if time.time() - self._feed_last.get(umo, 0.0) < 30:
                return
            self._feed_last[umo] = time.time()
            hit = await self._feed_think(umo, text)
            if not hit:
                return
            result = self.store.feed(hit.get("food") or "", hit.get("money") or 0)
            if not result.get("ok"):
                return
            logger.info(
                "[肥鱼饭桌] 聊天里被投喂：food=%s money=%s",
                hit.get("food"),
                hit.get("money"),
            )
            await self._sync_companion(
                f"被宁投喂了{hit.get('food')}" if hit.get("food") else f"宁塞了{hit.get('money')}块零花"
            )
            if s.get("feed_chat_speak", True) and hit.get("say"):
                yield event.plain_result(hit.get("say"))
        except Exception:
            logger.exception("[肥鱼饭桌] 投喂嗅探出错")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def _ctx_watch(self, event: AstrMessageEvent):
        """聊到吃的就冒个念头：先本地筛词，省 token，再问模型。"""
        try:
            s = self.store.data.get("settings") or {}
            if not s.get("ctx_enabled", True):
                return
            text = (getattr(event, "message_str", "") or "").strip()
            if not text or len(text) > 200:
                return
            if not any(hint in text for hint in FOOD_HINTS):
                return
            umo = getattr(event, "unified_msg_origin", "") or ""
            if time.time() - self._ctx_last.get(umo, 0.0) < float(
                s.get("ctx_cooldown_min") or 20
            ) * 60:
                return
            if random.random() > _num(s, "ctx_probability", 0.4):
                return
            self._ctx_last[umo] = time.time()
            hint = await self._ctx_think(umo, text)
            if not hint:
                return
            try:
                self.store.add_wish(
                    {"text": hint["name"], "note": hint.get("why") or "聊着聊着突然想吃"}
                )
            except Exception:
                logger.exception("[肥鱼饭桌] 心愿单没记上")
            if s.get("ctx_speak") and hint.get("say"):
                yield event.plain_result(hint["say"])
        except Exception:
            logger.exception("[肥鱼饭桌] 上下文嗅探出错")

    # ---------------- 推送内容 ----------------
    def _meal_text(self, result: dict) -> str:
        food = result["food"]
        label = result["meal_label"]
        tags = "·".join(food.get("tags") or [])
        head = f"🍚 {label} · {food.get('name')}（{food.get('category')}"
        head += f"·{tags}）" if tags else "）"
        lines = [head]
        if int(result.get("cost") or 0) > 0:
            lines.append(f"（花了 {result['cost']} 块，身上还剩 {result.get('money')} 块）")
        egg = result.get("egg")
        if egg:
            lines.append(egg["text"])
        return "\n".join(lines)

    async def _push_meal(self, meal: str):
        result = self.store.pick(meal)
        if not result.get("ok"):
            if result.get("need_job"):
                await self._send("到点了，可是钱包空了……我出去打份工？")
                return
            await self._send(f"到点了，可是{result.get('reason')}。要不要先往食物池里加两道？")
            return
        await self._send(self._meal_text(result))
        await self._eat_bubble(result.get("food") or {}, result.get("meal_label") or "")
        await self._sync_companion(f"{result['meal_label']}吃了{result['food'].get('name')}")

    async def _push_snack(self):
        prob = float(self.store.data["settings"].get("snack_probability") or 0)
        import random

        if random.random() > prob:
            return
        result = self.store.pick("afternoon" if datetime.now().hour < 20 else "midnight")
        if not result.get("ok"):
            return
        food = result["food"]
        await self._send(f"😋 突然有点馋……来点{food.get('name')}吧。（{food.get('category')}）")
        await self._eat_bubble(food, "加餐")
        await self._sync_companion(f"加餐吃了{food.get('name')}", crave=True)

    async def _push_summary(self):
        data = self.store.archive_summary()
        if data["count"] == 0:
            await self._send("今天还什么都没记呢。睡前想吃点什么吗？")
            return
        await self._send(data["text"])
        await self._sync_companion("今日吃喝：" + str(data["text"]).replace("\n", "；")[:160])

    # ---------------- 命令 ----------------
    @filter.command("吃什么", alias={"吃啥", "抽一餐"})
    async def cmd_pick(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        cat = ""
        for name in ("抽一餐", "吃什么", "吃啥"):
            if raw.startswith(name):
                cat = raw[len(name):].strip()
                break
        if cat not in CATEGORIES:
            cat = ""
        result = self.store.pick(None, cat or None)
        if not result.get("ok"):
            yield event.plain_result(f"抽不出来：{result.get('reason')}。先往食物池加两道吧。")
            return
        self._last_umo = getattr(event, "unified_msg_origin", "") or self._last_umo
        yield event.plain_result(self._meal_text(result))
        await self._eat_bubble(
            result.get("food") or {},
            result.get("meal_label") or "",
            getattr(event, "unified_msg_origin", "") or "",
        )

    @filter.command("觅食", alias={"逛菜场", "找点吃的"})
    async def cmd_forage(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("找点吃的", "逛菜场", "觅食"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        cat = ""
        count = int(self.store.data["settings"].get("forage_count") or 5)
        for part in raw.replace("，", " ").split():
            if part in CATEGORIES and not cat:
                cat = part
            elif part.isdigit():
                count = max(1, min(int(part), 20))
        yield event.plain_result(
            f"🐟 出门转一圈，看看{('「' + cat + '」') if cat else '菜场'}今天有什么……"
        )
        self._last_umo = getattr(event, "unified_msg_origin", "") or self._last_umo
        try:
            result = await self.forager.gather(cat or None, count, self._last_umo or None)
        except Exception:
            logger.exception("[肥鱼饭桌] 觅食翻了车")
            yield event.plain_result("菜场人太多，被挤回来了……稍后再试一次。")
            return
        items = result.get("items") or []
        if not items:
            yield event.plain_result(
                f"转了一圈没找到新鲜的（走了 {('/'.join(result.get('tried') or []))}）。"
                "食物池已经很满了？"
            )
            return
        label = {"web": "网上搜回来的", "llm": "照菜谱想的", "seed": "自己翻出来的"}.get(
            result.get("source", ""), "找来的"
        )
        lines = [f"🛒 添了 {len(items)} 道（{label}）："]
        for item in items[:15]:
            tags = "".join(f"#{t} " for t in (item.get("tags") or []))
            lines.append(f"· {item.get('name')}（{item.get('category')}）{tags}".rstrip())
        yield event.plain_result("\n".join(lines))

    @filter.command("记一笔", alias={"想吃"})
    async def cmd_wish(self, event: AstrMessageEvent, text: GreedyStr):
        content = str(text or "").strip()
        if not content:
            yield event.plain_result("想吃什么？跟在后面说一句就行。")
            return
        item = self.store.add_wish({"text": content})
        open_count = sum(1 for w in self.store.data["wishlist"] if not w.get("done"))
        yield event.plain_result(f"记下了：{item['text']}。心愿单现在 {open_count} 条。")

    @filter.command("想吃单", alias={"心愿单"})
    async def cmd_wish_list(self, event: AstrMessageEvent):
        items = [w for w in self.store.data["wishlist"] if not w.get("done")]
        if not items:
            yield event.plain_result("心愿单是空的，想吃什么随时说。")
            return
        lines = [f"🍽 攒着 {len(items)} 条："]
        for i, w in enumerate(items[:15], 1):
            lines.append(f"{i}. {w.get('text')}")
        yield event.plain_result("\n".join(lines))

    @filter.command("吃到了", alias={"划掉"})
    async def cmd_wish_done(self, event: AstrMessageEvent, keyword: GreedyStr):
        key = str(keyword or "").strip()
        if not key:
            yield event.plain_result("吃了哪一个？说个关键词。")
            return
        target = None
        for w in self.store.data["wishlist"]:
            if w.get("done"):
                continue
            if key in str(w.get("text") or ""):
                target = w
                break
        if not target:
            yield event.plain_result(f"心愿单里没找到「{key}」。")
            return
        self.store.set_done("wishlist", target["id"], True)
        yield event.plain_result(f"✅ {target['text']} —— 划掉啦。")

    @filter.command("冒泡", alias={"群里冒个泡", "去群里说一声"})
    async def cmd_bubble(self, event: AstrMessageEvent):
        """立刻去群里说一句想吃什么，跳过概率和间隔，用来验通不通。"""
        raw = str(event.message_str or "").strip()
        for p in ("群里冒个泡", "去群里说一声", "冒泡"):
            if raw.startswith(p):
                raw = raw[len(p):].strip()
                break
        name = raw
        if not name:
            food = self.store.crave_pick() or {}
            name = str(food.get("name") or "").strip()
        if not name:
            yield event.plain_result("食物池空着，冒什么泡呀。")
            return
        r = await self._eat_bubble(
            {"name": name}, "", getattr(event, "unified_msg_origin", "") or "", force=True
        )
        if r.get("ok"):
            yield event.plain_result(f"（尾巴晃了晃）在群里说了：{r.get('text')}")
        else:
            yield event.plain_result(f"冒不出去 —— {r.get('reason')}")

    @filter.command("嘴馋", alias={"我馋了", "想吃点啥", "现在想吃啥"})
    async def cmd_crave(self, event: AstrMessageEvent):
        r = await self._crave_push(force=True, trigger="command")
        if r.get("ok"):
            yield event.plain_result(
                f"（小声）已经跑去跟宁说想吃「{r['name']}」了……\n{r.get('text', '')}"
            )
        else:
            yield event.plain_result(f"没馋成：{r.get('reason')}")

    @filter.command("想想吃啥", alias={"突然想吃"})
    async def cmd_ctx_think(self, event: AstrMessageEvent):
        umo = getattr(event, "unified_msg_origin", "") or ""
        s = self.store.data.get("settings") or {}
        if not s.get("ctx_enabled", True):
            yield event.plain_result("上下文想吃这事还关着，面板里打开它。")
            return
        hint = await self._ctx_think(umo, "")
        if not hint:
            yield event.plain_result("这阵子也没人聊到吃的，馋虫没醒。")
            return
        try:
            self.store.add_wish(
                {"text": hint["name"], "note": hint.get("why") or "聊着聊着突然想吃"}
            )
        except Exception:
            logger.exception("[肥鱼饭桌] 心愿单没记上")
        tail = f"（{hint['why']}）" if hint.get("why") else ""
        yield event.plain_result(f"嗯……聊着聊着突然想吃{hint['name']}了{tail}，记进心愿单了。")

    @filter.command("旅行灵感", alias={"想去哪吃", "想去哪儿吃"})
    async def cmd_travel_dream(self, event: AstrMessageEvent, text: GreedyStr):
        city = str(text or "").strip()
        yield event.plain_result("（尾巴晃了晃）让我想想……")
        try:
            dream = await self._dream_travel(city, event.unified_msg_origin)
        except Exception:
            logger.exception("[肥鱼饭桌] 生成旅行心愿失败")
            dream = None
        if not dream:
            yield event.plain_result("这次没想出来，过会儿再问我。")
            return
        try:
            item = self.store.add_travel(dream)
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        eats = "、".join(item["must_eat"]) or "还没想好"
        note = f"（{dream['note']}）" if dream.get("note") else ""
        yield event.plain_result(f"🗺 想去 {item['place']}，必吃：{eats}{note}")

    @filter.command("旅行心愿", alias={"想吃的地方"})
    async def cmd_travel(self, event: AstrMessageEvent, text: GreedyStr):
        raw = str(text or "").strip()
        if not raw:
            yield event.plain_result("格式：旅行心愿 潮汕 | 牛肉火锅,牛肉丸")
            return
        if "|" in raw:
            place, eats = raw.split("|", 1)
        else:
            place, eats = raw, ""
        item = self.store.add_travel({"place": place.strip(), "must_eat": eats})
        eats_text = "、".join(item["must_eat"]) or "还没想好"
        yield event.plain_result(f"🗺 {item['place']} 记下了，必吃：{eats_text}")

    @filter.command("旅行清单")
    async def cmd_travel_list(self, event: AstrMessageEvent):
        items = self.store.data["travel"]
        if not items:
            yield event.plain_result("旅行美食单还是空的。")
            return
        lines = ["🗺 想吃的地方："]
        for t in items[:15]:
            mark = "✓" if t.get("done") else "·"
            eats = "、".join(t.get("must_eat") or []) or "—"
            lines.append(f"{mark} {t.get('place')}：{eats}")
        yield event.plain_result("\n".join(lines))

    @filter.command("打卡")
    async def cmd_travel_done(self, event: AstrMessageEvent, keyword: GreedyStr):
        key = str(keyword or "").strip()
        target = None
        for t in self.store.data["travel"]:
            if not t.get("done") and key and key in str(t.get("place") or ""):
                target = t
                break
        if not target:
            yield event.plain_result(f"没找到「{key}」这趟。")
            return
        self.store.set_done("travel", target["id"], True)
        yield event.plain_result(f"📍 {target.get('place')} 打卡完成。")

    @filter.command("下厨灵感", alias={"做什么菜", "想做个什么"})
    async def cmd_cook_dream(self, event: AstrMessageEvent, text: GreedyStr):
        dish = str(text or "").strip()
        yield event.plain_result("（翻着柜子想了想）……")
        try:
            plan = await self._draft_cook(dish, event.unified_msg_origin)
        except Exception:
            logger.exception("[肥鱼饭桌] 生成菜谱失败")
            plan = None
        if not plan:
            yield event.plain_result("这次没想出来，换个菜名再问我。")
            return
        try:
            item = self.store.add_cook(plan)
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        ings = "、".join(plan["ingredients"][:6])
        yield event.plain_result(
            f"🍳 {item['dish']}：要买 {ings}"
            f"\n{len(plan['steps'])} 步，细节在面板里，想做的时候翻一下。"
        )

    @filter.command("下厨", alias={"想做"})
    async def cmd_cook(self, event: AstrMessageEvent, text: GreedyStr):
        raw = str(text or "").strip()
        if not raw:
            yield event.plain_result("想做什么？比如：下厨 番茄炒蛋")
            return
        if "|" in raw:
            dish, rest = raw.split("|", 1)
            parts = rest.split("/")
            ingredients = parts[0] if parts else ""
            steps = parts[1] if len(parts) > 1 else ""
        else:
            dish, ingredients, steps = raw, "", ""
        item = self.store.add_cook(
            {"dish": dish.strip(), "ingredients": ingredients, "steps": steps}
        )
        yield event.plain_result(
            f"👩‍🍳 {item['dish']} 加进下厨计划了。食材和步骤可以在面板里慢慢补。"
        )

    @filter.command("下厨清单")
    async def cmd_cook_list(self, event: AstrMessageEvent):
        items = [c for c in self.store.data["cook"] if not c.get("done")]
        if not items:
            yield event.plain_result("下厨计划是空的。")
            return
        lines = ["👩‍🍳 想自己做的："]
        for c in items[:12]:
            ing = "、".join(c.get("ingredients") or []) or "食材待补"
            lines.append(f"· {c.get('dish')}（{ing}）")
        yield event.plain_result("\n".join(lines))

    @filter.command("做好了", alias={"下厨完成"})
    async def cmd_cook_done(self, event: AstrMessageEvent, keyword: GreedyStr):
        key = str(keyword or "").strip()
        target = None
        for c in self.store.data["cook"]:
            if not c.get("done") and (not key or key in str(c.get("dish") or "")):
                target = c
                break
        if not target:
            yield event.plain_result(f"下厨清单里没找到「{key}」。")
            return
        self.store.set_done("cook", target["id"], True)
        self.store.log_manual(f"自己做的{target.get('dish')}")
        yield event.plain_result(f"🍳 {target.get('dish')} 做成了，记进今天。")

    @filter.command("忌口", alias={"不吃"})
    async def cmd_avoid(self, event: AstrMessageEvent, text: GreedyStr):
        raw = str(text or "").strip()
        if not raw:
            yield event.plain_result("忌什么？比如：忌口 香菜 | 闻到就难受")
            return
        if "|" in raw:
            name, reason = raw.split("|", 1)
        else:
            name, reason = raw, ""
        item = self.store.add_avoid({"name": name.strip(), "reason": reason.strip()})
        yield event.plain_result(f"🚫 记下了：{item['name']}。以后抽餐会绕开。")

    @filter.command("忌口单")
    async def cmd_avoid_list(self, event: AstrMessageEvent):
        items = self.store.data["avoid"]
        if not items:
            yield event.plain_result("还没有忌口记录。")
            return
        lines = ["🚫 不吃的："]
        for a in items[:20]:
            reason = f"（{a.get('reason')}）" if a.get("reason") else ""
            lines.append(f"· {a.get('name')}{reason}")
        yield event.plain_result("\n".join(lines))

    @filter.command("记吃了", alias={"吃了个"})
    async def cmd_log(self, event: AstrMessageEvent, text: GreedyStr):
        content = str(text or "").strip()
        if not content:
            yield event.plain_result("吃了什么？说一句。")
            return
        record = self.store.log_manual(content)
        label = MEAL_LABELS.get(record.get("meal") or "", "加餐")
        yield event.plain_result(f"记下了：{label} · {record['name']}")

    @filter.command("今天吃了", alias={"今日吃喝"})
    async def cmd_today(self, event: AstrMessageEvent):
        data = self.store.summary()
        yield event.plain_result(data["text"])

    # ---------------- 口味本 ----------------
    @filter.command("爱吃", alias={"我爱吃", "喜欢这个"})
    async def cmd_love(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("我爱吃", "爱吃", "喜欢这个"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("爱吃啥？比如「爱吃 白灼虾」。")
            return
        if "|" in raw:
            head, note = raw.split("|", 1)
        elif "/" in raw:
            head, note = raw.split("/", 1)
        else:
            head, note = raw, ""
        try:
            row = self.store.taste_mark(head.strip(), note.strip())
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        times = int(row.get("hits") or 1)
        tail = f"（第 {times} 次记）" if times > 1 else ""
        yield event.plain_result(f"❤️ 记下了：爱吃{row['name']}{tail}")
        await self._sync_companion(f"她说爱吃{row['name']}", crave=True)

    @filter.command("不爱了", alias={"划掉爱吃"})
    async def cmd_unlove(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("划掉爱吃", "不爱了"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("不爱吃哪个了？")
            return
        if self.store.taste_unmark(raw):
            yield event.plain_result(f"划掉了：{raw}")
        else:
            yield event.plain_result(f"口味本里没有「{raw}」。")

    @filter.command("口味", alias={"口味本", "爱吃啥"})
    async def cmd_taste(self, event: AstrMessageEvent):
        snap = self.store.taste_snapshot()
        loves = snap["loves"][:12]
        tried = snap["tried"][:8]
        lines = ["🍽 口味本"]
        if loves:
            lines.append("❤️ 爱吃：" + "、".join(
                f"{x['name']}" + (f"×{x.get('hits')}" if int(x.get("hits") or 1) > 1 else "")
                for x in loves
            ))
        else:
            lines.append("❤️ 爱吃：（还没记）")
        if tried:
            lines.append("📝 最近吃过：" + "、".join(
                f"{x['name']}" + (f"（{x['verdict']}）" if x.get("verdict") else "")
                for x in tried
            ))
        else:
            lines.append("📝 最近吃过：（还没记）")
        yield event.plain_result("\n".join(lines))

    # ---------------- 记忆 / 日程后端 ----------------
    @filter.command("记忆状态", alias={"记忆后端在哪"})
    async def cmd_memory_status(self, event: AstrMessageEvent):
        st = self.memory.stats()
        name = (
            "记忆库（memory_companion）"
            if st["backend"] == "companion"
            else "自己这儿的 memory.json"
        )
        lines = [
            "📒 记忆与日程",
            f"记在：{name}",
            f"设置：{st['setting']}",
            f"记忆库：{'装着' if st['companion_loaded'] else '没装'}"
            f"（桥{'开着' if st['companion_bridge'] else '没开'}）",
            f"日程 {st['schedule']} 条（今天 {st['today']} 条），记忆 {st['memories']} 条",
        ]
        if st["unmigrated"]:
            lines.append(f"还没迁给记忆库的：{st['unmigrated']} 条（说「迁移日程」能送过去）")
        yield event.plain_result("\n".join(lines))

    @filter.command("迁移日程", alias={"把日程送过去"})
    async def cmd_migrate(self, event: AstrMessageEvent):
        r = await self.memory.migrate_to_companion()
        if not r.get("ok"):
            yield event.plain_result(f"迁不过去：{r.get('reason')}")
            return
        tail = f"，{r['failed']} 条没成" if r.get("failed") else ""
        yield event.plain_result(f"递过去 {r['done']} 条{tail}。本地的还留着，没删。")

    @filter.command("记忆后端")
    async def cmd_memory_backend(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        if raw.startswith("记忆后端"):
            raw = raw[len("记忆后端"):].strip()
        want = raw.lower()
        if want not in ("auto", "companion", "builtin"):
            st = self.memory.stats()
            yield event.plain_result(
                f"现在是 {st['setting']}（实际用 {st['backend']}）。\n"
                "改的话：记忆后端 auto / companion / builtin"
            )
            return
        new = self.store.patch_settings({"memory_backend": want})
        yield event.plain_result(
            f"改成 {new['memory_backend']} 了，现在实际用 {self.memory.backend()}。"
        )

    @filter.command("吃过记", alias={"这道好吃"})
    async def cmd_taste_note(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("吃过记", "这道好吃"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("哪道？想说什么？比如「吃过记 白灼虾 好吃」。")
            return
        parts = raw.replace("，", " ").split()
        name = parts[0] if parts else ""
        verdict = ""
        for p in parts[1:]:
            if p in ("好吃", "一般", "不想再吃"):
                verdict = p
                break
        rec = self.store.taste_record(name, self.store.guess_meal(), verdict)
        tail = f"，{verdict}" if verdict else ""
        yield event.plain_result(f"📝 记下了：{rec['name']}{tail}")

    # ---------- 待审区 ----------
    @filter.command("待审", alias={"审核", "待审区"})
    async def cmd_pending(self, event: AstrMessageEvent):
        rows = self.store.pending_list()[:12]
        if not rows:
            yield event.plain_result("待审区是空的。聊天里提到没见过的吃的，我会先搁那儿。")
            return
        lines = [f"📥 待审 {len(self.store.pending_list())} 条，最近的："]
        for i, p in enumerate(rows, 1):
            tags = (" #" + " #".join(p.get("tags") or [])) if p.get("tags") else ""
            src = f"（{p['from_text']}）" if p.get("from_text") else ""
            lines.append(f"{i}. {p['name']}【{p.get('category')}】{tags}{src}")
        lines.append("过审 名字 / 不要 名字 —— 也可以去面板上点。")
        yield event.plain_result("\n".join(lines))

    def _pending_by_name(self, name: str) -> dict | None:
        name = name.strip()
        if not name:
            return None
        rows = self.store.pending_list()
        for p in rows:
            if p.get("name") == name or p.get("id") == name:
                return p
        for p in rows:
            if name and (name in str(p.get("name") or "") or str(p.get("name") or "") in name):
                return p
        return None

    @filter.command("过审", alias={"收下", "这个要"})
    async def cmd_approve(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("过审", "收下", "这个要"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("过审哪一条？比如「过审 螺蛳粉」。")
            return
        row = self._pending_by_name(raw)
        if row is None:
            yield event.plain_result(f"待审区里没有「{raw}」。")
            return
        try:
            food = self.store.approve_pending(row["id"])
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        yield event.plain_result(
            f"✅ 收下了：{food['name']}【{food.get('category')}】，进食物池了"
        )

    @filter.command("不要", alias={"退掉", "这条别要"})
    async def cmd_reject(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("这条别要", "不要", "退掉"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("退哪一条？比如「不要 螺蛳粉」。")
            return
        row = self._pending_by_name(raw)
        if row is None:
            yield event.plain_result(f"待审区里没有「{raw}」。")
            return
        self.store.reject_pending(row["id"])
        yield event.plain_result(f"🗑 退掉了：{row['name']}")

    @filter.command("全过", alias={"都收下"})
    async def cmd_approve_all(self, event: AstrMessageEvent):
        names = self.store.approve_all_pending()
        if not names:
            yield event.plain_result("待审区是空的。")
            return
        yield event.plain_result(f"✅ 全收下了 {len(names)} 条：" + "、".join(names[:12]))

    # ---------------- 打工挣钱 ----------------
    async def _do_job(self, force: bool = False, send: bool = True) -> dict:
        s = self.store.data.get("settings") or {}
        if not s.get("economy_enabled"):
            return {"ok": False, "reason": "钱包还没开——去面板设置里打开「打工挣钱」"}
        if not force and self.store.jobs_today() >= int(s.get("job_daily_max") or 0):
            return {"ok": False, "reason": "今天已经打够了，歇着吧"}
        job = roll_job(_num(s, "job_flop_rate", 0.15))
        pay = int(job.get("pay") or 0)
        if pay >= 0:
            self.store.earn(pay, str(job.get("title") or ""), "job")
        else:
            if not self.store.spend(-pay, str(job.get("title") or ""), "job"):
                job["pay"] = 0
                job["kind"] = "zero"
                job["note"] = job.get("note") or "身上钱不够，赔了个空"
        money = self.store.money()
        text = describe_job(job) + f"现在身上 {money} 块。"
        if send:
            await self._send("🐟 " + text)
        await self._sync_companion(f"去{job.get('title')}，挣了{max(0, int(job.get('pay') or 0))}块")
        return {"ok": True, "job": job, "money": money, "text": text}

    @filter.command("打工", alias={"去打工", "搬砖", "挣点钱"})
    async def cmd_job(self, event: AstrMessageEvent):
        result = await self._do_job(force=True, send=False)
        if not result.get("ok"):
            yield event.plain_result(f"🐟 {result.get('reason')}")
            return
        yield event.plain_result("🐟 " + str(result.get("text")))

    @filter.command("钱包", alias={"我的钱", "余额"})
    async def cmd_wallet(self, event: AstrMessageEvent):
        snap = self.store.wallet_snapshot()
        if not snap.get("enabled"):
            yield event.plain_result("🐟 钱包还没开（面板设置里打开「打工挣钱」）。现在白吃白喝，不记账。")
            return
        lines = [
            f"💰 身上 {snap['money']} 块",
            f"今天挣了 {snap['earned_today']}，花了 {snap['spent_today']}，打了 {snap['jobs_today']} 次工",
        ]
        recent = snap.get("log") or []
        if recent:
            lines.append("最近的账：")
            for e in recent[:6]:
                amount = int(e.get("amount") or 0)
                sign = f"+{amount}" if amount > 0 else str(amount)
                lines.append(f"  {sign} · {e.get('note') or e.get('kind')}")
        else:
            lines.append("账本还是空的。")
        yield event.plain_result("\n".join(lines))

    @filter.command("买", alias={"来一份", "买吃的"})
    async def cmd_buy(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("买吃的", "来一份", "买"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("买啥？比如「买 白灼虾」。")
            return
        result = self.store.buy(raw)
        if not result.get("ok"):
            yield event.plain_result(f"🐟 {result.get('reason')}")
            return
        food = result.get("food") or {}
        yield event.plain_result(
            f"🛒 买了{food.get('name')}，花 {result.get('price')} 块，还剩 {result.get('money')} 块。"
        )
        await self._eat_bubble(food, "", getattr(event, "unified_msg_origin", "") or "")
        await self._sync_companion(f"自己花钱买了{food.get('name')}")

    @filter.command("投喂", alias={"喂饭", "主人请客", "赏口吃的"})
    async def cmd_feed(self, event: AstrMessageEvent):
        raw = str(getattr(event, "message_str", "") or "").strip()
        for name in ("赏口吃的", "主人请客", "喂饭", "投喂"):
            if raw.startswith(name):
                raw = raw[len(name):].strip()
                break
        if not raw:
            yield event.plain_result("喂啥？「投喂 白灼虾」，或者「投喂 200」塞点钱。")
            return
        amount = 0
        food_name = raw
        try:
            amount = int(raw.replace("块", "").replace("元", "").strip())
            food_name = ""
        except ValueError:
            amount = 0
        result = self.store.feed(food_name, amount)
        if not result.get("ok"):
            yield event.plain_result(f"🐟 {result.get('reason')}")
            return
        parts = []
        food = result.get("food") or {}
        if food:
            parts.append(f"她把{food.get('name')}吃了，没动自己的钱")
        if result.get("money_given"):
            parts.append(f"塞了 {result['money_given']} 块")
        parts.append(f"现在身上 {result.get('money')} 块")
        yield event.plain_result("🍚 " + "，".join(parts) + "。")
        await self._eat_bubble(food, "", getattr(event, "unified_msg_origin", "") or "")
        await self._sync_companion(
            f"被宁投喂了{food.get('name')}" if food else f"宁塞了{amount}块零花"
        )

    @filter.command("工资卡", alias={"工资", "今天挣多少"})
    async def cmd_salary(self, event: AstrMessageEvent):
        s = self.store.data.get("settings") or {}
        if not s.get("salary_enabled"):
            yield event.plain_result(
                "💼 工资卡还没开（面板设置里打开「工资卡」）。开了之后我每天照着排班工坊的打卡，把工钱结算进钱包。"
            )
            return
        if not self._salary_db().exists():
            self._salary_ready()
        card = self._salary_card()
        if not card.get("enabled"):
            yield event.plain_result(f"💼 {card.get('reason') or '工资卡没通'}")
            return
        w = card.get("worker") or {}
        t = card.get("today") or {}
        m = card.get("month_stats") or {}
        lines = [
            f"💼 {w.get('nickname')} · 月薪 {w.get('monthly_salary')} 块 · {w.get('shift')}",
            f"这个月 {card.get('contract_days')} 个工作日，一天折 {card.get('daily')} 块",
            f"今天{'上班' if t.get('kind') == 'work' else '休息'}"
            f"，打卡 {t.get('punched_minutes', 0)}/{t.get('planned_minutes', 0)} 分钟，折 {t.get('earned', 0)} 块",
            f"本月出勤 {m.get('worked_days', 0)} 天，折算 {m.get('gross', 0)} 块，到手约 {m.get('net', 0)} 块",
            "已经结进钱包了。" if self.store.salary_settled() else "今天的还没结（到点自动结，也可以「结工资」）。",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.command("结工资", alias={"发工钱", "结算"})
    async def cmd_settle(self, event: AstrMessageEvent):
        result = await self._settle_salary()
        if result.get("ok"):
            yield event.plain_result(
                f"💼 今天工钱 {result.get('amount')} 块到手，身上一共 {result.get('money')} 块。"
            )
        else:
            yield event.plain_result(f"💼 {result.get('reason')}")

    @filter.command("饭桌", alias={"菜单", "肥鱼饭桌"})
    async def cmd_help(self, event: AstrMessageEvent):
        yield event.plain_result(HELP_TEXT)


