# -*- coding: utf-8 -*-
"""「排班速查」与 .ics 日历导出回归测试。

校验：
  1. 成员未来值日日期与值日表导出使用同一套轮换结果
  2. get_member_schedule 的边界与返回结构
  3. RFC 5545 文本转义 / 75 字节折行（不切断汉字）
  4. .ics 的 VEVENT、UID 稳定性、DTEND 排他日期、CRLF
  5. export_member_calendar 的文件名、数量与失败分支

运行方式（无需 CW2 环境）：
    python tests/test_member_schedule.py
"""

import importlib.util
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

_spec = importlib.util.spec_from_file_location(
    "_rot", ROOT / "tests" / "test_rotation.py"
)
_rot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rot)  # 顺带装好 SDK/QtCore 桩并导入 main

m = _rot.m
Plugin = m.Plugin

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
    else:
        FAIL += 1
        print(f"[FAIL] {name}: got={got!r} want={want!r}")


def ok(name, cond):
    check(name, bool(cond), True)


def build_plugin(holidays=None, groups=("甲组", "乙组"), members=None):
    p = object.__new__(Plugin)
    p._groups = m.Plugin._parse_groups([
        {
            "name": g,
            "members": members or [
                {"name": f"{g}-甲", "task": "扫地"},
                {"name": f"{g}-乙", "task": "擦黑板"},
            ],
        }
        for g in groups
    ])
    p._holidays = m.Plugin._parse_holidays(holidays or [])
    p._holidays_fp = None
    p._holiday_idx = None
    p._merge_pairs = []
    p._merge_valid = None
    p._merge_index = None
    p._merge_ends = None
    p._start_date = "2026-03-02"
    p._start_day = m.Plugin._parse_date(p, "2026-03-02")
    p._rotation_mode = m.MODE_DAILY
    p._weekend_mode = "merge"
    p._slot_days = 1
    p._manual_offset = 0
    return p


def test_schedule_days():
    p = build_plugin()
    today = date.today()
    days = p._member_schedule_days("甲组-甲", 3)
    rows = p._build_schedule_rows(today, 3)
    check("天数 = 该组排班行数", len(days),
          len([r for r in rows if r["group"] == "甲组"]))
    check("inDays 与行下标一致", [d["inDays"] for d in days],
          [i for i, r in enumerate(rows) if r["group"] == "甲组"])
    check("首日 ISO 与 inDays 对齐", days[0]["date"],
          (today + timedelta(days=days[0]["inDays"])).isoformat())
    check("任务取常驻任务", {d["task"] for d in days}, {"扫地"})
    check("组名", {d["group"] for d in days}, {"甲组"})
    check("成员行文本", days[0]["members"], "甲组-甲（扫地）、甲组-乙（擦黑板）")
    check("星期与日期一致", days[0]["weekday"],
          p.WEEKDAY_CN[date.fromisoformat(days[0]["date"]).weekday()])
    check("不存在的人", p._member_schedule_days("查无此人", 3), [])
    check("空姓名", p._member_schedule_days("", 3), [])

    empty = object.__new__(Plugin)
    empty._groups = []
    check("无分组", empty._member_schedule_days("甲组-甲", 3), [])

    # 手动换组偏移也会同步体现在速查里
    p._manual_offset = 1
    shifted = p._member_schedule_days("甲组-甲", 3)
    shifted_rows = p._build_schedule_rows(today, 3)
    check("换组偏移：组与行一致", [d["inDays"] for d in shifted],
          [i for i, r in enumerate(shifted_rows) if r["group"] == "甲组"])
    p._manual_offset = 0

    # 步长 > 1 时同一组连续值日 N 天
    p._slot_days = 2
    stepped = p._member_schedule_days("甲组-甲", 3)
    stepped_rows = p._build_schedule_rows(today, 3)
    check("步长 2：天数与值日表一致", [d["inDays"] for d in stepped],
          [i for i, r in enumerate(stepped_rows) if r["group"] == "甲组"])
    p._slot_days = 1


