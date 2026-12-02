"""肥鱼饭桌 · 面板接口

面板（views/kitchen/index.html）经 bridge 调到 /api/v1/plugins/extensions/<plugin>/page/...
这里注册的就是 `/astrbot_plugin_feiyu_kitchen/page/...` 那一段。

返回约定：一律 `{"ok": true, "data": {...}}`，data 里同时带上最新快照，
这样面板改完一条就能就地重绘，不用再拉一次全量。
"""

from __future__ import annotations

from typing import Any

from quart import jsonify, request

from astrbot.api import logger

from .store import CATEGORIES

PLUGIN_NAME = "astrbot_plugin_feiyu_kitchen"
PAGE_API_PREFIXES = (f"/{PLUGIN_NAME}/page", "/astrbot_plugin_feiyu_kitchen/page")


def _ok(data: Any = None):
    return jsonify({"ok": True, "data": data})


def _err(message: str, code: int = 400):
    resp = jsonify({"ok": False, "error": message, "data": None})
    resp.status_code = code
    return resp


class KitchenPageApi:
    def __init__(self, plugin):
        self.plugin = plugin
        self.store = plugin.store

    @property
    def context(self):
        return self.plugin.context

    def _snap(self, item: Any = None, **extra) -> dict:
        snap = self.store.snapshot()
        try:
            snap["salary"] = self.store.salary_snapshot()
        except Exception:
            snap["salary"] = {}
        payload = {"item": item, "snapshot": snap}
        payload.update(extra)
        return payload

    # ---------- 注册 ----------
    def register(self) -> None:
        routes = [
            ("/state", self.api_state, ["GET"], "饭桌全量数据"),
            ("/food", self.api_food, ["POST"], "新增或修改一道吃的"),
            ("/wish", self.api_wish, ["POST"], "记一笔突然想吃"),
            ("/travel", self.api_travel, ["POST"], "存一条旅行美食心愿"),
            ("/cook", self.api_cook, ["POST"], "存一条下厨计划"),
            ("/avoid", self.api_avoid, ["POST"], "记一条忌口"),
            ("/done", self.api_done, ["POST"], "心愿/旅行/下厨打卡"),
            ("/delete", self.api_delete, ["POST"], "按表删除一条"),
            ("/log", self.api_log, ["POST"], "手动记一条吃了什么"),
            ("/roll", self.api_roll, ["POST"], "现在就抽一顿"),
            ("/forage", self.api_forage, ["POST"], "让肥鱼自己去菜场转一圈"),
            ("/crave", self.api_crave, ["POST"], "让她现在就跑去说想吃什么"),
            ("/bubble", self.api_bubble, ["POST"], "立刻去群里冒个泡（验通不通）"),
            ("/dream", self.api_dream, ["POST"], "让她自己编一条旅行美食心愿"),
            ("/recipe", self.api_recipe, ["POST"], "让她自己写一份下厨计划"),
            ("/ctx", self.api_ctx, ["POST"], "看看刚才聊的有没有把她馋到"),
            ("/love", self.api_love, ["POST"], "记一道爱吃的"),
            ("/unlove", self.api_unlove, ["POST"], "从口味本里划掉"),
            ("/taste_note", self.api_taste_note, ["POST"], "记一条吃后感"),
            ("/job", self.api_job, ["POST"], "让她出门打一份工"),
            ("/buy", self.api_buy, ["POST"], "用钱包里的钱买一份吃的"),
            ("/money", self.api_money, ["POST"], "改钱包余额（补钱/清零）"),
            ("/feed", self.api_feed, ["POST"], "主人投喂：喂吃的或塞钱"),
            ("/pending", self.api_pending, ["POST"], "读待审区 / 过审 / 退回 / 全过 / 清空"),
            ("/salary", self.api_salary, ["POST"], "读工资卡（排班工坊的今日工时与工资）"),
            ("/settle", self.api_settle, ["POST"], "把今天的工钱结进钱包"),
            ("/seed", self.api_seed, ["POST"], "给她在排班工坊建员工档案"),
            ("/summary", self.api_summary, ["POST"], "生成并归档今日汇总"),
            ("/memory", self.api_memory, ["POST"], "记忆与日程：状态 / 迁移 / 清空"),
            ("/settings", self.api_settings, ["POST"], "保存设置"),
        ]
        for prefix in PAGE_API_PREFIXES:
            for route, handler, methods, desc in routes:
                self.context.register_web_api(
                    f"{prefix}{route}", handler, methods, desc
                )
        logger.info("[肥鱼饭桌] 面板接口已注册：%s/page/*", PLUGIN_NAME)

    # ---------- 工具 ----------
    async def _body(self) -> dict:
        try:
            data = await request.get_json(silent=True)
        except Exception:
            data = None
        return data if isinstance(data, dict) else {}

    # ---------- 接口 ----------
    async def api_state(self):
        snap = self.store.snapshot()
        try:
            snap["salary"] = self.store.salary_snapshot()
        except Exception:
            snap["salary"] = {}
        try:
            snap["memory"] = self.plugin.memory.stats()
        except Exception:
            snap["memory"] = {}
        return _ok(snap)

    async def api_memory(self):
        body = await self._body()
        act = str(body.get("action") or "status").strip()
        hub = self.plugin.memory
        if act == "migrate":
            r = await hub.migrate_to_companion()
            if not r.get("ok"):
                return _err(str(r.get("reason") or "迁不过去"), 409)
            return _ok(self._snap(None, migrated=r))
        if act == "clear":
            n = hub.clear_builtin(str(body.get("what") or "all"))
            return _ok(self._snap(None, cleared=n))
        if act == "export":
            return _ok(self._snap(None, dump=hub.export()))
        return _ok(self._snap(None, memory=hub.stats()))

    async def api_food(self):
        body = await self._body()
        try:
            item = self.store.add_food(body)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item))

    async def api_wish(self):
        body = await self._body()
        try:
            item = self.store.add_wish(body)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item))

    async def api_travel(self):
        body = await self._body()
        try:
            item = self.store.add_travel(body)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item))

    async def api_cook(self):
        body = await self._body()
        try:
            item = self.store.add_cook(body)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item))

    async def api_avoid(self):
        body = await self._body()
        try:
            item = self.store.add_avoid(body)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item))

    async def api_done(self):
        body = await self._body()
        collection = str(body.get("collection") or "").strip()
        item_id = str(body.get("id") or "").strip()
        done = bool(body.get("done", True))
        if collection not in ("wishlist", "travel", "cook"):
            return _err("这张表没有完成状态")
        item = self.store.set_done(collection, item_id, done)
        if item is None:
            return _err("没找到这一条", 404)
        return _ok(self._snap(item))

    async def api_delete(self):
        body = await self._body()
        collection = str(body.get("collection") or "").strip()
        item_id = str(body.get("id") or "").strip()
        if not item_id:
            return _err("缺 id")
        try:
            changed = self.store.delete(collection, item_id)
        except ValueError as exc:
            return _err(str(exc))
        if not changed:
            return _err("没找到这一条", 404)
        return _ok(self._snap({"deleted": item_id}))

    async def api_log(self):
        body = await self._body()
        text = str(body.get("text") or body.get("name") or "").strip()
        if not text:
            return _err("吃了什么？写一句")
        record = self.store.log_manual(text, body.get("meal"))
        return _ok(self._snap(record))

    async def api_roll(self):
        body = await self._body()
        result = self.store.pick(body.get("meal"), body.get("category"))
        if not result.get("ok"):
            return _err(result.get("reason") or "抽不出来", 409)
        return _ok(self._snap(result.get("food"), result=result))

    async def api_forage(self):
        body = await self._body()
        cat = body.get("category")
        if cat not in CATEGORIES:
            cat = None
        try:
            count = int(body.get("count") or 5)
        except Exception:
            count = 5
        try:
            result = await self.plugin.forager.gather(cat, count)
        except Exception:
            logger.exception("[肥鱼饭桌] 面板觅食失败")
            return _err("菜场那边没应声，过会儿再试")
        return _ok(
            self._snap(
                None,
                items=result.get("items") or [],
                source=result.get("source"),
                tried=result.get("tried") or [],
                skipped=result.get("skipped") or 0,
            )
        )

    async def api_crave(self):
        body = await self._body()
        force = bool(body.get("force", True))
        try:
            result = await self.plugin._crave_push(force=force, trigger="panel")
        except Exception:
            logger.exception("[肥鱼饭桌] 面板嘴馋失败")
            return _err("她这次没馋出来，过会儿再试")
        if not result.get("ok"):
            return _err(result.get("reason") or "没发出去", 409)
        return _ok(self._snap(None, crave=result))

    async def api_ctx(self):
        body = await self._body()
        text = str(body.get("text") or "").strip()
        umo = (
            str(self.store.data["settings"].get("target_umo") or "").strip()
            or getattr(self.plugin, "_last_umo", "")
        )
        try:
            hint = await self.plugin._ctx_think(umo, text)
        except Exception:
            logger.exception("[肥鱼饭桌] 面板上下文想吃失败")
            return _err("这条思路没跑通，过会儿再试")
        if not hint:
            return _ok(self._snap(None, hit=False))
        try:
            item = self.store.add_wish(
                {"text": hint["name"], "note": hint.get("why") or "聊着聊着突然想吃"}
            )
        except Exception:
            item = None
        return _ok(self._snap(item, hit=True, hint=hint))

    async def _pending_notify(self, names: list) -> None:
        """过审收下之后，要不要另开一条消息告诉宁。开关关着就什么都不做。"""
        try:
            s = self.store.data.get("settings") or {}
            if not s.get("pending_notify"):
                return
            clean = [str(n or "").strip() for n in names if str(n or "").strip()]
            if not clean:
                return
            await self.plugin._send("🍽 收下了：" + "、".join(clean[:8]) + "，加进食物池了")
        except Exception:
            logger.debug("[肥鱼饭桌] 过审通知没发出去", exc_info=True)

    async def api_pending(self):
        body = await self._body()
        action = str(body.get("action") or "list").strip()
        if action == "list":
            return _ok(self._snap(None))
        if action == "approve":
            pid = str(body.get("id") or "").strip()
            patch = body.get("patch") or {}
            if not pid:
                return _err("没说是哪一条", 400)
            try:
                food = self.store.approve_pending(pid, patch if isinstance(patch, dict) else {})
            except ValueError as exc:
                return _err(str(exc), 404)
            await self._pending_notify([food.get("name")])
            return _ok(self._snap(food, approved=food.get("name")))
        if action == "reject":
            pid = str(body.get("id") or "").strip()
            if not pid:
                return _err("没说是哪一条", 400)
            if not self.store.reject_pending(pid):
                return _err("这条不在待审区了", 404)
            return _ok(self._snap(None))
        if action == "approve_all":
            names = self.store.approve_all_pending()
            await self._pending_notify(names)
            return _ok(self._snap(None, approved=len(names), names=names[:20]))
        if action == "clear":
            n = self.store.clear_pending()
            return _ok(self._snap(None, cleared=n))
        return _err("不认识的动作", 400)

    async def api_bubble(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        if not name:
            food = self.store.crave_pick() or {}
            name = str(food.get("name") or "").strip()
        if not name:
            return _err("食物池空着，没东西可冒")
        try:
            result = await self.plugin._eat_bubble({"name": name}, "", "", force=True)
        except Exception:
            logger.exception("[肥鱼饭桌] 面板冒泡失败")
            return _err("冒泡的时候出错了")
        if not result.get("ok"):
            return _err(result.get("reason") or "没发出去", 409)
        return _ok(self._snap(None, bubble=result.get("text"), sent=result.get("sent")))

    async def api_dream(self):
        body = await self._body()
        try:
            dream = await self.plugin._dream_travel(
                city=str(body.get("city") or "").strip(),
                umo=str(self.store.data["settings"].get("target_umo") or "").strip() or None,
            )
        except Exception:
            logger.exception("[肥鱼饭桌] 生成旅行心愿失败")
            return _err("她这次没想出来，过会儿再试")
        if not dream:
            return _err("没编出来，换个说法再试一次", 409)
        try:
            item = self.store.add_travel(dream)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item, dream=dream))

    async def api_recipe(self):
        body = await self._body()
        try:
            plan = await self.plugin._draft_cook(
                dish=str(body.get("dish") or "").strip(),
                umo=str(self.store.data["settings"].get("target_umo") or "").strip() or None,
            )
        except Exception:
            logger.exception("[肥鱼饭桌] 生成菜谱失败")
            return _err("她这次没写出来，过会儿再试")
        if not plan:
            return _err("没写出来，换个菜名再试一次", 409)
        try:
            item = self.store.add_cook(plan)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(item, plan=plan))

    async def api_summary(self):
        body = await self._body()
        data = self.store.archive_summary(body.get("day"))
        return _ok(self._snap(None, summary=data))

    async def api_settings(self):
        body = await self._body()
        settings = self.store.patch_settings(body)
        return _ok(self._snap(settings))

    async def api_love(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        try:
            row = self.store.taste_mark(name, str(body.get("note") or "").strip())
        except ValueError as exc:
            return _err(str(exc))
        return _ok(self._snap(None, love=row))

    async def api_unlove(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        if not self.store.taste_unmark(name):
            return _err("口味本里没有这一道", 404)
        return _ok(self._snap(None, removed=name))

    async def api_taste_note(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        if not name:
            return _err("哪一道？")
        rec = self.store.taste_record(
            name,
            str(body.get("meal") or ""),
            str(body.get("verdict") or ""),
        )
        return _ok(self._snap(None, tried=rec))

    # ---------- 打工与钱包 ----------
    async def api_job(self):
        body = await self._body()
        result = await self.plugin._do_job(force=bool(body.get("force")), send=False)
        if not result.get("ok"):
            return _err(str(result.get("reason") or "打不了"), 409)
        return _ok(self._snap(None, job=result.get("job"), money=result.get("money"), text=result.get("text")))

    async def api_buy(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        if not name:
            return _err("买哪一道？")
        result = self.store.buy(name)
        if not result.get("ok"):
            return _err(str(result.get("reason") or "买不了"), 409)
        return _ok(self._snap(None, bought=result.get("food"), price=result.get("price")))

    async def api_feed(self):
        body = await self._body()
        name = str(body.get("name") or "").strip()
        try:
            amount = int(float(body.get("amount") or 0))
        except Exception:
            amount = 0
        if not name and amount <= 0:
            return _err("喂点啥，或者塞点钱")
        result = self.store.feed(name, amount)
        if not result.get("ok"):
            return _err(str(result.get("reason") or "她没接"), 409)
        try:
            await self.plugin._sync_companion(
                f"被宁投喂了{name}" if name else f"宁塞了{amount}块零花"
            )
        except Exception:
            pass
        return _ok(
            self._snap(
                result.get("record"),
                fed=result.get("food"),
                money_given=result.get("money_given"),
                money=result.get("money"),
            )
        )

    async def api_money(self):
        body = await self._body()
        delta = body.get("delta")
        if delta is not None:
            try:
                amount = int(float(delta))
            except Exception:
                return _err("要加多少？")
            if amount >= 0:
                self.store.earn(amount, "手动加钱", "adjust")
            elif not self.store.spend(-amount, "手动扣钱", "adjust"):
                return _err("钱不够扣", 409)
        return _ok(self._snap(None))

    # ---------- 工资卡 ----------
    async def api_salary(self):
        card = self.plugin._salary_card()
        if card.get("enabled"):
            self.store.data["salary_card"] = card
        return _ok(
            {
                "card": card,
                "settled_today": self.store.salary_settled(),
                "db": str(self.plugin._salary_db()),
            }
        )

    async def api_settle(self):
        result = await self.plugin._settle_salary()
        if not result.get("ok"):
            return _err(str(result.get("reason") or "没结成"), 409)
        return _ok(self._snap(None, settled=result))

    async def api_seed(self):
        try:
            info = self.plugin._salary_ready()
        except Exception as exc:  # noqa: BLE001
            return _err(f"建档失败：{exc}", 500)
        if info.get("reason"):
            return _err(str(info.get("reason")), 409)
        return _ok(
            {
                "created": bool(info.get("created")),
                "seeded": bool(info.get("seeded")),
                "card": self.plugin._salary_card(),
            }
        )
