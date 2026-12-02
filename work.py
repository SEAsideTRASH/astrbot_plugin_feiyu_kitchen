"""打工：她自己出门挣点饭钱。

钱是她的，不是群友的——所以别跟签到、商店那些群聊经济插件混。
工资按活儿的辛苦程度给，偶尔碰上倒霉事（白干、被扣钱），也偶尔碰上好事（老板多给）。
"""

from __future__ import annotations

import random

# (名字, 一句现场感, 基准工资)
JOBS: list[tuple[str, str, int]] = [
    ("帮便利店理货", "把饮料按颜色排整齐，尾巴尖差点把一排汽水扫下来", 12),
    ("在奶茶店门口发传单", "站了一下午，一沓传单发到只剩两张", 10),
    ("搬啤酒箱", "五箱啤酒搬上三楼，腰快断了", 18),
    ("后厨洗碗", "洗到手指头起皱，袖口全是泡沫", 14),
    ("跑腿送外卖", "两单跑出五条街，脑门上一层汗", 20),
    ("给小孩补数学", "讲了两小时分数，嗓子哑了", 25),
    ("超市试吃台", "站了半天，自己先吃撑了", 9),
    ("快递点打包", "胶带缠了一百多个箱子，手上黏糊糊的", 13),
    ("摇奶茶", "学着封杯，摇到手腕发酸", 15),
    ("图书馆整理书架", "按索书号把书塞回去，塞到一半睡着了", 11),
    ("宠物店给金毛洗澡", "被甩了一身水，头发湿透了", 16),
    ("菜市场鱼摊帮工", "帮忙刮鳞，指甲缝里全是腥味", 13),
    ("街上发问卷", "问了三十个人，二十个摆摆手走开", 8),
    ("搬家公司扛沙发", "那张沙发比我还沉", 22),
    ("夜市炸串摊帮忙", "油烟熏得睁不开眼，手套上全是油", 19),
    ("咖啡店打杂", "打奶泡打到手腕酸，还洒了一杯", 14),
    ("打扫教室", "扫出半袋粉笔头和三支断笔", 7),
    ("仓库点数", "数到第四百箱的时候开始怀疑人生", 12),
    ("花店包花", "包了二十几束，手指被刺扎了三下", 13),
    ("车站给人指路", "站了三小时，回答了六十遍「厕所在哪」", 9),
]

# 碰上就是白忙一场或倒贴
FLOP_REASONS: list[tuple[str, str]] = [
    ("今天人少，老板说工资减半", "half"),
    ("干完才发现是熟人，人家说下回再给", "zero"),
    ("不小心打碎了一摞盘子，从工资里扣", "fine"),
    ("干到一半店里停电，提前收工", "half"),
    ("活儿干完了，对方说「你不是来帮忙的吗」", "zero"),
]

# 偶尔碰上好事
LUCKY_REASONS: list[tuple[str, str]] = [
    ("老板看她干得利索，多塞了两张", "bonus"),
    ("客人给了小费", "bonus"),
    ("正好赶上店里搞活动，发了奖金", "bonus"),
]

# 打工结束的播报尾巴
OUTRO = [
    "（甩了甩发酸的胳膊）",
    "（尾巴垂下来，累得不想动）",
    "（把湿掉的手在围裙上蹭了蹭）",
    "（瘫在椅子上）",
    "（摸了摸口袋，钱还在）",
]


def roll_job(flop_rate: float = 0.15, lucky_rate: float = 0.12) -> dict:
    """抽一件活。返回 {title, desc, pay, kind, note}。

    kind: normal / half / zero / fine / bonus
    """
    title, desc, base = random.choice(JOBS)
    pay = int(round(base * random.uniform(0.85, 1.2)))
    kind = "normal"
    note = ""

    dice = random.random()
    if dice < flop_rate:
        note, kind = random.choice(FLOP_REASONS)
        if kind == "half":
            pay = max(1, pay // 2)
        elif kind == "zero":
            pay = 0
        elif kind == "fine":
            pay = -max(2, pay // 3)
    elif dice > 1.0 - lucky_rate:
        note, kind = random.choice(LUCKY_REASONS)
        pay = int(round(pay * 1.6))

    return {
        "title": title,
        "desc": desc,
        "pay": pay,
        "kind": kind,
        "note": note,
        "outro": random.choice(OUTRO),
    }


def describe(job: dict) -> str:
    """把一次打工结果说成一句话。"""
    title = job.get("title") or "打了份零工"
    desc = job.get("desc") or ""
    pay = int(job.get("pay") or 0)
    note = job.get("note") or ""
    outro = job.get("outro") or ""

    if pay > 0:
        money = f"挣了 {pay} 块"
        if job.get("kind") == "bonus":
            money = f"挣了 {pay} 块，还多拿了点"
    elif pay == 0:
        money = "一分没捞着"
    else:
        money = f"倒贴了 {-pay} 块"

    tail = f"，{note}" if note else ""
    return f"{outro}{title}：{desc}{tail}。{money}。"
