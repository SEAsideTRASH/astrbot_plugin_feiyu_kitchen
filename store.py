"""肥鱼饭桌 · 数据层

一个 JSON 文件装下整张饭桌：食物池 / 心愿单 / 旅行 / 下厨 / 忌口 / 进食流水 / 每日汇总 / 设置。
所有写操作都过锁，落盘用临时文件替换，写一半断电也不会把旧数据写坏。
"""

from __future__ import annotations

import copy
import json
import os
import random
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from astrbot.api import logger

CATEGORIES = ["海鲜", "主食", "甜点", "零食", "饮品"]
TAG_PRESETS = ["辣的", "凉性的", "会窜稀", "高蛋白", "油炸", "甜口", "发物", "冰的"]

MEAL_LABELS = {
    "breakfast": "早餐",
    "lunch": "午餐",
    "dinner": "晚餐",
    "afternoon": "下午加餐",
    "midnight": "深夜加餐",
}

# 哪一顿不抽哪一类：正餐别配薯片可乐，加餐随便
MEAL_CATEGORY_BLOCK = {
    "breakfast": ("零食", "饮品"),
    "lunch": ("零食", "饮品"),
    "dinner": ("零食", "饮品"),
}

# 食物没单独定价时按类别给个价
# 尺子：月薪 8000 → 一个月 22 个工作日 → 一天 360 块上下。
# 所以一顿十几二十块是「认真吃一顿」，几块钱是「随手抓一口」。
DEFAULT_PRICES = {
    "海鲜": 26,
    "主食": 11,
    "甜点": 8,
    "零食": 5,
    "饮品": 4,
}

# 彩蛋池：纯粹闹着玩
EGG_POOL = {
    "窜稀": [
        "肚子开始咕噜咕噜……窜稀警告。今天吃得有点杂。",
        "（捂着肚子往厕所跑）等下等下，肚子不太对劲。",
        "肠胃开始抗议了，今天这一桌混得太野。",
    ],
    "晕碳": [
        "碳水拉满，血糖坐过山车，脑子开始发飘……晕碳了。",
        "（扶着桌角）好晕，这顿的主食量有点过分了。",
        "吃完直接进入省电模式，晕碳晕得说不出话。",
    ],
    "打嗝": [
        "（打了个响嗝）嗝——不小心吃撑了。",
        "（捂着嘴）嗝……这一顿塞得有点满。",
        "肚子鼓起来了，嗝一声接一声，撑到不想动。",
    ],
}

DEFAULT_SETTINGS = {
    "push_enabled": True,
    "target_umo": "",
    "meal_times": {"breakfast": "08:00", "lunch": "12:00", "dinner": "18:30"},
    "snack_enabled": True,
    "snack_windows": ["15:30", "23:00"],
    "snack_probability": 0.6,
    "summary_time": "23:20",
    "egg_probability": 0.25,
    "avoid_tagged": True,
    "forage_count": 5,
    "forage_time": "07:30",
    "forage_daily": 3,
    # ---- 主动嘴馋：到点自己跑来喊「我想吃 xxx」 ----
    "crave_enabled": True,
    "crave_scope": "private",  # private / group / both
    "crave_groups": "",  # 群号或完整 umo，逗号分隔；空 = 用最近说过话的群
    "crave_times": ["16:40", "21:40"],
    "crave_probability": 0.5,
    "crave_daily_max": 2,
    "crave_gap_min": 180,
    "crave_quiet": "02:30-07:30",
    # ---- 上下文触发：聊到吃的，突然想起来 ----
    "ctx_enabled": True,
    "ctx_probability": 0.4,
    "ctx_cooldown_min": 20,
    "ctx_speak": False,
    # ---- 跟记忆库那边的日程表打通（写一条 schedule_fragment） ----
    # 默认开着：装了记忆库就联动，没装就只记插件自己那本 memory.json。
    "companion_schedule": True,
    "companion_schedule_crave": True,  # 嘴馋要不要也写进日程
    # ---- 记忆 / 日程到底记在哪儿 ----
    "memory_backend": "auto",  # auto（有 companion 就联动）/ companion / builtin
    # ---- 打工挣钱（她自己的钱包，跟群友签到那套无关） ----
    "economy_enabled": False,  # 默认关：吃不起就不吃，打开才玩
    "wallet_start": 2000,  # 第一次打开时给的零花
    "job_daily_max": 3,
    "job_time": "",  # 空 = 不自动去，只在你喊「打工」时动
    "job_probability": 0.8,  # 到点真去打工的概率
    "job_flop_rate": 0.15,  # 白干/倒贴的概率
    "meal_cost": False,  # 定时那顿要不要真扣钱（打开后吃不起就抽不到）
    # ---- 接受主人投喂：你请的，不花她的钱 ----
    "feed_enabled": True,  # 打开后「投喂」才认
    "feed_log_taste": True,  # 投喂的那口也记进口味本
    "feed_chat_enabled": True,  # 聊天里说的话也认（喂你一口 / 给你转200）
    "feed_chat_speak": True,  # 认出来之后要不要回一句
    # ---- 聊天里提到的吃的，没入库的自动补进来 ----
    "auto_add_enabled": True,
    "auto_add_daily": 10,  # 每天最多抠几条，免得池子被聊天灌爆
    "auto_add_review": True,  # 抠出来先进待审区，人点头才进食物池
    "auto_add_speak": False,  # 抠完要不要吭一声
    "auto_notify": False,  # 记下食物就发消息（不管成功进池子还是进待审）
    "pending_notify": False,  # 过审收下之后，另开一条消息通知
    # ---- 吃上了去群里冒个泡 ----
    "eat_bubble_enabled": True,
    "eat_bubble_groups": "",  # 空 = 最近说话的那个群
    "eat_bubble_probability": 0.8,  # 真冒泡的概率
    "eat_bubble_gap_min": 30,  # 两次冒泡至少隔多久
    # ---- 工资卡：只读排班工坊，把当天的工钱结算进钱包 ----
    "salary_enabled": False,  # 默认关；打开才读 shift_board 的库
    "salary_settle_time": "18:40",  # 每天几点结当天的工钱
    "salary_rate": 1.0,  # 折算系数，1.0 = 全额进钱包
    "salary_db": "",  # 空 = 自动找 data/plugin_data/astrbot_plugin_shift_board/shift_board.db
    "salary_worker": "feiyu_kitchen:self",  # 她在排班工坊里的员工档案 key
}

