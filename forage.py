"""肥鱼觅食：让饭桌自己长出菜来。

三层来源，按配置依次尝试：
1. web  —— 用一个联网搜索 API 搜实时菜谱，再让模型从结果里挑菜名（真·上网）
2. llm  —— 让模型按分类自己想（模型翻菜谱，不联网）
3. seed —— 内置种子库兜底，保证面板不空转

web 这层认 AstrBot 后台配的那家搜索服务：DeepSeek / Tavily / BoCha / Brave / Exa /
SerpApi / 百度 AI 搜索 / anysearch / Firecrawl，填了哪家的 key 就用哪家。

结果永远带 source 字段，面板上看得见这盘菜是哪条路来的。
"""

from __future__ import annotations

import json
import random
import re
from typing import Any

from astrbot.api import logger

# 标签白名单：模型乱写的标签一律丢掉，只留这套
TAG_WHITELIST = {
    "辣的",
    "凉性的",
    "会窜稀",
    "高蛋白",
    "油炸",
    "甜口",
    "发物",
    "冰的",
}

CATEGORY_HINT = {
    "海鲜": "鱼、虾、蟹、贝、鱿鱼、海胆这类水产做的菜",
    "主食": "面、饭、粥、粉、包子、馒头、饼这类能顶饱的",
    "甜点": "蛋糕、糖水、冰品、中式点心这类甜的",
    "零食": "小吃、零嘴、卤味、果干这类随手吃的",
    "饮品": "茶、咖啡、奶茶、果汁、汤水这类喝的",
}

# 给模型换换口味，别每次都是那八道
MOODS = [
    "家常菜",
    "街边小店",
    "夜市摊",
    "老字号馆子",
    "外卖常点",
    "早市早点",
    "外婆会做的",
    "夏天吃的",
    "冬天吃的",
    "下酒菜",
]

# 兜底种子库（每类 12 条，够撑起一个空面板）
SEED_POOL: dict[str, list[tuple[str, list[str]]]] = {
    "海鲜": [
        ("白灼虾", ["高蛋白"]),
        ("清蒸鲈鱼", ["高蛋白"]),
        ("蒜蓉粉丝扇贝", ["高蛋白"]),
        ("辣炒花蛤", ["辣的", "高蛋白"]),
        ("椒盐皮皮虾", ["油炸", "高蛋白"]),
        ("葱姜炒蟹", ["高蛋白", "凉性的"]),
        ("酸菜鱼", ["辣的"]),
        ("烤生蚝", ["高蛋白"]),
        ("香辣蟹", ["辣的", "凉性的"]),
        ("三文鱼刺身", ["凉性的", "冰的"]),
        ("爆炒鱿鱼", ["辣的"]),
        ("海胆蒸蛋", ["高蛋白"]),
    ],
    "主食": [
        ("兰州牛肉面", []),
        ("番茄鸡蛋面", []),
        ("扬州炒饭", []),
        ("重庆小面", ["辣的"]),
        ("猪肉煎饺", ["油炸"]),
        ("小笼包", []),
        ("葱油拌面", []),
        ("广式煲仔饭", []),
        ("杂粮粥", ["凉性的"]),
        ("手抓饼", ["油炸"]),
        ("螺蛳粉", ["辣的"]),
        ("卤肉饭", []),
    ],
    "甜点": [
        ("双皮奶", ["甜口", "凉性的"]),
        ("杨枝甘露", ["甜口", "凉性的"]),
        ("提拉米苏", ["甜口"]),
        ("葡式蛋挞", ["甜口"]),
        ("芋圆烧仙草", ["甜口", "凉性的"]),
        ("红豆沙", ["甜口"]),
        ("芒果班戟", ["甜口", "凉性的"]),
        ("舒芙蕾", ["甜口"]),
        ("桂花糕", ["甜口"]),
        ("芝士蛋糕", ["甜口"]),
        ("雪媚娘", ["甜口", "冰的"]),
        ("绿豆糕", ["甜口", "凉性的"]),
    ],
    "零食": [
        ("辣条", ["辣的", "会窜稀"]),
        ("原味薯片", ["油炸"]),
        ("盐焗鸡爪", []),
        ("卤味鸭脖", ["辣的"]),
        ("锅巴", ["油炸"]),
        ("蜜饯梅子", ["甜口"]),
        ("海苔", []),
        ("每日坚果", []),
        ("花生牛轧糖", ["甜口"]),
        ("肉松饼", ["甜口"]),
        ("焦糖爆米花", ["甜口"]),
        ("话梅", ["甜口"]),
    ],
    "饮品": [
        ("冰美式", ["冰的", "凉性的"]),
        ("珍珠奶茶", ["甜口", "冰的"]),
        ("鲜榨橙汁", ["凉性的"]),
        ("柠檬水", ["凉性的", "冰的"]),
        ("热可可", ["甜口"]),
        ("酸梅汤", ["凉性的"]),
        ("现磨豆浆", []),
        ("原味酸奶", ["凉性的"]),
        ("桂花酒酿", ["甜口"]),
        ("生椰拿铁", ["冰的"]),
        ("蜂蜜柚子茶", ["甜口"]),
        ("气泡水", ["冰的", "凉性的"]),
    ],
}