def test_note_consistency():
    today = date.today()
    holidays = [{
        "start": (today + timedelta(days=1)).isoformat(),
        "end": (today + timedelta(days=1)).isoformat(),
        "name": "运动会",
    }]
    p = build_plugin(holidays=holidays)
    rows = p._build_schedule_rows(today, 2)
    days = p._member_schedule_days("甲组-甲", 2)
    by_date = {r["date"]: r["note"] for r in rows}
    check("备注与值日表一致", all(d["note"] == by_date[d["date"]] for d in days), True)
    holiday_note = by_date[(today + timedelta(days=1)).isoformat()]
    check("假期备注", holiday_note, "假期：运动会")
    check("独立备注函数", p._schedule_note(today, "2026-12-31"),
          (f"{p._schedule_note(today)} · 与 2026-12-31 合并计 1 档"
           if p._schedule_note(today) else "与 2026-12-31 合并计 1 档"))


def test_get_member_schedule():
    p = build_plugin()
    r = p.get_member_schedule("甲组-甲", 4)
    check("ok", r["ok"], True)
    check("total 与 days 一致", r["total"], len(r["days"]))
    check("next 为首个日期", r["next"], r["days"][0]["date"])
    check("weeks", r["weeks"], 4)
    check("name 去空格", p.get_member_schedule("  甲组-甲  ", 4)["name"], "甲组-甲")

    miss = p.get_member_schedule("查无此人", 4)
    check("不存在的人 ok=False", miss["ok"], False)
    check("不存在的人结构完整", sorted(miss),
          ["days", "msg", "name", "next", "ok", "total", "weeks"])
    ok("不存在的人有提示", "没有" in miss["msg"])

    check("空姓名", p.get_member_schedule("", 4)["msg"], "请先选择成员")
    check("周数越界被夹到上限", p.get_member_schedule("甲组-甲", 999)["weeks"],
          p.SCHEDULE_MAX_WEEKS)
    check("周数非法回落到 4", p.get_member_schedule("甲组-甲", "abc")["weeks"], 4)
    check("周数下限", p.get_member_schedule("甲组-甲", -3)["weeks"], 1)

    empty = object.__new__(Plugin)
    empty._groups = []
    check("无分组提示", empty.get_member_schedule("甲组-甲", 4)["msg"], "请先创建值日小组")


def test_ics_escape_fold():
    esc = Plugin._ics_escape
    check("反斜杠", esc("a\\b"), "a\\\\b")
    check("分号逗号", esc("a;b,c"), "a\\;b\\,c")
    check("CRLF / 换行", esc("a\r\nb\rc"), "a\\nb\\nc")
    check("None", esc(None), "")

    folded = Plugin._ics_fold("SUMMARY:" + "值日" * 60)
    ok("长行被折行", len(folded) > 1)
    ok("每行 ≤75 字节", all(len(x.encode("utf-8")) <= 75 for x in folded))
    ok("续行以空格开头", all(x.startswith(" ") for x in folded[1:]))
    ok("折行可逆", "".join(x.lstrip(" ") if i else x for i, x in enumerate(folded))
       == "SUMMARY:" + "值日" * 60)
    check("短行不折", Plugin._ics_fold("BEGIN:VCALENDAR"), ["BEGIN:VCALENDAR"])
    check("空行", Plugin._ics_fold(""), [""])