COLLECTIONS = ("foods", "wishlist", "travel", "cook", "avoid", "log")


def now() -> datetime:
    return datetime.now()


def stamp(dt: datetime | None = None) -> str:
    return (dt or now()).strftime("%Y-%m-%d %H:%M")


def today_str() -> str:
    return now().strftime("%Y-%m-%d")


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.replace("，", ",").replace("、", ",").replace("|", ",")
        return [p.strip() for p in raw.split(",") if p.strip()]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            text = str(item).strip()
            if text and text not in out:
                out.append(text)
        return out
    text = str(value).strip()
    return [text] if text else []


def _price_of_payload(payload: dict, category: str) -> int:
    """0 = 按类别默认价。"""
    raw = payload.get("price")
    try:
        price = int(float(raw or 0))
    except Exception:
        price = 0
    return max(0, min(price, 9999))


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default


class KitchenStore:
    def __init__(self, data_dir: Path, config: Any = None):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "kitchen.json"
        self.taste_path = self.dir / "taste.json"
        self._lock = threading.RLock()
        self.data: dict[str, Any] = self._blank()
        self._load()
        self.taste: dict[str, Any] = self._blank_taste()
        self._load_taste()
        self._apply_config_defaults(config)
        self._ensure_wallet()

    # ---------- 基础 ----------
    @staticmethod
    def _blank() -> dict[str, Any]:
        return {
            "version": 1,
            "foods": [],
            "wishlist": [],
            "travel": [],
            "cook": [],
            "avoid": [],
            "pending": [],
            "log": [],
            "summaries": [],
            "wallet": {"money": 0, "log": []},
            "salary_settled": [],
            "salary_card": {},
            "settings": copy.deepcopy(DEFAULT_SETTINGS),
        }

    def _load(self) -> None:
        if not self.path.exists():
            self._save()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            bad = self.path.with_suffix(".broken.json")
            try:
                self.path.replace(bad)
            except Exception:
                pass
            self.data = self._blank()
            self._save()
            return
        base = self._blank()
        for key, value in base.items():
            if key not in raw:
                raw[key] = value
        if not isinstance(raw.get("settings"), dict):
            raw["settings"] = copy.deepcopy(DEFAULT_SETTINGS)
        else:
            for key, value in DEFAULT_SETTINGS.items():
                raw["settings"].setdefault(key, copy.deepcopy(value))
        for key in COLLECTIONS:
            if not isinstance(raw.get(key), list):
                raw[key] = []
        self.data = raw

    def _apply_config_defaults(self, config: Any) -> None:
        """只认第一次：settings 里已经有值时不再被配置文件覆盖，免得面板改了重启就丢。"""
        if not config:
            return
        s = self.data["settings"]
        first_run = not s.get("_seeded")
        mapping = {
            "push_enabled": ("push_enabled", bool),
            "target_umo": ("target_umo", str),
            "breakfast_time": ("breakfast", str),
            "lunch_time": ("lunch", str),
            "dinner_time": ("dinner", str),
            "snack_enabled": ("snack_enabled", bool),
            "snack_windows": ("snack_windows", str),
            "snack_probability": ("snack_probability", float),
            "summary_time": ("summary_time", str),
            "egg_probability": ("egg_probability", float),
            "avoid_tagged": ("avoid_tagged", bool),
            "forage_count": ("forage_count", int),
            "forage_time": ("forage_time", str),
            "forage_daily": ("forage_daily", int),
            "crave_enabled": ("crave_enabled", bool),
            "crave_scope": ("crave_scope", str),
            "crave_groups": ("crave_groups", str),
            "crave_times": ("crave_times", str),
            "crave_probability": ("crave_probability", float),
            "crave_daily_max": ("crave_daily_max", int),
            "crave_gap_min": ("crave_gap_min", int),
            "crave_quiet": ("crave_quiet", str),
            "ctx_enabled": ("ctx_enabled", bool),
            "ctx_probability": ("ctx_probability", float),
            "ctx_cooldown_min": ("ctx_cooldown_min", int),
            "ctx_speak": ("ctx_speak", bool),
            "companion_schedule": ("companion_schedule", bool),
            "companion_schedule_crave": ("companion_schedule_crave", bool),
            "memory_backend": ("memory_backend", str),
            "economy_enabled": ("economy_enabled", bool),
            "wallet_start": ("wallet_start", int),
            "job_daily_max": ("job_daily_max", int),
            "job_time": ("job_time", str),
            "job_probability": ("job_probability", float),
            "job_flop_rate": ("job_flop_rate", float),
            "meal_cost": ("meal_cost", bool),
            "feed_enabled": ("feed_enabled", bool),
            "feed_log_taste": ("feed_log_taste", bool),
            "feed_chat_enabled": ("feed_chat_enabled", bool),
            "feed_chat_speak": ("feed_chat_speak", bool),
            "auto_add_enabled": ("auto_add_enabled", bool),
            "auto_add_daily": ("auto_add_daily", int),
            "auto_add_review": ("auto_add_review", bool),
            "auto_add_speak": ("auto_add_speak", bool),
            "auto_notify": ("auto_notify", bool),
            "pending_notify": ("pending_notify", bool),
            "eat_bubble_enabled": ("eat_bubble_enabled", bool),
            "eat_bubble_groups": ("eat_bubble_groups", str),
            "eat_bubble_probability": ("eat_bubble_probability", float),
            "eat_bubble_gap_min": ("eat_bubble_gap_min", int),
            "salary_enabled": ("salary_enabled", bool),
            "salary_settle_time": ("salary_settle_time", str),
            "salary_rate": ("salary_rate", float),
            "salary_db": ("salary_db", str),
            "salary_worker": ("salary_worker", str),
        }
        try:
            cfg = {k: config.get(k) for k in config.keys()} if hasattr(config, "keys") else dict(config)
        except Exception:
            return
        if not first_run:
            s["_seeded"] = True
            return
        for cfg_key, (target, kind) in mapping.items():
            if cfg_key not in cfg:
                continue
            val = cfg.get(cfg_key)
            if val is None:
                continue
            if target in ("breakfast", "lunch", "dinner"):
                s["meal_times"][target] = str(val)
            elif target in ("snack_windows", "crave_times"):
                s[target] = _as_list(val)
            elif target == "target_umo":
                s["target_umo"] = str(val or "")
            else:
                try:
                    s[target] = kind(val)
                except Exception:
                    pass
        s["_seeded"] = True
        self._save()

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp, self.path)

    def _save(self) -> None:
        self.save()

    # ---------- 通用 CRUD ----------
    @staticmethod
    def _clean_food(payload: dict, keep_id: str | None = None) -> dict:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("先起个名字")
        category = str(payload.get("category") or "主食").strip()
        if category not in CATEGORIES:
            category = "主食"
        return {
            "id": keep_id or new_id(),
            "name": name[:40],
            "category": category,
            "tags": _as_list(payload.get("tags"))[:8],
            "note": str(payload.get("note") or "").strip()[:200],
            "source": str(payload.get("source") or "").strip()[:12],
            "price": _price_of_payload(payload, category),
            "created": payload.get("created") or stamp(),
        }

    def _upsert(self, collection: str, payload: dict, builder) -> dict:
        with self._lock:
            items = self.data[collection]
            item_id = str(payload.get("id") or "").strip()
            if item_id:
                for idx, item in enumerate(items):
                    if item.get("id") == item_id:
                        merged = dict(item)
                        merged.update(payload)
                        merged["id"] = item_id
                        cleaned = builder(merged, keep_id=item_id)
                        items[idx] = cleaned
                        self._save()
                        return cleaned
            cleaned = builder(payload)
            items.insert(0, cleaned)
            self._save()
            return cleaned

    def add_food(self, payload: dict) -> dict:
        return self._upsert("foods", payload, self._clean_food)

    # ---------- 待审区 ----------
    def add_pending(self, items: list[dict], from_text: str = "", umo: str = "") -> list[dict]:
        """从聊天里抠出来的东西先放这儿，人点头了才进食物池。"""
        made = []
        with self._lock:
            for it in items or []:
                name = str((it or {}).get("name") or "").strip()
                if not (2 <= len(name) <= 16):
                    continue
                if self.find_food(name):
                    continue
                if any(p.get("name") == name for p in self.data["pending"]):
                    continue
                row = {
                    "id": new_id(),
                    "name": name,
                    "category": str(it.get("category") or "主食"),
                    "tags": [t for t in (it.get("tags") or []) if t in TAG_PRESETS][:3],
                    "note": str(it.get("note") or "").strip()[:120],
                    "from_text": str(from_text or "").strip()[:120],
                    "umo": str(umo or "")[:80],
                    "created": stamp(),
                }
                if row["category"] not in CATEGORIES:
                    row["category"] = "主食"
                self.data["pending"].insert(0, row)
                made.append(row)
            if len(self.data["pending"]) > 300:
                del self.data["pending"][300:]
            if made:
                self._save()
        return made

    def pending_list(self) -> list[dict]:
        return list(self.data.get("pending") or [])

    def pending_today(self) -> int:
        day = today_str()
        return sum(
            1 for p in self.data.get("pending") or []
            if str(p.get("created") or "").startswith(day)
        )

    def _drop_pending(self, pid: str) -> dict | None:
        for i, p in enumerate(self.data["pending"]):
            if p.get("id") == pid:
                return self.data["pending"].pop(i)
        return None

    def approve_pending(self, pid: str, patch: dict | None = None) -> dict:
        """待审 → 正式入库。可以顺手改名字分类标签。"""
        with self._lock:
            row = None
            for p in self.data["pending"]:
                if p.get("id") == pid:
                    row = p
                    break
            if row is None:
                raise ValueError("这条不在待审区了")
            payload = {
                "name": row.get("name"),
                "category": row.get("category"),
                "tags": row.get("tags"),
                "source": "chat",
            }
            payload.update({k: v for k, v in (patch or {}).items() if k in ("name", "category", "tags", "price")})
            food = self.add_food(payload)
            self._drop_pending(pid)
            self._save()
            return food

    def reject_pending(self, pid: str) -> bool:
        with self._lock:
            row = self._drop_pending(pid)
            if row is None:
                return False
            self._save()
            return True

    def approve_all_pending(self) -> list[str]:
        with self._lock:
            rows = list(self.data["pending"])
            names = []
            for row in rows:
                try:
                    food = self.add_food({
                        "name": row.get("name"),
                        "category": row.get("category"),
                        "tags": row.get("tags"),
                        "source": "chat",
                    })
                except Exception:
                    continue
                self._drop_pending(row.get("id"))
                names.append(str(food.get("name") or ""))
            if rows:
                self._save()
            return names

    def clear_pending(self) -> int:
        with self._lock:
            n = len(self.data["pending"])
            self.data["pending"] = []
            if n:
                self._save()
            return n

    def auto_add_today(self) -> int:
        """今天从聊天里抠出来、还没人点头的条数（开审核时算待审区）。"""
        s = self.data.get("settings") or {}
        if s.get("auto_add_review", True):
            return self.pending_today()
        day = today_str()
        return sum(
            1
            for f in self.data["foods"]
            if f.get("source") == "chat" and str(f.get("created") or "").startswith(day)
        )

    def add_wish(self, payload: dict) -> dict:
        def build(p: dict, keep_id: str | None = None) -> dict:
            text = str(p.get("text") or p.get("name") or "").strip()
            if not text:
                raise ValueError("想吃什么？写一句")
            return {
                "id": keep_id or new_id(),
                "text": text[:80],
                "note": str(p.get("note") or "").strip()[:200],
                "done": bool(p.get("done", False)),
                "done_at": p.get("done_at") or "",
                "created": p.get("created") or stamp(),
            }

        return self._upsert("wishlist", payload, build)

    def add_travel(self, payload: dict) -> dict:
        def build(p: dict, keep_id: str | None = None) -> dict:
            place = str(p.get("place") or "").strip()
            if not place:
                raise ValueError("想去哪？写上目的地")
            return {
                "id": keep_id or new_id(),
                "place": place[:40],
                "must_eat": _as_list(p.get("must_eat"))[:12],
                "note": str(p.get("note") or "").strip()[:200],
                "done": bool(p.get("done", False)),
                "done_at": p.get("done_at") or "",
                "created": p.get("created") or stamp(),
            }

        return self._upsert("travel", payload, build)

    def add_cook(self, payload: dict) -> dict:
        def build(p: dict, keep_id: str | None = None) -> dict:
            dish = str(p.get("dish") or p.get("name") or "").strip()
            if not dish:
                raise ValueError("想做什么菜？")
            return {
                "id": keep_id or new_id(),
                "dish": dish[:40],
                "ingredients": _as_list(p.get("ingredients"))[:20],
                "steps": _as_list(p.get("steps"))[:20],
                "note": str(p.get("note") or "").strip()[:200],
                "done": bool(p.get("done", False)),
                "done_at": p.get("done_at") or "",
                "created": p.get("created") or stamp(),
            }

        return self._upsert("cook", payload, build)

    def add_avoid(self, payload: dict) -> dict:
        def build(p: dict, keep_id: str | None = None) -> dict:
            name = str(p.get("name") or "").strip()
            if not name:
                raise ValueError("忌什么？写上食物名或类别")
            return {
                "id": keep_id or new_id(),
                "name": name[:40],
                "reason": str(p.get("reason") or "").strip()[:100],
                "tags": _as_list(p.get("tags"))[:6],
                "created": p.get("created") or stamp(),
            }

        return self._upsert("avoid", payload, build)

    def update(self, collection: str, item_id: str, payload: dict) -> dict:
        if collection not in COLLECTIONS:
            raise ValueError("没有这张表")
        builders = {
            "foods": self.add_food,
            "wishlist": self.add_wish,
            "travel": self.add_travel,
            "cook": self.add_cook,
            "avoid": self.add_avoid,
        }
        if collection == "log":
            raise ValueError("进食记录改不了，删掉重记吧")
        payload = dict(payload or {})
        payload["id"] = item_id
        return builders[collection](payload)

    def delete(self, collection: str, item_id: str) -> bool:
        if collection not in COLLECTIONS:
            raise ValueError("没有这张表")
        with self._lock:
            items = self.data[collection]
            before = len(items)
            self.data[collection] = [i for i in items if i.get("id") != item_id]
            changed = len(self.data[collection]) != before
            if changed:
                self._save()
            return changed

    def set_done(self, collection: str, item_id: str, done: bool = True) -> dict | None:
        if collection not in ("wishlist", "travel", "cook"):
            raise ValueError("这张表没有「完成」")
        with self._lock:
            for item in self.data[collection]:
                if item.get("id") == item_id:
                    item["done"] = bool(done)
                    item["done_at"] = stamp() if done else ""
                    self._save()
                    return item
        return None

    # ---------- 忌口过滤 ----------
    def _avoid_hit(self, food: dict) -> str:
        name = str(food.get("name") or "")
        tags = set(food.get("tags") or [])
        for bad in self.data["avoid"]:
            bad_name = str(bad.get("name") or "").strip()
            if bad_name and (bad_name == name or bad_name in name or name in bad_name):
                return str(bad.get("reason") or bad_name)
            bad_tags = set(bad.get("tags") or [])
            if bad_tags & tags:
                return str(bad.get("reason") or bad_name or "撞了忌口标签")
        if self.data["settings"].get("avoid_tagged", True) and "会窜稀" in tags:
            return "自己标了会窜稀"
        return ""

    def candidates(self) -> list[dict]:
        out = []
        for food in self.data["foods"]:
            if not self._avoid_hit(food):
                out.append(food)
        return out

    def avoid_tags(self) -> list[str]:
        """忌口单上被标过的那几个标签，觅食时整体躲开。"""
        tags: set[str] = set()
        for bad in self.data["avoid"]:
            tags |= {str(t) for t in (bad.get("tags") or []) if t}
        return sorted(tags)

    # ---------- 抽餐 ----------
    def pick(self, meal: str | None = None, category: str | None = None) -> dict:
        with self._lock:
            meal_key = meal or self.guess_meal()
            pool = self.candidates()
            if category:
                # 点名要某类，就不管规矩了
                pool = [f for f in pool if f.get("category") == category]
            else:
                # 正餐不抽零食和饮料，免得一碗饭配一包薯片
                blocked = MEAL_CATEGORY_BLOCK.get(meal_key, ())
                if blocked:
                    narrowed = [f for f in pool if f.get("category") not in blocked]
                    if not narrowed:
                        logger.info(
                            "[肥鱼饭桌] %s 池子里只剩零食饮料了，这次不挑了",
                            MEAL_LABELS.get(meal_key, meal_key),
                        )
                    else:
                        pool = narrowed
            if not pool:
                return {"ok": False, "reason": "食物池空了，或者全被忌口挡住了"}
            # 开了「吃了要花钱」就只在买得起的里面挑
            charge = False
            if self.economy_on() and self.data["settings"].get("meal_cost"):
                affordable = [f for f in pool if self.price_of(f) <= self.money()]
                if not affordable:
                    return {
                        "ok": False,
                        "reason": "钱包空了，先去打份工吧",
                        "need_job": True,
                        "money": self.money(),
                    }
                pool = affordable
                charge = True
            weights = []
            for food in pool:
                # 没吃过的稍微优先，吃过太多次的降权
                count = sum(1 for r in self.data["log"] if r.get("name") == food.get("name"))
                w = max(0.25, 1.0 / (1 + 0.35 * count))
                # 她自己记过「爱吃」的加权，记几次加几次
                hits = self.taste_hits(str(food.get("name") or ""))
                if hits:
                    w *= 1.0 + 0.35 * min(hits, 4)
                weights.append(w)
            chosen = random.choices(pool, weights=weights, k=1)[0]
            cost = self.price_of(chosen) if charge else 0
            if cost:
                self.spend(cost, f"吃 {chosen.get('name')}", "meal")
            record = {
                "id": new_id(),
                "food_id": chosen.get("id"),
                "name": chosen.get("name"),
                "category": chosen.get("category"),
                "meal": meal_key,
                "source": "random",
                "cost": cost,
                "at": stamp(),
            }
            self.data["log"].insert(0, record)
            if len(self.data["log"]) > 2000:
                del self.data["log"][2000:]
            self._save()
            self.taste_record(str(chosen.get("name") or ""), meal_key, "")
            return {
                "ok": True,
                "meal": meal_key,
                "meal_label": MEAL_LABELS.get(meal_key, "加餐"),
                "food": chosen,
                "record": record,
                "cost": cost,
                "money": self.money(),
                "egg": self.egg(),
            }

    @staticmethod
    def guess_meal(dt: datetime | None = None) -> str:
        h = (dt or now()).hour
        if 5 <= h < 10:
            return "breakfast"
        if 10 <= h < 15:
            return "lunch"
        if 15 <= h < 17:
            return "afternoon"
        if 17 <= h < 22:
            return "dinner"
        return "midnight"

    def egg(self) -> dict | None:
        p = float(self.data["settings"].get("egg_probability") or 0)
        if p <= 0 or random.random() > p:
            return None
        kind = random.choice(list(EGG_POOL.keys()))
        return {"kind": kind, "text": random.choice(EGG_POOL[kind])}

    # ---------- 口味本（taste.json） ----------
    @staticmethod
    def _blank_taste() -> dict[str, Any]:
        return {"version": 1, "loves": [], "tried": []}

    def _load_taste(self) -> None:
        if not self.taste_path.exists():
            self._save_taste()
            return
        try:
            raw = json.loads(self.taste_path.read_text(encoding="utf-8"))
        except Exception:
            try:
                self.taste_path.replace(self.taste_path.with_suffix(".broken.json"))
            except Exception:
                pass
            self.taste = self._blank_taste()
            self._save_taste()
            return
        if not isinstance(raw, dict):
            raw = self._blank_taste()
        for key, value in self._blank_taste().items():
            raw.setdefault(key, value)
        for key in ("loves", "tried"):
            if not isinstance(raw.get(key), list):
                raw[key] = []
        self.taste = raw

    def _save_taste(self) -> None:
        try:
            tmp = self.taste_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.taste, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.taste_path)
        except Exception:
            logger.exception("[肥鱼饭桌] 口味本写不进去")

    def taste_mark(self, name: str, note: str = "") -> dict:
        """记一道「爱吃」。同一道再记一次就把钩子加重。"""
        name = str(name or "").strip()[:40]
        if not name:
            raise ValueError("爱吃啥？说个名字")
        with self._lock:
            row = None
            for item in self.taste["loves"]:
                if str(item.get("name") or "") == name:
                    row = item
                    break
            if row is None:
                row = {"name": name, "hits": 1, "note": "", "since": today_str()}
                self.taste["loves"].insert(0, row)
            else:
                row["hits"] = int(row.get("hits") or 1) + 1
            if note:
                row["note"] = str(note).strip()[:80]
            self._save_taste()
            return dict(row)

    def taste_unmark(self, name: str) -> bool:
        name = str(name or "").strip()
        with self._lock:
            before = len(self.taste["loves"])
            self.taste["loves"] = [
                x for x in self.taste["loves"] if str(x.get("name") or "") != name
            ]
            if len(self.taste["loves"]) == before:
                return False
            self._save_taste()
            return True

    def taste_record(self, name: str, meal: str = "", verdict: str = "") -> dict:
        """记一道「吃过」。verdict 可以是 好吃/一般/不想再吃。"""
        name = str(name or "").strip()[:40] or "一份不知道是什么"
        verdict = str(verdict or "").strip()[:10]
        if verdict not in ("", "好吃", "一般", "不想再吃"):
            verdict = ""
        rec = {
            "name": name,
            "meal": meal or "",
            "verdict": verdict,
            "day": today_str(),
            "at": stamp(),
        }
        with self._lock:
            self.taste["tried"].insert(0, rec)
            del self.taste["tried"][600:]
            self._save_taste()
            return rec

    def taste_loves(self) -> list[dict]:
        return [dict(x) for x in self.taste.get("loves") or []]

    def taste_hits(self, name: str) -> int:
        for item in self.taste.get("loves") or []:
            if str(item.get("name") or "") == name:
                return int(item.get("hits") or 1)
        return 0

    def taste_snapshot(self) -> dict:
        loves = sorted(
            self.taste.get("loves") or [],
            key=lambda x: (-int(x.get("hits") or 1), str(x.get("name") or "")),
        )
        return {
            "loves": [dict(x) for x in loves[:30]],
            "tried": [dict(x) for x in (self.taste.get("tried") or [])[:40]],
        }

    # ---------- 钱包（她自己的，跟群友签到那套无关） ----------
    def _ensure_wallet(self) -> None:
        w = self.data.setdefault("wallet", {"money": 0, "log": []})
        if not isinstance(w.get("log"), list):
            w["log"] = []
        w["money"] = _to_int(w.get("money"), 0)
        if not w.get("started") and self.data["settings"].get("economy_enabled"):
            w["money"] += max(0, _to_int(self.data["settings"].get("wallet_start"), 2000))
            w["started"] = True
            self._save()

    def economy_on(self) -> bool:
        return bool(self.data["settings"].get("economy_enabled"))

    def money(self) -> int:
        self._ensure_wallet()
        return _to_int(self.data["wallet"].get("money"), 0)

    def _wallet_write(self, amount: int, note: str, kind: str) -> dict:
        w = self.data["wallet"]
        entry = {
            "id": new_id(),
            "kind": kind,
            "amount": int(amount),
            "note": str(note or "")[:80],
            "day": today_str(),
            "at": stamp(),
        }
        w["log"].insert(0, entry)
        if len(w["log"]) > 400:
            del w["log"][400:]
        self._save()
        return entry

    def earn(self, amount: int, note: str = "", kind: str = "job") -> int:
        with self._lock:
            self._ensure_wallet()
            amount = int(amount)
            self.data["wallet"]["money"] = max(0, self.money() + amount)
            self._wallet_write(amount, note, kind)
            return self.data["wallet"]["money"]

    def spend(self, amount: int, note: str = "", kind: str = "buy") -> bool:
        with self._lock:
            self._ensure_wallet()
            amount = max(0, int(amount))
            if amount > self.money():
                return False
            self.data["wallet"]["money"] = self.money() - amount
            self._wallet_write(-amount, note, kind)
            return True

    def price_of(self, food: dict) -> int:
        price = _to_int(food.get("price"), 0)
        if price > 0:
            return price
        return DEFAULT_PRICES.get(str(food.get("category") or ""), 12)

    def find_food(self, name: str) -> dict | None:
        key = str(name or "").strip()
        if not key:
            return None
        exact = [f for f in self.data["foods"] if str(f.get("name")) == key]
        if exact:
            return exact[0]
        loose = [f for f in self.data["foods"] if key in str(f.get("name") or "")]
        return loose[0] if loose else None

    def buy(self, name: str) -> dict:
        """从食物池里买一份。扣钱、记今天、记口味本。"""
        with self._lock:
            if not self.economy_on():
                return {"ok": False, "reason": "钱包还没开，先去设置里打开「打工挣钱」"}
            food = self.find_food(name)
            if not food:
                return {"ok": False, "reason": f"食物池里没有「{name}」"}
            price = self.price_of(food)
            if self.money() < price:
                return {
                    "ok": False,
                    "reason": f"钱不够，还差 {price - self.money()} 块",
                    "need": price,
                    "money": self.money(),
                }
            self.spend(price, f"买 {food.get('name')}", "buy")
            meal_key = self.guess_meal()
            record = {
                "id": new_id(),
                "food_id": food.get("id"),
                "name": food.get("name"),
                "category": food.get("category"),
                "meal": meal_key,
                "source": "buy",
                "at": stamp(),
            }
            self.data["log"].insert(0, record)
            if len(self.data["log"]) > 2000:
                del self.data["log"][2000:]
            self._save()
            self.taste_record(str(food.get("name") or ""), meal_key, "")
            return {
                "ok": True,
                "food": food,
                "price": price,
                "money": self.money(),
                "record": record,
            }

    def feed(self, name: str = "", amount: int = 0) -> dict:
        """主人投喂：吃的照记、钱照给，都不花她自己的工钱。"""
        with self._lock:
            if not self.data["settings"].get("feed_enabled", True):
                return {"ok": False, "reason": "她这会儿不接投喂（设置里「接受主人投喂」关着）"}
            name = str(name or "").strip()[:24]
            amount = max(0, min(_to_int(amount, 0), 999999))
            if not name and not amount:
                return {"ok": False, "reason": "喂点啥，或者塞点钱，别空手来"}
            out = {"ok": True, "food": None, "record": None, "money_given": 0}
            if name:
                food = self.find_food(name)
                if not food:
                    # 池子里没有也照吃——是主人喂的，不挑
                    food = {"id": "", "name": name, "category": "零食", "tags": [], "price": 0}
                meal_key = self.guess_meal()
                record = {
                    "id": new_id(),
                    "food_id": food.get("id"),
                    "name": food.get("name"),
                    "category": food.get("category"),
                    "meal": meal_key,
                    "source": "feed",
                    "cost": 0,
                    "at": stamp(),
                }
                self.data["log"].insert(0, record)
                if len(self.data["log"]) > 2000:
                    del self.data["log"][2000:]
                self._save()
                if self.data["settings"].get("feed_log_taste", True):
                    self.taste_record(str(food.get("name") or ""), meal_key, "")
                    try:
                        self.taste_mark(str(food.get("name") or ""), "")
                    except ValueError:
                        pass
                out["food"] = food
                out["record"] = record
            if amount:
                self.earn(amount, "主人投喂", "feed")
                out["money_given"] = amount
            out["money"] = self.money()
            return out

    def jobs_today(self) -> int:
        day = today_str()
        return sum(
            1
            for e in (self.data.get("wallet") or {}).get("log") or []
            if e.get("kind") == "job" and e.get("day") == day
        )

    def wallet_snapshot(self) -> dict:
        self._ensure_wallet()
        w = self.data["wallet"]
        day = today_str()
        today_log = [e for e in (w.get("log") or []) if e.get("day") == day]
        return {
            "enabled": self.economy_on(),
            "money": self.money(),
            "jobs_today": self.jobs_today(),
            "earned_today": sum(int(e.get("amount") or 0) for e in today_log if int(e.get("amount") or 0) > 0),
            "spent_today": -sum(int(e.get("amount") or 0) for e in today_log if int(e.get("amount") or 0) < 0),
            "log": [dict(e) for e in (w.get("log") or [])[:40]],
            "prices": dict(DEFAULT_PRICES),
        }

    # ---------- 工资卡（只读排班工坊，钱进这边的钱包） ----------
    def salary_settled(self, day: str | None = None) -> bool:
        day = day or today_str()
        return day in (self.data.get("salary_settled") or [])

    def settle_salary(self, card: dict) -> dict:
        """把工资卡上「今天挣了多少」记进钱包。一天只结一次。"""
        with self._lock:
            if not card or not card.get("enabled"):
                return {"ok": False, "reason": card.get("reason") or "工资卡没通", "amount": 0}
            day = today_str()
            if self.salary_settled(day):
                return {"ok": False, "reason": "今天的工钱已经结过了", "amount": 0}
            earned = float((card.get("today") or {}).get("earned") or 0)
            amount = int(round(earned))
            if amount <= 0:
                return {
                    "ok": False,
                    "reason": "今天还没挣到钱（没打卡或还没开始）",
                    "amount": 0,
                }
            self.earn(amount, f"工资 {day}", "salary")
            settled = self.data.setdefault("salary_settled", [])
            settled.insert(0, day)
            if len(settled) > 400:
                del settled[400:]
            self.data["salary_card"] = card
            self._save()
            return {"ok": True, "amount": amount, "money": self.money(), "day": day}

    def salary_snapshot(self, card: dict | None = None) -> dict:
        card = card or self.data.get("salary_card") or {}
        return {
            "settled_today": self.salary_settled(),
            "card": card,
            "settled_days": len(self.data.get("salary_settled") or []),
        }

    # ---------- 嘴馋 ----------
    def crave_pick(self) -> dict | None:
        """挑一道「现在突然想吃」的。只馋，不算吃，不进今天的账。"""
        with self._lock:
            pool = self.candidates()
            if not pool:
                return None
            weights = []
            for food in pool:
                count = sum(1 for r in self.data["log"] if r.get("name") == food.get("name"))
                weights.append(max(0.25, 1.0 / (1 + 0.35 * count)))
            return random.choices(pool, weights=weights, k=1)[0]

    def log_crave(self, food: dict, channel: str, text: str, trigger: str = "clock") -> dict:
        with self._lock:
            rec = {
                "id": new_id(),
                "name": str(food.get("name") or "")[:40],
                "category": str(food.get("category") or ""),
                "channel": channel[:60],
                "trigger": trigger,
                "text": str(text or "")[:300],
                "day": today_str(),
                "at": stamp(),
            }
            self.data.setdefault("craves", []).insert(0, rec)
            del self.data["craves"][300:]
            self._save()
            return rec

    def craves_today(self) -> int:
        day = today_str()
        return sum(1 for r in self.data.get("craves") or [] if r.get("day") == day)

    def last_crave_gap_min(self) -> float:
        """距离上一次嘴馋过了多少分钟。没馋过就返回一个很大的数。"""
        rows = self.data.get("craves") or []
        if not rows:
            return 1e9
        try:
            last = datetime.strptime(str(rows[0].get("at") or ""), "%Y-%m-%d %H:%M")
        except Exception:
            return 1e9
        return (now() - last).total_seconds() / 60.0

    # ---------- 手动记吃 ----------
    def log_manual(self, text: str, meal: str | None = None) -> dict:
        with self._lock:
            record = {
                "id": new_id(),
                "food_id": "",
                "name": str(text).strip()[:60] or "一份不知道是什么",
                "category": "",
                "meal": meal or self.guess_meal(),
                "source": "manual",
                "at": stamp(),
            }
            self.data["log"].insert(0, record)
            self._save()
            self.taste_record(record["name"], record["meal"], "")
            return record

    def delete_log(self, item_id: str) -> bool:
        return self.delete("log", item_id)

    def log_of_day(self, day: str | None = None) -> list[dict]:
        day = day or today_str()
        return [r for r in self.data["log"] if str(r.get("at", "")).startswith(day)]

    # ---------- 汇总 ----------
    def summary(self, day: str | None = None) -> dict:
        day = day or today_str()
        rows = self.log_of_day(day)
        rows_sorted = sorted(rows, key=lambda r: r.get("at", ""))
        by_meal: dict[str, list[dict]] = {}
        for r in rows_sorted:
            by_meal.setdefault(r.get("meal") or "other", []).append(r)

        lines = [f"{day} 今日吃喝"]
        if not rows_sorted:
            lines.append("（今天还什么都没记）")
        else:
            for key, label in MEAL_LABELS.items():
                items = by_meal.get(key) or []
                if not items:
                    continue
                names = "、".join(str(i.get("name")) for i in items)
                lines.append(f"{label}：{names}")
            names_all = [str(r.get("name")) for r in rows_sorted]
            lines.append(f"一共 {len(rows_sorted)} 条：{'、'.join(names_all)}")
            cats = [r.get("category") for r in rows_sorted if r.get("category")]
            if cats:
                counts: dict[str, int] = {}
                for c in cats:
                    counts[c] = counts.get(c, 0) + 1
                top = max(counts.items(), key=lambda kv: kv[1])
                lines.append(f"吃得最多的是{top[0]}（{top[1]} 样）。")
        text = "\n".join(lines)
        return {
            "day": day,
            "text": text,
            "rows": rows_sorted,
            "by_meal": by_meal,
            "count": len(rows_sorted),
        }

    def archive_summary(self, day: str | None = None) -> dict:
        with self._lock:
            data = self.summary(day)
            if data["count"] == 0:
                return data
            self.data["summaries"] = [
                s for s in self.data["summaries"] if s.get("day") != data["day"]
            ]
            self.data["summaries"].insert(
                0,
                {
                    "day": data["day"],
                    "text": data["text"],
                    "count": data["count"],
                    "at": stamp(),
                },
            )
            del self.data["summaries"][120:]
            self._save()
            return data

    # ---------- 设置 ----------
    def patch_settings(self, patch: dict) -> dict:
        with self._lock:
            s = self.data["settings"]
            for key, value in (patch or {}).items():
                if key == "meal_times" and isinstance(value, dict):
                    for m, t in value.items():
                        if m in ("breakfast", "lunch", "dinner") and _valid_hhmm(t):
                            s["meal_times"][m] = t
                elif key == "snack_windows":
                    windows = [w for w in _as_list(value) if _valid_hhmm(w)]
                    if windows:
                        s["snack_windows"] = windows[:6]
                elif key == "crave_times":
                    times = [t for t in _as_list(value) if _valid_hhmm(t)]
                    s["crave_times"] = times[:8]
                elif key in ("snack_probability", "egg_probability", "crave_probability", "ctx_probability"):
                    try:
                        s[key] = min(1.0, max(0.0, float(value)))
                    except Exception:
                        pass
                elif key in (
                    "push_enabled",
                    "snack_enabled",
                    "avoid_tagged",
                    "crave_enabled",
                    "ctx_enabled",
                    "ctx_speak",
                    "companion_schedule",
                    "companion_schedule_crave",
                    "economy_enabled",
                    "meal_cost",
                    "feed_enabled",
                    "feed_log_taste",
                    "feed_chat_enabled",
                    "feed_chat_speak",
                    "auto_add_enabled",
                    "auto_add_review",
                    "auto_add_speak",
                    "auto_notify",
                    "pending_notify",
                    "eat_bubble_enabled",
                    "salary_enabled",
                ):
                    s[key] = bool(value)
                    if key == "auto_notify":
                        # 新开关接管老名字，免得旧配置里开着 auto_add_speak 就关不掉
                        s["auto_add_speak"] = bool(value)
                elif key in ("summary_time", "target_umo", "forage_time", "crave_groups", "crave_quiet", "job_time", "eat_bubble_groups"):
                    s[key] = str(value).strip()
                elif key == "memory_backend":
                    want = str(value).strip().lower()
                    if want in ("auto", "companion", "builtin"):
                        s["memory_backend"] = want
                elif key == "crave_scope":
                    scope = str(value).strip()
                    if scope in ("private", "group", "both"):
                        s["crave_scope"] = scope
                elif key in ("salary_settle_time", "salary_db", "salary_worker"):
                    s[key] = str(value).strip()
                elif key == "salary_rate":
                    try:
                        s["salary_rate"] = min(3.0, max(0.0, float(value)))
                    except Exception:
                        pass
                elif key in ("forage_count", "forage_daily"):
                    try:
                        s[key] = max(0, min(int(value), 20))
                    except Exception:
                        pass
                elif key in ("job_probability", "job_flop_rate", "eat_bubble_probability"):
                    try:
                        s[key] = min(1.0, max(0.0, float(value)))
                    except Exception:
                        pass
                elif key == "wallet_start":
                    try:
                        s["wallet_start"] = max(0, min(int(value), 9999))
                    except Exception:
                        pass
                elif key in ("job_daily_max", "auto_add_daily"):
                    try:
                        s[key] = max(0, min(int(value), 20))
                    except Exception:
                        pass
                elif key == "eat_bubble_gap_min":
                    try:
                        s[key] = max(0, min(int(value), 1440))
                    except Exception:
                        pass
                elif key in ("crave_daily_max", "crave_gap_min", "ctx_cooldown_min"):
                    try:
                        s[key] = max(0, min(int(value), 1440))
                    except Exception:
                        pass
            self._save()
            return s

    # ---------- 给面板的整包 ----------
    def snapshot(self) -> dict:
        with self._lock:
            today = self.summary()
            return {
                "foods": self.data["foods"],
                "wishlist": self.data["wishlist"],
                "travel": self.data["travel"],
                "cook": self.data["cook"],
                "avoid": self.data["avoid"],
                "pending": self.data.get("pending", [])[:100],
                "log": self.data["log"][:200],
                "craves": self.data.get("craves", [])[:30],
                "summaries": self.data["summaries"][:30],
                "settings": self.data["settings"],
                "today": {
                    "day": today["day"],
                    "count": today["count"],
                    "text": today["text"],
                    "rows": today["rows"],
                },
                "stats": {
                    "foods": len(self.data["foods"]),
                    "wish_open": sum(1 for w in self.data["wishlist"] if not w.get("done")),
                    "wish_done": sum(1 for w in self.data["wishlist"] if w.get("done")),
                    "travel_open": sum(1 for t in self.data["travel"] if not t.get("done")),
                    "travel_done": sum(1 for t in self.data["travel"] if t.get("done")),
                    "cook_open": sum(1 for c in self.data["cook"] if not c.get("done")),
                    "avoid": len(self.data["avoid"]),
                    "pending": len(self.data.get("pending", [])),
                    "today": today["count"],
                    "crave_today": self.craves_today(),
                    "money": self.money(),
                    "jobs_today": self.jobs_today(),
                },
                "categories": CATEGORIES,
                "tag_presets": TAG_PRESETS,
                "meal_labels": MEAL_LABELS,
                "taste": self.taste_snapshot(),
                "wallet": self.wallet_snapshot(),
            }


def _valid_hhmm(text: Any) -> bool:
    try:
        h, m = str(text).split(":")
        return 0 <= int(h) <= 23 and 0 <= int(m) <= 59
    except Exception:
        return False