# 各家的底层函数名 + 它自己那份 API 认的附加参数。
# 查询字段名不统一（多数叫 query，brave / serpapi 叫 q），见 _Q_FIELD。
# DeepSeek 不在这里：它是 AstrBot 的工具类，插件里直调不到，另外走 _deepseek_search。
_WEB_PROVIDERS: dict[str, tuple[str, dict[str, Any]]] = {
    "tavily": (
        "_tavily_search",
        {
            "max_results": 5,
            "search_depth": "basic",
            "topic": "general",
            "include_favicon": True,
        },
    ),
    "bocha": ("_bocha_search", {"count": 5, "summary": True}),
    "brave": ("_brave_search", {"count": 5}),
    "exa": ("_exa_search", {"numResults": 5}),
    "anysearch": ("_anysearch_search", {"count": 5}),
    "serpapi": ("_serpapi_search", {"engine": "google", "num": 5}),
    "baidu_ai_search": (
        "_baidu_search",
        {"search_source": "baidu_search_v2", "resource_type_filter": [{"type": "web", "top_k": 5}]},
    ),
    "firecrawl": ("_firecrawl_search", {"limit": 5}),
}

_Q_FIELD = {"brave", "serpapi"}

DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\[.*?\])\s*```", re.S)
_NAME_CLEAN = re.compile(r"[「」\"'《》【】\s]+")


def _name_ok(name: str) -> bool:
    if not (2 <= len(name) <= 16):
        return False
    # 句子、解释、括号说明都不要
    for bad in ("的", "可以", "推荐", "做法", "步骤", "https", "。", "，", "："):
        if bad in name:
            return False
    return True


class Forager:
    """把「找菜」这件事拆成三条腿，哪条能走就走哪条。"""

    def __init__(self, plugin) -> None:
        self.plugin = plugin

    # ---------------- 对外入口 ----------------

    async def gather(
        self,
        category: str | None = None,
        count: int = 5,
        umo: str | None = None,
    ) -> dict[str, Any]:
        """找 count 条新菜，直接落库，返回 {items, source, tried}。"""
        from .store import CATEGORIES

        store = self.plugin.store
        count = max(1, min(int(count or 5), 20))
        cats = [category] if category in CATEGORIES else list(CATEGORIES)

        existing = {f.get("name", "") for f in store.data["foods"]}
        avoid_names = [a.get("name", "") for a in store.data["avoid"] if a.get("name")]
        avoid_tags = store.avoid_tags()

        mode = str(self.plugin.config.get("forage_source", "auto") or "auto").lower()
        tried: list[str] = []
        raw: list[dict] = []
        source = ""

        if mode in ("web", "auto"):
            tried.append("web")
            raw = await self._web_items(cats, count, existing, avoid_names)
            if raw:
                source = "web"

        if not raw and mode in ("llm", "auto", "web"):
            tried.append("llm")
            raw = await self._llm_items(cats, count, existing, avoid_names, umo)
            if raw:
                source = "llm"

        if not raw:
            tried.append("seed")
            raw = self._seed_items(cats, count, existing)
            source = "seed"

        added: list[dict] = []
        skipped = 0
        for item in raw:
            name = item.get("name", "")
            if not name or name in existing:
                skipped += 1
                continue
            if any(a and (a in name or name in a) for a in avoid_names):
                skipped += 1
                continue
            tags = [t for t in item.get("tags", []) if t in TAG_WHITELIST]
            if avoid_tags and set(tags) & set(avoid_tags):
                skipped += 1
                continue
            try:
                added.append(
                    store.add_food(
                        {
                            "name": name,
                            "category": item.get("category") or cats[0],
                            "tags": tags,
                            "note": item.get("note", ""),
                            "source": source,
                        }
                    )
                )
                existing.add(name)
            except Exception as exc:  # 单条坏掉不该拖垮整轮
                logger.warning("[feiyu_kitchen] 觅食入库失败 %s: %s", name, exc)
            if len(added) >= count:
                break

        return {
            "items": added,
            "source": source,
            "tried": tried,
            "skipped": skipped,
            "empty": not added,
        }

    # ---------------- web 层 ----------------

    async def _web_items(
        self,
        cats: list[str],
        count: int,
        existing: set[str],
        avoid_names: list[str],
    ) -> list[dict]:
        corpus = []
        for cat in cats[:3]:
            query = f"{cat} {random.choice(['好吃的', '推荐', '菜谱', '有哪些', '必吃'])}"
            for text in await self._search(query, cat):
                if text and text not in corpus:
                    corpus.append(text)
        if not corpus:
            return []
        return await self._extract_with_llm(
            "\n---\n".join(corpus)[:6000], cats, count, existing, avoid_names
        )

    def _provider_settings(self) -> dict:
        """拿 AstrBot 的 provider_settings。拿不到就给空 dict。"""
        try:
            cfg = self.plugin.context.get_config() or {}
            ps = dict(cfg.get("provider_settings") or {})
        except Exception:
            return {}
        return ps

    @staticmethod
    def _has_any_key(ps: dict) -> bool:
        for key, val in (ps or {}).items():
            if not (key.startswith("websearch_") and key.endswith("_key")):
                continue
            if isinstance(val, list) and any(str(x).strip() for x in val):
                return True
            if isinstance(val, str) and val.strip():
                return True
        return False

    async def _search(self, query: str, cat: str) -> list[str]:
        """走联网搜索。没有 key、请求挂了都返回空，让上层回落。"""
        ps = self._provider_settings()
        if not ps:
            return []

        prov = str(ps.get("websearch_provider") or "").strip()
        # 后台那个"联网搜索"总开关是给对话 AI 用的；觅食只要填了 key 就自己会用
        if not self._has_any_key(ps):
            logger.info("[feiyu_kitchen] 没配任何搜索 key，觅食回落到模型")
            return []

        text = f"{query} {cat}"[:120]
        if prov == "deepseek":
            return await self._deepseek_search(ps, text)

        conf = _WEB_PROVIDERS.get(prov)
        if not conf:
            logger.info("[feiyu_kitchen] 不认识的搜索服务 %s，回落模型", prov)
            return []
        fn_name, extra = conf
        try:
            from astrbot.core.tools import web_search_tools as W
        except Exception:
            return []
        fn = getattr(W, fn_name, None)
        if fn is None:
            return []

        payload = dict(extra)
        payload["q" if prov in _Q_FIELD else "query"] = text
        try:
            results = await fn(ps, payload)
        except Exception as exc:
            logger.info("[feiyu_kitchen] 联网觅食没走通（%s），回落模型：%s", prov, exc)
            return []

        out = []
        for r in results or []:
            title = getattr(r, "title", "") or ""
            snippet = getattr(r, "snippet", "") or ""
            if title or snippet:
                out.append(f"{title}：{snippet}"[:300])
        return out

    async def _deepseek_search(self, ps: dict, query: str) -> list[str]:
        """DeepSeek 的搜索接口（api.deepseek.com/v1/tools/search）。

        它是另外买的一项服务，跟 deepseek-chat 那个对话模型不是一回事——
        对话模型自己不会上网，这里要的是单独的搜索 key。
        """
        keys = ps.get("websearch_deepseek_key") or []
        if isinstance(keys, str):
            keys = [keys]
        keys = [k for k in keys if isinstance(k, str) and k.strip()]
        if not keys:
            logger.info("[feiyu_kitchen] 没配 DeepSeek 搜索 key，觅食回落到模型")
            return []

        try:
            import aiohttp
        except Exception:
            return []

        payload = {"query": query, "count": 6, "need_content": False}
        for key in keys[:3]:
            try:
                timeout = aiohttp.ClientTimeout(total=45)
                async with aiohttp.ClientSession(trust_env=True) as session:
                    async with session.post(
                        DEEPSEEK_SEARCH_URL,
                        json=payload,
                        headers={
                            "Authorization": f"Bearer {key}",
                            "Content-Type": "application/json",
                        },
                        timeout=timeout,
                    ) as resp:
                        if resp.status != 200:
                            body = await resp.text()
                            logger.info(
                                "[feiyu_kitchen] DeepSeek 搜索 %s：%s",
                                resp.status,
                                body[:150],
                            )
                            continue
                        data = await resp.json()
            except Exception as exc:
                logger.info("[feiyu_kitchen] DeepSeek 搜索异常：%s", exc)
                continue

            out = []
            for item in data.get("results") or []:
                title = item.get("title") or ""
                snippet = item.get("summary") or item.get("snippet") or ""
                if title or snippet:
                    out.append(f"{title}：{snippet}"[:300])
            if out:
                return out
        return []

    # ---------------- llm 层 ----------------

    async def _extract_with_llm(
        self,
        material: str,
        cats: list[str],
        count: int,
        existing: set[str],
        avoid_names: list[str],
    ) -> list[dict]:
        prompt = self._prompt_from_web(material, cats, count, existing, avoid_names)
        text = await self._ask(
            prompt,
            "你负责把搜索结果整理成菜名清单。只输出 JSON，不要解释，不要寒暄。",
        )
        return self._parse(text, cats)

    async def _llm_items(
        self,
        cats: list[str],
        count: int,
        existing: set[str],
        avoid_names: list[str],
        umo: str | None,
    ) -> list[dict]:
        prompt = self._prompt(cats, count, existing, avoid_names)
        text = await self._ask(
            prompt,
            "你是中国人餐桌上的活菜单。只输出 JSON 数组，不要解释。",
            umo=umo,
        )
        return self._parse(text, cats)

    async def _ask(self, prompt: str, system_prompt: str, umo: str | None = None) -> str:
        try:
            provider = self.plugin.context.get_using_provider(umo)
        except Exception:
            provider = None
        if provider is None:
            try:
                provider = self.plugin.context.get_using_provider("")
            except Exception:
                provider = None
        if provider is None:
            return ""
        try:
            resp = await provider.text_chat(
                prompt=prompt, system_prompt=system_prompt
            )
        except Exception as exc:
            logger.warning("[feiyu_kitchen] 觅食调用模型失败：%s", exc)
            return ""
        return getattr(resp, "completion_text", "") or ""

    def _prompt(
        self,
        cats: list[str],
        count: int,
        existing: set[str],
        avoid_names: list[str],
    ) -> str:
        mood = random.choice(MOODS)
        lines = []
        for cat in cats:
            lines.append(f"- 「{cat}」：{CATEGORY_HINT.get(cat, cat)}")
        return (
            "列一批中国人日常吃得到的具体食物，只要菜名。\n"
            "分类与范围：\n" + "\n".join(lines) + "\n"
            f"这次要 {count} 条，口味场景偏「{mood}」，几类之间尽量均匀。\n"
            "硬性要求：\n"
            "1. 名字必须是真有的菜/食物，2-10 个字，不要括号、不要解释、不要“推荐”这种词；\n"
            "2. 每条给 0-3 个标签，只能从这几个里挑："
            "辣的、凉性的、会窜稀、高蛋白、油炸、甜口、发物、冰的；\n"
            f"3. 下面这些已经记过了，不要重复：{'、'.join(list(existing)[:60]) or '（暂无）'}\n"
            f"4. 这些是忌口，一条都不要出现：{'、'.join(avoid_names) or '（暂无）'}\n"
            '5. 输出严格 JSON 数组，元素形如 {"name":"白灼虾","category":"海鲜","tags":["高蛋白"]}\n'
            "只输出 JSON 本身，前后不要任何文字。"
        )

    def _prompt_from_web(
        self,
        material: str,
        cats: list[str],
        count: int,
        existing: set[str],
        avoid_names: list[str],
    ) -> str:
        return (
            "下面是刚从网上搜到的美食内容。请从中挑出真实存在的菜名/食物名，整理成清单。\n"
            f"分类只能取：{'、'.join(cats)}\n"
            f"要 {count} 条，宁缺毋滥；材料里没有像样的菜名就输出 []。\n"
            "要求：\n"
            "1. 只挑具体的菜名，不要店名、地名、“小吃推荐”这类泛词；\n"
            "2. 每条 0-3 个标签，只能从：辣的、凉性的、会窜稀、高蛋白、油炸、甜口、发物、冰的；\n"
            f"3. 不要这些：{'、'.join(list(existing)[:40]) or '（暂无）'}｜忌口：{'、'.join(avoid_names) or '（暂无）'}\n"
            '4. 输出严格 JSON：{"items":[{"name":"..","category":"..","tags":[".."]}]} 或 [ ... ]\n'
            "只输出 JSON。\n\n"
            "=== 搜索材料 ===\n" + material
        )

    # ---------------- seed 层 ----------------

    def _seed_items(self, cats: list[str], count: int, existing: set[str]) -> list[dict]:
        pool: list[dict] = []
        for cat in cats:
            for name, tags in SEED_POOL.get(cat, []):
                if name not in existing:
                    pool.append({"name": name, "category": cat, "tags": list(tags)})
        random.shuffle(pool)
        return pool[: count * 2]

    # ---------------- 解析 ----------------

    def _parse(self, text: str, cats: list[str]) -> list[dict]:
        if not text:
            return []
        data = self._loads(text)
        if isinstance(data, dict):
            data = data.get("items") or data.get("list") or data.get("data") or []
        if not isinstance(data, list):
            return []

        out: list[dict] = []
        seen: set[str] = set()
        for row in data:
            item = self._normalize(row, cats)
            if not item or item["name"] in seen:
                continue
            seen.add(item["name"])
            out.append(item)
        return out

    @staticmethod
    def _loads(text: str) -> Any:
        text = text.strip()
        block = _JSON_BLOCK.search(text)
        if block:
            text = block.group(1)
        for attempt in (text, text[text.find("[") : text.rfind("]") + 1] if "[" in text and "]" in text else ""):
            if not attempt:
                continue
            try:
                return json.loads(attempt)
            except Exception:
                continue
        # 再退一步：把 {"name": ...} 的对象一个个抠出来
        objs = re.findall(r"\{[^{}]*\}", text)
        parsed = []
        for o in objs:
            try:
                parsed.append(json.loads(o))
            except Exception:
                continue
        return parsed

    @staticmethod
    def _normalize(row: Any, cats: list[str]) -> dict | None:
        if isinstance(row, str):
            row = {"name": row}
        if not isinstance(row, dict):
            return None
        name = _NAME_CLEAN.sub("", str(row.get("name") or row.get("dish") or ""))
        if not _name_ok(name):
            return None
        cat = str(row.get("category") or "").strip()
        if cat not in cats:
            cat = cats[0] if cats else "主食"
        tags = row.get("tags") or []
        if isinstance(tags, str):
            tags = re.split(r"[,，、/\s]+", tags)
        clean_tags = [t for t in (str(x).strip() for x in tags) if t in TAG_WHITELIST][:3]
        note = str(row.get("note") or "").strip()[:60]
        return {"name": name[:16], "category": cat, "tags": clean_tags, "note": note}

    # ---------- 让她自己想：旅行美食 / 下厨计划 ----------
    @staticmethod
    def _json_obj(text: str) -> dict | None:
        raw = str(text or "").strip()
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except Exception:
            data = None
        if isinstance(data, dict):
            return data
        for m in re.finditer(r"\{[\s\S]*?\}", raw):
            try:
                data = json.loads(m.group(0))
            except Exception:
                continue
            if isinstance(data, dict):
                return data
        return None

    async def dream_travel(self, city: str = "", umo: str | None = None, context: str = "") -> dict | None:
        """自己编一条旅行美食心愿：去哪、必吃什么、为什么想去。

        context 是调用方塞进来的「她记得的事 + 最近聊的 + 口味本」。
        有料就优先从里面蒸馏，一条线索都对不上才凭空想。
        """
        try:
            known = [str(t.get("place") or "").strip() for t in self.plugin.store.data.get("travel", [])]
        except Exception:
            known = []
        known = [p for p in known if p]
        head = ("已经记下的地方别再来一遍：%s。\n" % "、".join(known[:20])) if known else ""
        where = ("这次就去「%s」。\n" % city) if city else ""
        context_block = ""
        if context:
            context_block = (
                "下面是她记得的事、最近聊过的、还有她爱吃的东西：\n"
                f"{context.strip()[:1200]}\n"
                "先在这堆东西里找线索——她提过想去哪、惦记过哪口吃的、在哪儿吃过什么。"
                "能对上就用对得上的那个；一条线索都找不到，再按她的口味自己挑一个。\n\n"
            )
        prompt = (
            "你在琢磨出去玩的时候要吃什么。\n"
            f"{context_block}"
            f"{where}{head}"
            "给我一个目的地（城市，或者某个具体的市场、小吃街、老店都行），"
            "和它最该吃的 1-3 样东西，再写一句为什么想去——像自己念叨，不要广告腔。"
            "如果你是照着上面某条线索来的，note 要能听出是对着它说的。"
            "只输出 JSON，不要解释，不要代码块："
            '{"place":"潮汕","must_eat":["牛肉火锅","粿条"],"note":"你上次说想吃现切的那种"}'
            " place 2-16 个字，must_eat 每项 2-12 个字，note 不超过 40 个字。"
        )
        raw = await self._ask(prompt, "你只输出一行 JSON，不寒暄、不加代码块。", umo)
        row = self._json_obj(raw)
        if not row:
            return None
        place = str(row.get("place") or "").strip()[:16]
        if len(place) < 2:
            return None
        eats = row.get("must_eat") or []
        if isinstance(eats, str):
            eats = re.split(r"[,，、/\s]+", eats)
        eats = [str(x).strip()[:12] for x in eats if str(x).strip()]
        if not eats:
            return None
        return {
            "place": place,
            "must_eat": eats[:4],
            "note": str(row.get("note") or "").strip()[:60],
        }

    async def draft_cook(self, dish: str = "", umo: str | None = None, context: str = "") -> dict | None:
        """自己写一份下厨计划：菜名、食材单、步骤。

        context 同上：有记忆和聊天就顺着来，没有就自己挑一道。
        """
        if dish:
            lead = "想自己做「%s」。\n" % dish
            hint = ""
        else:
            try:
                pool = [str(f.get("name") or "").strip() for f in self.plugin.store.data.get("foods", [])]
            except Exception:
                pool = []
            pool = [p for p in pool if p][:30]
            lead = "想自己下厨做点什么。\n"
            hint = ("食物池里有：%s，可以从中挑一道，也可以自己另想。\n" % "、".join(pool)) if pool else ""
        context_block = ""
        if context:
            context_block = (
                "下面是她记得的事、最近聊过的、还有她爱吃的东西：\n"
                f"{context.strip()[:1200]}\n"
                "要做的这道菜最好是从这里来的——她提过想学的、惦记的、或者爱吃到想自己做一遍的。"
                "实在对不上，再按她口味挑一道。\n\n"
            )
        prompt = (
            "你在给自己排下厨计划。\n"
            f"{context_block}"
            f"{lead}{hint}"
            "给一道家里能做的菜，写清楚要买什么、怎么做——步骤要短、能照着做，"
            "最后写一句给自己打气的话。只输出 JSON，不要解释，不要代码块："
            '{"dish":"番茄炒蛋","ingredients":["番茄 2 个","鸡蛋 3 个","盐"],'
            '"steps":["番茄切块","鸡蛋打散","先炒蛋盛出","炒番茄出汁","倒回鸡蛋拌两下"],'
            '"note":"第一次做也能成"}'
            " ingredients 3-10 项，每项不超过 20 字；steps 3-8 步，每步不超过 40 字。"
        )
        raw = await self._ask(prompt, "你只输出一行 JSON，不寒暄、不加代码块。", umo)
        row = self._json_obj(raw)
        if not row:
            return None
        name = str(row.get("dish") or row.get("name") or "").strip()[:16]
        if len(name) < 2:
            return None
        ings = row.get("ingredients") or []
        if isinstance(ings, str):
            ings = re.split(r"[,，、/\n]+", ings)
        ings = [str(x).strip()[:20] for x in ings if str(x).strip()][:10]
        steps = row.get("steps") or []
        if isinstance(steps, str):
            steps = re.split(r"[\n；;]+", steps)
        steps = [str(x).strip()[:40] for x in steps if str(x).strip()][:8]
        if not ings:
            return None
        return {
            "dish": name,
            "ingredients": ings,
            "steps": steps,
            "note": str(row.get("note") or "").strip()[:60],
        }