def test_ics_file():
    p = build_plugin()
    days = p._member_schedule_days("甲组-甲", 2)
    out = Path(tempfile.gettempdir()) / "值日日历_regression.ics"
    p._write_schedule_ics(out, days, "甲组-甲", date.today(), 2)
    raw = out.read_bytes()
    text = raw.decode("utf-8")
    ok("CRLF 行尾", b"\n" in raw and raw.replace(b"\r\n", b"").find(b"\n") == -1)
    check("日历开头", text.startswith("BEGIN:VCALENDAR\r\n"), True)
    check("日历结尾", text.endswith("END:VCALENDAR\r\n"), True)
    check("VEVENT 数", text.count("BEGIN:VEVENT"), len(days))
    check("DTSTART 数", len(re.findall(r"^DTSTART;VALUE=DATE:\d{8}\r?$", text, re.M)), len(days))
    check("VEVENT 结束数", text.count("END:VEVENT"), len(days))
    uids = re.findall(r"^UID:([^\r\n]+)\r?$", text, re.M)
    check("UID 唯一", len(set(uids)), len(days))
    check("UID 域名", all(u.endswith("@com.studentondutyshow.com") for u in uids), True)
    ok("SUMMARY 含姓名与组", "SUMMARY:值日 · 甲组-甲（甲组）" in text)
    ok("DESCRIPTION 含任务", "任务：扫地" in text)
    ok("DESCRIPTION 换行转义", "\\n小组：甲组" in text)
    for item in days:
        compact = item["date"].replace("-", "")
        end = (date.fromisoformat(item["date"]) + timedelta(days=1)).strftime("%Y%m%d")
        ok(f"DTEND 排他 {item['date']}", f"DTEND;VALUE=DATE:{end}" in text)
        ok(f"DTSTART {item['date']}", f"DTSTART;VALUE=DATE:{compact}" in text)

    # 同一段排班重复导出 → UID 不变（日历软件更新而非重复添加）
    p._write_schedule_ics(out, days, "甲组-甲", date.today(), 2)
    check("UID 稳定", re.findall(r"^UID:([^\r\n]+)\r?$", out.read_text(encoding="utf-8"), re.M), uids)

    # 备注含逗号/分号时也要转义
    weird = [dict(days[0], note="周末, 与 X;Y 合并")]
    p._write_schedule_ics(out, weird, "甲组-甲", date.today(), 2)
    check("备注转义",
          "备注：周末\\, 与 X\\;Y 合并" in out.read_text(encoding="utf-8"), True)


def test_export_calendar():
    p = build_plugin()
    with tempfile.TemporaryDirectory() as tmp:
        r = p.export_member_calendar("甲组-甲", 3, tmp)
        check("导出成功", r["ok"], True)
        files = list(Path(tmp).glob("*.ics"))
        check("生成一个 ics", len(files), 1)
        ok("文件名含姓名", "甲组-甲" in files[0].name)
        ok("文件名含周数", "3周.ics" in files[0].name)
        check("count 与事件数一致", r["count"],
              files[0].read_text(encoding="utf-8").count("BEGIN:VEVENT"))
        ok("消息含路径", str(Path(tmp)) in r["msg"])

        check("无安排失败", p.export_member_calendar("查无此人", 3, tmp)["ok"], False)
        check("空姓名失败", p.export_member_calendar("", 3, tmp)["msg"], "请先选择成员")

        # 非法文件名字符清洗，且不会写到目录外
        clean = p.export_member_calendar("../甲:组*甲", 1, tmp)
        check("含非法字符的姓名不存在于成员表", clean["ok"], False)

    # 路径清洗用例：把成员名改成含非法字符后导出
    p2 = build_plugin(members=[
        {"name": "甲/乙:丙", "task": "扫地"},
        {"name": "甲组-乙", "task": "擦黑板"},
    ])
    with tempfile.TemporaryDirectory() as tmp:
        r = p2.export_member_calendar("甲/乙:丙", 1, tmp)
        check("非法字符也能导出", r["ok"], True)
        files = list(Path(tmp).glob("*.ics"))
        check("目录内仅一个文件", len(files), 1)
        ok("文件名已清洗", "/" not in files[0].name and ":" not in files[0].name)
        check("未写到目录外", files[0].parent, Path(tmp))


def main():
    test_schedule_days()
    test_note_consistency()
    test_get_member_schedule()
    test_ics_escape_fold()
    test_ics_file()
    test_export_calendar()
    print(f"\n排班速查/日历导出：{PASS} 通过，{FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
