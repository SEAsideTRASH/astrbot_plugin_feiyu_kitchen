"""工资卡：只读对接排班工坊（astrbot_plugin_shift_board）。

边界（宁定的 B 方案）：
- 排班、打卡、罚款、扣款、发薪，全归 shift_board 管，这边一个字都不改它的表；
- 这边只做两件事：读它算出来的数，把「今天挣了多少」折进饭桌钱包。

唯一的写动作是 ``ensure_worker``：给她建一张员工档案（月薪 8000），
只在该档案不存在时插一行，跑一百次和跑一次结果一样。
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

WORKER_KEY = "feiyu_kitchen:self"
WORKER_NICK = "大肥鱼"

# 建档案时的默认班次：双休、朝九晚六、中间歇一小时
_OPEN_ROW = (8, "09:00", "18:00", 60)


def default_db_path() -> Path:
    """shift_board 的库默认落点（相对 AstrBot 的 data/plugin_data）。"""
    return (
        Path(__file__).resolve().parents[2]
        / "plugin_data"
        / "astrbot_plugin_shift_board"
        / "shift_board.db"
    )


def _shift_board_dir() -> Path:
    """排班工坊的插件目录（跟饭桌同在 data/plugins 下）。"""
    return Path(__file__).resolve().parents[1] / "astrbot_plugin_shift_board"


def _schema_sql() -> str:
    """从排班工坊自己的 store.py 里抠出建表语句——用它定的结构，不另发明一套。"""
    src = _shift_board_dir() / "store.py"
    if not src.exists():
        return ""
    try:
        text = src.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return ""
    m = re.search(r'SCHEMA\s*=\s*"""(.*?)"""', text, re.S)
    return m.group(1) if m else ""


def bootstrap(db_path: Path | None = None) -> dict:
    """库不在就先照着排班工坊的定义建一个，然后给她建档。幂等。"""
    db_path = db_path or default_db_path()
    out = {"created": False, "seeded": False, "reason": ""}
    if not db_path.exists():
        schema = _schema_sql()
        if not schema:
            out["reason"] = "找不到排班工坊的建表语句"
            return out
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                con.executescript(schema)
                con.commit()
            finally:
                con.close()
            out["created"] = True
        except Exception as exc:  # noqa: BLE001
            out["reason"] = f"建库失败：{exc}"
            return out
    out["seeded"] = ensure_worker(db_path)
    return out


def _ro(path: Path) -> sqlite3.Connection:
    uri = "file:" + quote(str(path).replace("\\", "/"), safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=3.0)
    con.row_factory = sqlite3.Row
    return con


def _tables(con: sqlite3.Connection) -> set[str]:
    rows = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(r[0]) for r in rows}


def _weekdays(year: int, month: int) -> int:
    """当月周一到周五的天数——没有排班表时的兜底分母。"""
    days = calendar.monthrange(year, month)[1]
    return sum(
        1
        for d in range(1, days + 1)
        if calendar.weekday(year, month, d) < 5
    )


def _hhmm_minutes(text: str) -> int:
    try:
        h, m = str(text).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return 0


def _shift_minutes(start: str, end: str, brk: int) -> int:
    a, b = _hhmm_minutes(start), _hhmm_minutes(end)
    if b <= a:
        b += 24 * 60
    return max(0, b - a - max(0, brk))


def ensure_worker(
    db_path: Path,
    *,
    worker_key: str = WORKER_KEY,
    nickname: str = WORKER_NICK,
    monthly_salary: float = 8000.0,
    umo: str = "",
) -> bool:
    """给她建员工档案。已经有了就返回 False，绝不动别人的档。"""
    if not db_path.exists():
        return False
    con = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        if "profiles" not in _tables(con):
            return False
        hit = con.execute(
            "SELECT 1 FROM profiles WHERE user_key = ?", (worker_key,)
        ).fetchone()
        if hit:
            return False
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rest_mode, start, end, brk = _OPEN_ROW
        con.execute(
            "INSERT INTO profiles ("
            " user_key, nickname, rest_mode, shift_start, shift_end, break_minutes,"
            " prefer_weekend, pay_mode, monthly_salary, umo, created_at, updated_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                worker_key,
                nickname,
                rest_mode,
                start,
                end,
                brk,
                1,
                "monthly",
                float(monthly_salary),
                umo,
                now,
                now,
            ),
        )
        con.commit()
        return True
    finally:
        con.close()


def read_card(
    db_path: Path,
    *,
    worker_key: str = WORKER_KEY,
    now: datetime | None = None,
    rate: float = 1.0,
) -> dict:
    """读一张工资卡。没装 / 没档案 / 库坏了都返回 enabled=False，不抛。"""
    now = now or datetime.now()
    month = f"{now:%Y-%m}"
    day = f"{now:%Y-%m-%d}"
    blank = {
        "enabled": False,
        "reason": "",
        "worker": {},
        "month": month,
        "today": {},
        "month_stats": {},
        "as_of": now.strftime("%Y-%m-%d %H:%M"),
    }
    if not db_path.exists():
        blank["reason"] = "还没装排班工坊"
        return blank

    try:
        con = _ro(db_path)
    except Exception as exc:  # noqa: BLE001
        blank["reason"] = f"库打不开：{exc}"
        return blank

    try:
        tables = _tables(con)
        if "profiles" not in tables:
            blank["reason"] = "排班工坊的库还是空的"
            return blank

        row = con.execute(
            "SELECT user_key, nickname, pay_mode, monthly_salary, shift_start,"
            " shift_end, break_minutes FROM profiles WHERE user_key = ?",
            (worker_key,),
        ).fetchone()
        if not row:
            blank["reason"] = "还没给她建员工档案"
            return blank

        salary = float(row["monthly_salary"] or 0)
        start = str(row["shift_start"] or "09:00")
        end = str(row["shift_end"] or "18:00")
        brk = int(row["break_minutes"] or 0)
        planned_default = _shift_minutes(start, end, brk)

        # 合同工作日：有排班表就用它，没有就按周一到周五数
        contract = 0
        slot = None
        if "schedules" in tables:
            contract = int(
                con.execute(
                    "SELECT COUNT(*) AS n FROM schedules"
                    " WHERE user_key = ? AND month = ? AND kind = 'work'",
                    (worker_key, month),
                ).fetchone()["n"]
            )
            slot = con.execute(
                "SELECT kind, start, end, planned_minutes FROM schedules"
                " WHERE user_key = ? AND day = ?",
                (worker_key, day),
            ).fetchone()
        if contract <= 0:
            contract = _weekdays(now.year, now.month)

        daily = (salary / contract) if contract else 0.0
        daily *= max(0.0, float(rate or 1.0))

        # 今天的活
        kind = str(slot["kind"]) if slot else ("work" if now.weekday() < 5 else "rest")
        planned = int(slot["planned_minutes"] or 0) if slot else 0
        if planned <= 0:
            planned = planned_default if kind == "work" else 0
        punched = 0
        worked_days = 0
        if "punches" in tables:
            punched = int(
                con.execute(
                    "SELECT COALESCE(SUM(minutes), 0) AS n FROM punches"
                    " WHERE user_key = ? AND day = ?",
                    (worker_key, day),
                ).fetchone()["n"]
            )
            worked_days = int(
                con.execute(
                    "SELECT COUNT(DISTINCT day) AS n FROM punches"
                    " WHERE user_key = ? AND day LIKE ? AND minutes > 0",
                    (worker_key, f"{month}-%"),
                ).fetchone()["n"]
            )

        progress = min(1.0, punched / planned) if planned > 0 else 0.0
        earned_today = round(daily * progress, 2)

        fines = 0.0
        deductions = 0.0
        if "fines" in tables:
            fines = float(
                con.execute(
                    "SELECT COALESCE(SUM(amount), 0) AS n FROM fines"
                    " WHERE user_key = ? AND month = ?",
                    (worker_key, month),
                ).fetchone()["n"]
            )
        if "deductions" in tables:
            deductions = float(
                con.execute(
                    "SELECT COALESCE(SUM(amount), 0) AS n FROM deductions"
                    " WHERE user_key = ? AND (month = ? OR repeat_monthly = 1)",
                    (worker_key, month),
                ).fetchone()["n"]
            )

        gross = round(daily * worked_days, 2)
        net = round(gross - fines - deductions, 2)

        return {
            "enabled": True,
            "reason": "",
            "worker": {
                "key": str(row["user_key"]),
                "nickname": str(row["nickname"] or WORKER_NICK),
                "pay_mode": str(row["pay_mode"] or "monthly"),
                "monthly_salary": round(salary, 2),
                "shift": f"{start}-{end}",
            },
            "month": month,
            "contract_days": contract,
            "daily": round(daily, 2),
            "today": {
                "day": day,
                "kind": kind,
                "planned_minutes": planned,
                "punched_minutes": punched,
                "progress": round(progress, 3),
                "earned": earned_today,
            },
            "month_stats": {
                "worked_days": worked_days,
                "gross": gross,
                "fines": round(fines, 2),
                "deductions": round(deductions, 2),
                "net": net,
            },
            "as_of": now.strftime("%Y-%m-%d %H:%M"),
        }
    except Exception as exc:  # noqa: BLE001
        blank["reason"] = f"读库出错：{exc}"
        return blank
    finally:
        con.close()


def card_line(card: dict) -> str:
    """一句话版本，给聊天用。"""
    if not card or not card.get("enabled"):
        return card.get("reason") or "工资卡还没通"
    t = card.get("today") or {}
    m = card.get("month_stats") or {}
    head = f"今天{'上了班' if t.get('kind') == 'work' else '休息'}"
    if t.get("kind") == "work":
        head += f"，打卡 {t.get('punched_minutes', 0)} 分钟，折 {t.get('earned', 0)} 块"
    return (
        f"{head}；这个月出勤 {m.get('worked_days', 0)} 天，"
        f"折算 {m.get('gross', 0)} 块，到手约 {m.get('net', 0)} 块。"
    )
