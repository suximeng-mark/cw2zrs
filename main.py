from __future__ import annotations

import json
import os
import re
import threading
import uuid
from bisect import bisect_right
from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ClassWidgets.SDK import ConfigBaseModel, CW2Plugin, PluginAPI

from _cw2zrs_datastore import DataStore
from PySide6.QtCore import QTimer, Signal, Slot

try:  # CW2 运行环境自带 loguru；缺省时退回标准库 logger，避免插件直接崩溃
    from loguru import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger("duty_show")

MODE_WEEKLY = "weekly"
MODE_DAILY = "daily"
MODE_WORKDAY = "workday"
VALID_MODES = (MODE_WEEKLY, MODE_DAILY, MODE_WORKDAY)

STATUS_NORMAL = "normal"
STATUS_ABSENT = "absent"

HISTORY_LIMIT = 400
HISTORY_FLUSH_DELAY_MS = 1500
# 插件私有配置（分组/假期/轮换/显示/提醒）落盘防抖：快速连续修改时合并写
CONFIG_FLUSH_DELAY_MS = 400
SLOTS_CACHE_LIMIT = 256

# 成员排列方式：inline=全部合并一行 / task=按岗位分行 / person=每人一行
LAYOUT_INLINE = "inline"
LAYOUT_TASK = "task"
LAYOUT_PERSON = "person"
VALID_LAYOUTS = (LAYOUT_INLINE, LAYOUT_TASK, LAYOUT_PERSON)

FONT_MIN = 9
FONT_MAX = 28

DEFAULT_START_DATE = "2025-09-01"
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# 每日值日提醒：轮询间隔与默认时间（HH:MM）
REMINDER_POLL_MS = 20_000
REMINDER_DEFAULT_TIME = "07:30"
REMINDER_DURATION_MS = 8000
REMINDER_PUSH_LEVEL = 1  # NotificationLevel.ANNOUNCEMENT（避免旧版无枚举导入）
REMINDER_TIME_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
# 设定分钟后的宽限窗口（分钟）：轮询若因挂起/休眠/阻塞错过设定分钟，
# 仍在窗口内则补推；窗口外（如下午才启动）视为过期，不再打扰
REMINDER_GRACE_MIN = 10

# 姓名与任务的配对样式：paren=姓名（任务）/ dot=姓名·任务 /
# columns=两列对齐 / taskfirst=任务：姓名
PAIR_PAREN = "paren"
PAIR_DOT = "dot"
PAIR_COLUMNS = "columns"
PAIR_TASKFIRST = "taskfirst"
VALID_PAIR_STYLES = (PAIR_PAREN, PAIR_DOT, PAIR_COLUMNS, PAIR_TASKFIRST)

# 显示/提醒设置默认值（随私有配置一起存放在 data/config.json，不进核心 configs.json）
DEFAULT_SETTINGS: Dict[str, Any] = {
    "font_group": 12,               # 组名胶囊（底部按钮跟随）
    "font_meta": 12,                # 次数 / 假期 / 已调换徽标
    "font_name": 14,                # 成员姓名
    "font_task": 14,                # 任务
    "show_group": True,             # 组名显示
    "show_name": True,              # 姓名显示
    "show_task": True,              # 职责显示
    "show_meta": True,              # 次数（第N周/轮/天）显示
    "member_layout": LAYOUT_TASK,   # 普通模式成员排列方式
    "pair_style": PAIR_PAREN,       # 姓名与任务的一一对应样式
    "show_tomorrow": False,         # 部件中显示明日值日预告
    "reminder_enabled": False,      # 每日值日提醒开关
    "reminder_time": REMINDER_DEFAULT_TIME,
    "reminder_skip_holiday": True,  # 假期不提醒
    "update_auto": False,           # 插件启动时自动检查一次更新（默认关闭，避免每次启动都联网）
    "update_source": "",            # 备用更新地址；留空 = 用内置的 GitHub Releases
}

# 备用更新服务：官方插件广场（plaza.cw.rinlit.cn）不可用时的兜底检查源。
# 逐个尝试，第一个能读出版本号的即采用；用户填的地址排在最前。
# Gitee 镜像的地址填进设置页的「备用更新地址」即可自动参与尝试。
BUILTIN_UPDATE_SOURCES = (
    "https://api.github.com/repos/suximeng-mark/cw2zrs/releases/latest",
)
UPDATE_TIMEOUT_SEC = 8
UPDATE_CHECK_DELAY_MS = 1500  # 进设置页后延迟多久自动检查（避开页面加载高峰）

# 工作日轮换的周末处理方式：
# merge=周六日整体计 1 档（默认） / skip=周末不轮换 / each=周六日逐日计档
WEEKEND_MERGE = "merge"
WEEKEND_SKIP = "skip"
WEEKEND_EACH = "each"
VALID_WEEKEND_MODES = (WEEKEND_MERGE, WEEKEND_SKIP, WEEKEND_EACH)

# 轮换步长（每档单位数）：多少个轮换单位算作「一次值日」
# 1=每单位换一次（默认）；2=同一组连续值日 2 天/2 周后再换（两天算一次值日）
# 单位随轮换周期变化：每日/工作日轮换=天，每周轮换=周
DEFAULT_SLOT_DAYS = 1
SLOT_DAYS_MIN = 1
SLOT_DAYS_MAX = 12
# 注：设置页下拉的可选档位由 QML 的 slotDaysLabels() 提供，后端只做上下限校验

# 临时合并：把指定的两个日期绑定为一对，这两天合计 1 档（2 天算 1 个轮换日）。
# 与常驻的 slot_days 区别在于它是**按日期的临时调整**，用完取消即可，不影响长期规则；
# 且配对的两端可以是任意日期，不限于相邻两天。
MERGE_DAYS_LIMIT = 400
MERGE_PAIRS_LIMIT = 200
# _units_to 的记忆化容量（按轮换指纹 + 日期缓存原始档数）
UNITS_MEMO_LIMIT = 512

# 多套值日方案：旧版平铺配置迁移时使用的默认方案名
DEFAULT_PROFILE_NAME = "默认方案"

# 首次安装时的内置示例分组
DEFAULT_GROUPS_RAW = [
    {
        "name": "第1组",
        "members": [
            {"name": "张三", "task": "扫地"},
            {"name": "李四", "task": "擦黑板"},
            {"name": "王五", "task": "倒垃圾"},
        ],
    },
    {
        "name": "第2组",
        "members": [
            {"name": "赵六", "task": "扫地"},
            {"name": "钱七", "task": "擦黑板"},
            {"name": "孙八", "task": "倒垃圾"},
        ],
    },
]


def _read_plugin_version() -> str:
    """插件当前版本：从 cwplugin.json 读，避免在代码里再抄一份而忘记同步。"""
    try:
        manifest = Path(__file__).resolve().parent / "cwplugin.json"
        with open(manifest, "r", encoding="utf-8") as f:
            version = str(json.load(f).get("version", "") or "").strip()
        if version:
            return version
    except Exception as e:  # 读不到不致命：更新检查只是提示功能
        logger.warning(f"[值日生] 读取 cwplugin.json 失败：{e}")
    return "0.0.0"


_PLUGIN_VERSION = _read_plugin_version()


def _object_to_builtin(o: Any) -> Any:
    if hasattr(o, "__dict__"):
        return vars(o)
    return str(o)


class DutyMember(ConfigBaseModel):
    name: str = ""
    task: str = ""


class DutyGroup(ConfigBaseModel):
    name: str = "第1组"
    members: List[DutyMember] = []


class Holiday(ConfigBaseModel):
    start: str = ""
    end: str = ""
    name: str = ""


# 注册给 Class Widgets 的是一个“零字段空模型”，仅作占位：
# 核心机制（src.core.plugin.components.register_plugin_model）在绑定回调后会
# 立即执行一次同步——把 RootConfig 内存中 plugins.configs[pid] 替换为
# model.model_dump()（空模型即 {}），随后核心每次落盘都会把这个空段写回
# configs.json。这样本插件的任何数据都不进入核心配置：
#   1. QML 全局单例 Configs.data 的 getter 每次被读取都会对整个 RootConfig
#      全量 model_dump 并转 QVariant（隐藏/显示部件时 94 处绑定批量重评估，
#      基件 Widget.qml 就有 6 处）；插件数据越大卡顿越明显。空段 = 零开销。
#   2. 插件配置完全自包含于私有文件 data/config.json（与 data/history.json
#      同级），备份/迁移/替换测试数据都只需动插件自己的文件夹。
class DutyConfig(ConfigBaseModel):
    pass


class Plugin(CW2Plugin):
    dutyChanged = Signal()
    updateReady = Signal()

    def __init__(self, api: PluginAPI) -> None:
        super().__init__(api)
        # 仅用于“占位注册”的空模型：注册后核心会把本插件在 RootConfig 中的
        # 配置段清成 {}。真正的配置全部在插件私有文件 data/config.json 中。
        self.config = DutyConfig()

        # ---- 全部插件配置（纯 Python 对象 + 私有文件 data/config.json）----
        self._groups: List[DutyGroup] = []
        self._holidays: List[Holiday] = []
        self._start_date: str = DEFAULT_START_DATE
        self._start_day: date = date.fromisoformat(DEFAULT_START_DATE)  # 解析缓存
        self._rotation_mode: str = MODE_WEEKLY
        # 工作日轮换的周末处理（merge/skip/each），见 VALID_WEEKEND_MODES
        self._weekend_mode: str = WEEKEND_MERGE
        # 轮换步长：每 N 个轮换单位（天/周）算一次值日，1=每单位轮换
        self._slot_days: int = DEFAULT_SLOT_DAYS
        # 临时合并：[(日期A, 日期B)]，成对的两天合计 1 档（升序，互不重叠）
        self._merge_pairs: List[tuple] = []
        self._manual_offset: int = 0
        # 临时调班：{date_iso: group_index}，仅覆盖当日自动轮换结果
        self._temp_swaps: Dict[str, int] = {}
        # 临时任务调整（当轮有效）：{slot, groupIndex, tasks:{成员下标: 任务}}
        # slot 为建立时的轮换档数、groupIndex 为建立时的实际组下标；
        # 两者任一变化（轮到下一组/下一轮、手动切组、临时调班）即自动失效
        self._task_swaps: Dict[str, Any] = {}
        self._settings: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        # 多套值日方案：_profiles 存全部方案 dict（轮换域字段），active 指向当前；
        # 活动方案的运行时真身在 _groups/_rotation_mode 等字段，flush 时写回条目
        self._profiles: List[Dict[str, Any]] = []
        self._active_profile_id: str = ""
        plugin_dir = Path(__file__).resolve().parent
        # 双写存储：插件目录内的 data/ + 插件目录外的备份
        # （见 _cw2zrs_datastore.py；私有前缀避免与其它插件的同名模块串）。
        # 升级时 CW2 会整体重建插件目录，data/ 会消失；外部副本负责兜底恢复。
        self._store = DataStore(plugin_dir, "com.studentondutyshow.com")
        self._data_dir = self._store.data_dir
        self._config_file = self._data_dir / "config.json"
        self._config_timer = QTimer(self)
        self._config_timer.setSingleShot(True)
        self._config_timer.timeout.connect(self._flush_config)

        # history 为纯 dict 列表：{date, group_name, auto_group_name,
        # members: [{name, task, status}]}
        self._history: List[Dict[str, Any]] = []
        self._history_path = self._data_dir / "history.json"
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.timeout.connect(self._flush_history)
        # _elapsed_slots 结果缓存：fingerprint + 日期 -> 档位数（OrderedDict 实现 LRU）
        self._slots_cache: "OrderedDict[tuple, int]" = OrderedDict()
        # _units_to 记忆化：(轮换指纹, 日期) -> 原始累计档数，供临时合并判定复用
        self._units_memo: "OrderedDict[tuple, int]" = OrderedDict()
        # 临时合并的三个派生缓存：key 变化即自动失效，无需手工清理
        self._merge_valid: Optional[tuple] = None    # 两端都计档的日期对
        self._merge_index: Optional[tuple] = None    # {日期: 对方日期}
        self._merge_ends: Optional[tuple] = None     # 有效配对末日升序表（用于二分扣减）
        # 假期 fingerprint 缓存：仅当假期列表变化时重建（_elapsed_slots 每次调用无需重排序）
        self._holidays_fp: Optional[tuple] = None
        # 假期二分索引缓存（惰性构建，随 fingerprint 一起失效）
        self._holiday_idx: Optional[tuple] = None
        # 每日提醒：通知提供者（旧版核心可能无 notification API，注册失败则降级）
        self._notifier = None
        self._reminder_fired_date = ""
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(REMINDER_POLL_MS)
        self._reminder_timer.timeout.connect(self._check_reminder)

        # 备用更新服务：网络请求放到后台线程，结果回来后再通过 updateReady 通知 UI
        self._update_state: Dict[str, Any] = {
            "status": "idle", "latest": "", "current": "",
            "download": "", "page": "", "msg": "",
        }
        # 卸载时置位：后台线程回来后发现已卸载就不再往（可能已销毁的）QObject 发信号
        self._update_cancelled = threading.Event()
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._auto_check_update)

    def on_load(self) -> None:
        super().on_load()
        if self.pid is None:
            return

        # ⭐ 升级恢复：CW2 升级插件时会整体重建插件目录，data/ 会被清空。
        # 这里先检查外部备份副本，把丢失的数据自动捞回来，再走正常流程。
        self._restore_after_upgrade()

        # 必须在 register_plugin_model 之前迁移：注册空模型后核心会立即用 {}
        # 覆盖内存中该插件的整个配置段，旧数据必须先搬进私有文件。
        had_legacy_history = self._migrate_legacy_history(self.pid)
        had_legacy_config = self._migrate_plugin_config(self.pid)
        # 旧版本历史记录没有 profile 标签：统一挂到当前（首个）方案名下
        self._tag_untagged_history()

        # 注册零字段空模型：register_plugin_model 绑定回调后会立即执行一次
        # 同步，把 RootConfig 内存里的本插件配置段替换为 {}；核心下次落盘时
        # configs.json 中的本插件段即为空，插件数据全部留在自己的文件夹。
        self.api.config.register_plugin_model(self.pid, self.config)

        if had_legacy_history or had_legacy_config:
            # 立即把瘦身后（本插件段为 {}）的核心配置写盘一次
            try:
                self.api.config.save()
            except Exception:
                pass

        self.api.widgets.register(
            widget_id="com.studentondutyshow.com.widget",
            name="今日值日生",
            qml_path="assets/widget.qml",
            backend_obj=self,
        )

        self.api.ui.register_settings_page(
            qml_path="assets/settings.qml",
            title="值日生设置",
            icon="ic_fluent_people_20_regular",
        )

        # 通知注册失败（旧版核心）不影响其余功能
        self._register_notifier()
        self._reminder_timer.start()
        # 备用更新：启动后延迟检查一次（用户开了开关才会真的发请求）
        self._update_timer.start(UPDATE_CHECK_DELAY_MS)

    def on_unload(self) -> None:
        # 每一步独立保护：任一环节失败都不能阻断其余落盘与基类卸载
        self._safe_shutdown(self._reminder_timer.stop)
        self._update_cancelled.set()   # 别让在途的后台线程再回调已销毁的对象
        self._safe_shutdown(self._update_timer.stop)
        if self._config_timer.isActive():
            self._config_timer.stop()
            self._safe_shutdown(self._flush_config)
        if self._history_timer.isActive():
            self._history_timer.stop()
            self._safe_shutdown(self._flush_history)
        super().on_unload()

    @staticmethod
    def _safe_shutdown(action) -> None:
        try:
            action()
        except Exception as e:
            logger.warning(f"[值日生] 卸载时操作失败：{e}")

    # ----------------------------------------- plugin config (own folder)
    def _configs_path(self) -> Path:
        # 生产环境：__file__ 位于 <CW根>/plugins/<plugin_id>/main.py
        return Path(__file__).resolve().parents[2] / "configs" / "configs.json"

    def _read_legacy_plugin_config(self, plugin_id: str) -> Dict[str, Any]:
        """读取 configs.json 中该插件的旧配置段（仅用于一次性迁移）。"""
        try:
            with open(self._configs_path(), "r", encoding="utf-8") as f:
                root_cfg = json.load(f)
            plugin_cfgs = root_cfg.get("plugins", {}).get("configs", {})
            old_cfg = plugin_cfgs.get(plugin_id) if isinstance(plugin_cfgs, dict) else None
            return old_cfg if isinstance(old_cfg, dict) else {}
        except (FileNotFoundError, OSError, ValueError, AttributeError):
            return {}

    @staticmethod
    def _parse_groups(raw: Any) -> List[DutyGroup]:
        """把 QML/JSON 传来的分组数据解析为 DutyGroup 列表（容错、去脏值）。"""
        if not isinstance(raw, list):
            raise ValueError(f"groups data must be a list, got {type(raw)}")
        groups: List[DutyGroup] = []
        for g in raw:
            if not isinstance(g, dict):
                raise ValueError(f"group must be a dict, got {type(g)}")
            members = [
                DutyMember(
                    name=str(m.get("name", "") or ""),
                    task=str(m.get("task", "") or ""),
                )
                for m in (g.get("members") or [])
                if isinstance(m, dict)
            ]
            groups.append(DutyGroup(
                name=str(g.get("name", "") or "未命名组"),
                members=members,
            ))
        return groups

    @staticmethod
    def _parse_holidays(raw: Any) -> List[Holiday]:
        """把 JSON 数据解析为合法日期区间的 Holiday 列表（非法项丢弃、按开始日排序）。"""
        if not isinstance(raw, list):
            return []

        def _day(value: Any) -> Optional[date]:
            try:
                return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
            except (ValueError, TypeError):
                return None

        normalized: List[Holiday] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            start = _day(item.get("start", ""))
            if start is None:
                continue
            end_raw = str(item.get("end", "") or "").strip()
            end = _day(end_raw) if end_raw else start
            if end is None:
                continue
            if end < start:
                start, end = end, start
            normalized.append(Holiday(
                start=start.isoformat(),
                end=end.isoformat(),
                name=str(item.get("name", "") or "").strip(),
            ))
        normalized.sort(key=lambda h: h.start)
        return normalized

    @staticmethod
    def _normalize_settings(
        raw: Any, base: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """从任意 dict 提取合法的显示/提醒设置。

        合法值覆盖；脏值/非法枚举忽略并保留 base 中的值（加载文件时 base 为
        默认值，保存时调用方传入当前设置——非法输入回退现值而非默认值）。
        """
        raw = raw if isinstance(raw, dict) else {}
        out = dict(base or DEFAULT_SETTINGS)

        def clamp_font(key: str) -> None:
            try:
                out[key] = max(FONT_MIN, min(FONT_MAX, int(raw.get(key, out[key]))))
            except (ValueError, TypeError):
                pass

        for font_key in ("font_group", "font_meta", "font_name", "font_task"):
            clamp_font(font_key)

        layout = str(raw.get("member_layout", "") or "")
        if layout in VALID_LAYOUTS:
            out["member_layout"] = layout
        pair = str(raw.get("pair_style", "") or "")
        if pair in VALID_PAIR_STYLES:
            out["pair_style"] = pair

        # 组件显隐（仅接受显式布尔，缺省保留 base 中的值）
        for key in ("show_group", "show_name", "show_task", "show_meta"):
            if isinstance(raw.get(key), bool):
                out[key] = raw[key]

        if isinstance(raw.get("show_tomorrow"), bool):
            out["show_tomorrow"] = raw["show_tomorrow"]
        if isinstance(raw.get("reminder_enabled"), bool):
            out["reminder_enabled"] = raw["reminder_enabled"]
        if isinstance(raw.get("reminder_skip_holiday"), bool):
            out["reminder_skip_holiday"] = raw["reminder_skip_holiday"]
        if isinstance(raw.get("update_auto"), bool):
            out["update_auto"] = raw["update_auto"]
        # 备用更新地址支持多个（换行/逗号分隔），逐个校验只留 http/https。
        # 规则与其余设置项一致：填了但一个都不合法 → 保留原值（让用户看到
        # 「没保存上」而不是文本凭空消失）；主动清空 → 存空串。
        raw_src = str(raw.get("update_source", "") or "")
        urls = Plugin._parse_source_list(raw_src)
        if urls:
            out["update_source"] = "\n".join(urls)
        elif not raw_src.strip():
            out["update_source"] = ""

        time_str = str(raw.get("reminder_time", "") or "").strip()
        if REMINDER_TIME_RE.fullmatch(time_str):
            out["reminder_time"] = time_str
        return out

    def _apply_config(self, data: Dict[str, Any]) -> None:
        """把归一化后的私有配置 dict 应用到内存（任何脏值都回退默认）。"""
        try:
            groups = self._parse_groups(data.get("groups"))
        except (ValueError, TypeError):
            groups = []
        self._groups = groups

        start = str(data.get("start_date", "") or "").strip()
        self._set_start_date(start if DATE_RE.fullmatch(start) else DEFAULT_START_DATE)

        mode = str(data.get("rotation_mode", "") or "")
        self._rotation_mode = mode if mode in VALID_MODES else MODE_WEEKLY

        wm = str(data.get("weekend_mode", "") or "")
        self._weekend_mode = wm if wm in VALID_WEEKEND_MODES else WEEKEND_MERGE

        # 轮换步长：缺省/脏值回退 1（每单位轮换），保持旧配置行为不变
        self._slot_days = self._clamp_slot_days(data.get("slot_days"))

        # 临时合并：优先读新格式的日期对，没有则把 1.9.3 的「与次日合并」迁移过来
        self._merge_pairs = self._parse_merge_pairs(data.get("merge_pairs"))
        if not self._merge_pairs:
            legacy = self._parse_merge_days(data.get("merge_days"))
            if legacy:
                one = timedelta(days=1)
                self._merge_pairs = self._parse_merge_pairs([
                    (d, (date.fromisoformat(d) + one).isoformat()) for d in legacy
                ])
                logger.info(f"[值日生] 已迁移 {len(self._merge_pairs)} 条旧版「与次日合并」为日期对")

        try:
            self._manual_offset = int(data.get("manual_offset", 0) or 0)
        except (ValueError, TypeError):
            self._manual_offset = 0

        self._holidays = self._parse_holidays(data.get("holidays", []))
        # settings 仅在显式携带时应用：方案装载传入的方案 dict 不含 settings，
        # 切换方案不影响全局显示/提醒/更新设置
        if "settings" in data:
            self._settings = self._normalize_settings(data.get("settings", {}))
        self._temp_swaps = self._parse_temp_swaps(data.get("temp_swaps"))
        self._task_swaps = self._parse_task_swaps(data.get("task_swaps"))
        self._slots_cache.clear()
        self._invalidate_holiday_cache()

    # -------------------------------------------------------- duty profiles
    @staticmethod
    def _new_profile_id() -> str:
        return uuid.uuid4().hex[:12]

    def _parse_profiles(self, raw: Any) -> List[Dict[str, Any]]:
        """归一化方案列表；只保证 id 唯一、name 非空，轮换字段留给 _apply_config 校验。

        id 冲突/缺失时重新生成；settings 键丢弃（全局配置不入方案）。
        返回空列表表示没有可用方案，调用方负责兜底成单方案。
        """
        profiles: List[Dict[str, Any]] = []
        seen: set = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id", "") or "")
            if not pid or pid in seen:
                pid = self._new_profile_id()
            seen.add(pid)
            entry = {k: v for k, v in item.items() if k != "settings"}
            entry["id"] = pid
            name = str(item.get("name", "") or "").strip()
            entry["name"] = name[:30] if name else DEFAULT_PROFILE_NAME
            profiles.append(entry)
        return profiles

    def _apply_storage(self, data: Dict[str, Any]) -> None:
        """把私有配置 payload 应用到内存（新多方案格式 / 旧平铺格式二选一）。

        新格式：装载活动方案，settings 顶层归一化保持全局。
        旧平铺：包装成单个「默认方案」，行为与 1.12 及之前完全一致。
        """
        data = data if isinstance(data, dict) else {}
        profiles = self._parse_profiles(data.get("profiles"))
        if profiles:
            active = str(data.get("active", "") or "")
            if not any(p["id"] == active for p in profiles):
                active = profiles[0]["id"]
            if "settings" in data:
                self._settings = self._normalize_settings(
                    data.get("settings", {}), base=self._settings
                )
            self._profiles = profiles
            self._active_profile_id = active
            target = next(p for p in profiles if p["id"] == active)
            self._apply_config(dict(target))
            return

        # 旧平铺格式：包装成单方案（含 settings 时照常应用）
        pid = self._new_profile_id()
        self._profiles = [{"id": pid, "name": DEFAULT_PROFILE_NAME}]
        self._active_profile_id = pid
        self._apply_config(data)

    @staticmethod
    def _coerce_index(value: Any) -> Optional[int]:
        """把 QML 传来的下标归一化成 int；无法转换（含 bool / None / str）返回 None。

        QML 在数据未就绪时可能传 undefined，直接参与比较会抛 TypeError 并中断
        整个槽函数，因此所有接收下标的槽函数都先过这一层。
        """
        if isinstance(value, bool):
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _parse_temp_swaps(raw: Any) -> Dict[str, int]:
        """归一化临时调班 {date_iso: group_index}；丢弃非法日期与非整数组下标。"""
        swaps: Dict[str, int] = {}
        if not isinstance(raw, dict):
            return swaps
        for d, gi in raw.items():
            if not DATE_RE.fullmatch(str(d)):
                continue
            try:
                swaps[str(d)] = int(gi)
            except (ValueError, TypeError):
                continue
        return swaps

    @staticmethod
    def _parse_task_swaps(raw: Any) -> Dict[str, Any]:
        """归一化临时任务调整数据；结构不合法或为空返回 {}。

        只做形状校验，不判断是否仍在本轮（生效判定交给 _task_swap_map）。
        """
        if not isinstance(raw, dict):
            return {}
        try:
            slot = int(raw.get("slot"))
            group_index = int(raw.get("groupIndex"))
        except (ValueError, TypeError):
            return {}
        if slot < 0 or group_index < 0:
            return {}
        raw_tasks = raw.get("tasks")
        if not isinstance(raw_tasks, dict):
            return {}
        tasks: Dict[int, str] = {}
        for k, v in raw_tasks.items():
            try:
                idx = int(k)
            except (ValueError, TypeError):
                continue
            if idx < 0:
                continue
            tasks[idx] = str(v or "")
        if not tasks:
            return {}
        return {"slot": slot, "groupIndex": group_index, "tasks": tasks}

    def _task_swap_map(self, slots: int, group_index: int) -> Dict[int, str]:
        """本轮生效的临时任务表：{成员下标: 临时任务}；未生效返回空表。

        生效条件：记录的档数与组下标都与当前一致，且成员下标未越界。
        """
        s = self._task_swaps
        if not s:
            return {}
        if s.get("slot") != slots or s.get("groupIndex") != group_index:
            return {}
        if not (0 <= group_index < len(self._groups)):
            return {}
        total = len(self._groups[group_index].members)
        return {i: t for i, t in s.get("tasks", {}).items() if 0 <= i < total}

    def _task_swap_context(self) -> Optional[tuple]:
        """今日上下文：(slots, group_index, group)；无分组/无今日结果返回 None。"""
        found = self._actual_group_for_day(date.today())
        if found is None:
            return None
        slots, idx, group = found[0], found[1], found[2]
        return slots, idx, group

    def _load_config_file(self) -> Optional[Dict[str, Any]]:
        """读私有配置：插件目录优先，缺失时回退到外部备份副本。"""
        try:
            payload = self._store.read_config()
        except Exception as e:
            logger.warning(f"[值日生] 读取私有配置失败: {e}")
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _members_payload(group: DutyGroup) -> List[Dict[str, str]]:
        """一组成员的 [{"name", "task"}] 形式（成员列表的所有出口共用）。"""
        return [{"name": m.name, "task": m.task} for m in group.members]

    def _groups_payload(self) -> List[Dict[str, Any]]:
        """分组的可序列化形式（配置、导出、备份、get_groups 共用）。"""
        return [
            {"name": g.name, "members": self._members_payload(g)}
            for g in self._groups
        ]

    def _holidays_payload(self) -> List[Dict[str, Any]]:
        """假期的可序列化形式（配置、导出、备份、get_holidays 共用）。

        end 缺省时回退 start：_parse_holidays 总会填满，这里只是保持旧输出一致。
        """
        return [
            {"start": h.start, "end": h.end or h.start, "name": h.name}
            for h in self._holidays
        ]

    def _merge_pairs_payload(self) -> List[Dict[str, str]]:
        """临时合并日期对的可序列化形式。"""
        return [{"a": a, "b": b} for a, b in self._merge_pairs]

    def _build_config_payload(self) -> Dict[str, Any]:
        return {
            "groups": self._groups_payload(),
            "holidays": self._holidays_payload(),
            "start_date": self._start_date,
            "rotation_mode": self._rotation_mode,
            "weekend_mode": self._weekend_mode,
            "slot_days": self._slot_days,
            "merge_pairs": self._merge_pairs_payload(),
            "manual_offset": self._manual_offset,
            "temp_swaps": dict(self._temp_swaps),
            "task_swaps": self._task_swaps_payload(),
            "settings": dict(self._settings),
        }

    def _task_swaps_payload(self) -> Dict[str, Any]:
        """可序列化的临时任务调整（下标转字符串，便于 JSON）。"""
        s = self._task_swaps
        if not s:
            return {}
        return {
            "slot": s.get("slot", 0),
            "groupIndex": s.get("groupIndex", 0),
            "tasks": {str(i): t for i, t in s.get("tasks", {}).items()},
        }

    def _sync_active_profile(self) -> None:
        """把当前运行时轮换状态写回 _profiles 中活动方案的条目（纯内存）。"""
        cur = self._build_config_payload()
        cur.pop("settings", None)
        for p in self._profiles:
            if p.get("id") == self._active_profile_id:
                p.update(cur)
                return

    def _build_storage_payload(self) -> Dict[str, Any]:
        """data/config.json 的完整内容：{active, profiles, settings}。"""
        self._sync_active_profile()
        return {
            "active": self._active_profile_id,
            "profiles": [dict(p) for p in self._profiles],
            "settings": dict(self._settings),
        }

    def _flush_config(self) -> None:
        """把全部插件配置写入私有文件 data/config.json（原子替换，文件很小）。

        同时在插件目录外留一份副本（DataStore 双写）——升级时 CW2 会整体
        重建插件目录，data/ 会消失，外部副本用于自动恢复。
        """
        try:
            payload = self._build_storage_payload()
            if not self._store.write_config(payload):
                logger.warning("[值日生] 私有配置写入失败")
        except Exception as e:
            logger.warning(f"[值日生] 私有配置写入失败: {e}")

    def _schedule_config_flush(self) -> None:
        self._config_timer.start(CONFIG_FLUSH_DELAY_MS)

    def _restore_after_upgrade(self) -> None:
        """升级后恢复数据，并把现有数据补一份到外部备份。

        两种情况：
          1. 插件目录的 data/ 没了（升级覆盖）→ 从外部备份恢复
          2. data/ 还在但外部备份是空的（首次装本版本）→ 补一份备份
        """
        try:
            restored = self._store.restore_if_missing()
            if restored:
                logger.info(
                    "[值日生] 检测到升级后数据丢失，已从备份恢复：%s",
                    "、".join(restored),
                )
            backed_up = self._store.backup_missing_only()
            if backed_up:
                logger.info(
                    "[值日生] 已建立数据外部备份：%s", "、".join(backed_up)
                )
        except Exception as e:
            logger.warning(f"[值日生] 升级恢复/备份失败: {e}")

    def _migrate_plugin_config(self, plugin_id: str) -> bool:
        """私有文件 data/config.json 优先；首次运行时从 configs.json 一次性迁移。

        必须在 register_plugin_model 之前调用（注册空模型会立刻清空核心内存
        中的旧配置段）。返回核心 configs.json 中该插件段是否非空（调用方据此
        保存一次以立即瘦身 configs.json）。
        """
        legacy_cfg = self._read_legacy_plugin_config(plugin_id)
        legacy_present = bool(legacy_cfg)

        file_payload = self._load_config_file()
        if file_payload is not None:
            # 私有文件为权威数据源；configs.json 里的残留段仅待核心保存时清空
            self._apply_storage(file_payload)
            return legacy_present

        if legacy_present:
            # 旧版把业务字段与显示/提醒字段平铺在插件配置段，settings 收进子对象
            payload = dict(legacy_cfg)
            payload["settings"] = {
                key: legacy_cfg[key]
                for key in DEFAULT_SETTINGS
                if key in legacy_cfg
            }
            logger.info("[值日生] 检测到 configs.json 中的旧配置，迁移到插件私有文件")
        else:
            payload = {"groups": DEFAULT_GROUPS_RAW}
        self._apply_storage(payload)
        self._flush_config()
        return legacy_present

    # ------------------------------------------------------------------ utils
    def _set_start_date(self, value: str) -> None:
        """设置起始日期并缓存解析结果，避免 _elapsed_slots 高频调用重复 strptime。"""
        self._start_date = value
        self._start_day = self._parse_date(value)

    def _parse_date(self, date_str: str) -> date:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return date.today()

    @staticmethod
    def _parse_merge_pairs(raw: Any) -> List[tuple]:
        """临时合并日期对归一化：[(日期A, 日期B)]，升序且同一天只属于一对。

        接受 [{"a":..,"b":..}] 与 [[a, b]] 两种写法；丢弃非法/不存在的日期、
        自配对，以及与已收录日期重叠的配对。
        """
        if not isinstance(raw, list):
            return []
        pairs: List[tuple] = []
        seen: set = set()
        for item in raw:
            a = b = ""
            if isinstance(item, dict):
                a = str(item.get("a") or item.get("start") or "").strip()
                b = str(item.get("b") or item.get("end") or "").strip()
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                a = str(item[0] or "").strip()
                b = str(item[1] or "").strip()
            if not (DATE_RE.fullmatch(a) and DATE_RE.fullmatch(b)):
                continue
            try:
                da, db = date.fromisoformat(a), date.fromisoformat(b)
            except ValueError:
                continue
            if da == db or da in seen or db in seen:
                continue
            if da > db:
                da, db = db, da
            seen.add(da)
            seen.add(db)
            pairs.append((da.isoformat(), db.isoformat()))
        return sorted(pairs)[:MERGE_PAIRS_LIMIT]

    @staticmethod
    def _parse_merge_days(raw: Any) -> List[str]:
        """临时合并日期归一化：只保留合法 ISO 日期，去重升序并截断。"""
        if not isinstance(raw, list):
            return []
        valid = set()
        for v in raw:
            s = str(v or "").strip()
            if not DATE_RE.fullmatch(s):
                continue
            try:  # 格式对了也可能是 2026-13-01 这种不存在的日期
                date.fromisoformat(s)
            except ValueError:
                continue
            valid.add(s)
        return sorted(valid)[:MERGE_DAYS_LIMIT]

    @staticmethod
    def _clamp_slot_days(value: Any) -> int:
        """轮换步长归一化：非法/越界值回退 DEFAULT_SLOT_DAYS 或就近截断。"""
        if value is None or value == "":
            return DEFAULT_SLOT_DAYS
        try:
            n = int(value)
        except (ValueError, TypeError):
            return DEFAULT_SLOT_DAYS
        return max(SLOT_DAYS_MIN, min(SLOT_DAYS_MAX, n))

    def _holiday_index(self) -> tuple:
        """惰性构建假期索引（随假期数据变化失效），替代逐日线性扫描。

        返回 (merged_starts, merged)：重叠/相邻的假期区间合并为无重叠的
        [(start, end)] 升序列表，可二分精确判定任意日期是否被覆盖，
        也支持整段跳过与分段计数。
        """
        idx = self._holiday_idx
        if idx is not None:
            return idx
        ranges: List[tuple] = []
        for h in self._holidays:
            try:
                s = date.fromisoformat(h.start)
                e = date.fromisoformat(h.end or h.start)
            except ValueError:
                continue
            if e < s:
                s, e = e, s
            ranges.append((s, e))
        ranges.sort()
        merged: List[tuple] = []
        for s, e in ranges:
            # 相邻（touching）也合并：整周/整段判定依赖并集语义
            if merged and s <= merged[-1][1] + timedelta(days=1):
                if e > merged[-1][1]:
                    merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        idx = ([m[0] for m in merged], merged)
        self._holiday_idx = idx
        return idx

    def _invalidate_holiday_cache(self) -> None:
        """假期数据变化后使 fingerprint 与二分索引同时失效。"""
        self._holidays_fp = None
        self._holiday_idx = None

    def _find_holiday(self, day: date) -> Optional[Holiday]:
        """返回覆盖该日期的假期配置；非假期返回 None。

        保持原始“按列表序首个覆盖”语义（重叠区间时名称显示与旧版一致）：
        先用合并区间 O(log H) 排除非假期（常见路径），命中时再线性扫描取对象。
        """
        merged_starts, merged = self._holiday_index()
        i = bisect_right(merged_starts, day) - 1
        if i < 0 or day > merged[i][1]:
            return None
        iso = day.isoformat()
        for h in self._holidays:
            if h.start and h.start <= iso <= (h.end or h.start):
                return h
        return None

    def _is_holiday(self, day: date) -> bool:
        """O(log H)：在合并后的无重叠区间上二分判定。"""
        merged_starts, merged = self._holiday_index()
        i = bisect_right(merged_starts, day) - 1
        return i >= 0 and day <= merged[i][1]

    def _holiday_name(self, day: date) -> str:
        """假期显示名；非假期返回空串，未命名假期返回“假期”。"""
        h = self._find_holiday(day)
        return (h.name or "假期") if h is not None else ""

    @staticmethod
    def _coerce_data(data: Any) -> Any:
        """QML 入参归一化：JSON 字符串直接解析，其余经序列化往返转成内建类型。"""
        if isinstance(data, (str, bytes, bytearray)):
            return json.loads(data)
        return json.loads(json.dumps(data, default=_object_to_builtin))

    def _member_line(
        self,
        group: DutyGroup,
        empty_text: str = "（无值日成员）",
        over: Optional[Dict[int, str]] = None,
    ) -> str:
        """把组成员拼成“姓名（任务）、姓名（任务）”一行。

        over 为临时任务调整表 {成员下标: 任务}，传入时按调整后的任务展示。
        """
        labels: List[str] = []
        for i, m in enumerate(group.members):
            nm = m.name or "（未命名）"
            task = (over or {}).get(i, m.task)
            labels.append(f"{nm}（{task}）" if task else nm)
        return "、".join(labels) if labels else empty_text

    def _holidays_fingerprint(self) -> tuple:
        """假期列表的可哈希指纹；变化时缓存自动失效。"""
        fp = self._holidays_fp
        if fp is not None:
            return fp
        fp = tuple(
            sorted((h.start, h.end or h.start) for h in self._holidays)
        )
        self._holidays_fp = fp
        return fp

    def _elapsed_slots(self, today: Optional[date] = None) -> int:
        """从起始日期到 today（不含首日）经历的轮换次数；假期不推进轮换。

        - daily：每个非假期自然日 +1
        - workday：每个非假期工作日 +1；周末（六日）整体最多 +1
        - weekly：以起始日为锚点每 7 天为一周，整周都是假期才跳过

        再扣掉临时合并（任意两天配成的日期对，一对合计 1 档），
        最后按轮换步长（slot_days）折算：每 N 个单位才算一次值日
        （N=2 即同一组连续值日 2 天/2 周后再轮换）。

        结果按 (起始日期, 模式, 周末处理, 步长, 临时合并, 假期, 目标日期) 缓存，
        同一天的重复调用为 O(1)。
        """
        start = self._start_day
        today = today or date.today()
        if today <= start:
            return 0

        fingerprint = self._rotation_fingerprint() + (
            self._slot_days,
            tuple(self._merge_pairs),
            today.isoformat(),
        )
        cached = self._slots_cache.get(fingerprint)
        if cached is not None:
            self._slots_cache.move_to_end(fingerprint)
            return cached

        units = self._units_elapsed(today)
        slots = units // self._slot_days if self._slot_days > 1 else units
        self._slots_cache[fingerprint] = slots
        if len(self._slots_cache) > SLOTS_CACHE_LIMIT:
            self._slots_cache.popitem(last=False)
        return slots

    def _rotation_fingerprint(self) -> tuple:
        """轮换规则的指纹（不含步长/临时合并/目标日期），供缓存与记忆化复用。"""
        return (
            self._start_date,
            self._rotation_mode,
            self._weekend_mode,
            self._holidays_fingerprint(),
        )

    def _units_to(self, day: date) -> int:
        """从起始日到 day（含）累计的原始档数（未扣合并、未除步长），带记忆化。"""
        key = (self._rotation_fingerprint(), day)
        memo = self._units_memo
        value = memo.get(key)
        if value is not None:
            memo.move_to_end(key)  # 命中也要刷新 LRU 顺序，否则热点会被误淘汰
            return value
        value = (
            self._compute_elapsed_slots(self._start_day, day)
            if day > self._start_day
            else 0
        )
        memo[key] = value
        if len(memo) > UNITS_MEMO_LIMIT:
            memo.popitem(last=False)
        return value

    def _counts_day(self, day: date) -> bool:
        """该日是否贡献 1 档（与模式无关：按累计档数的增量判断）。"""
        return self._units_to(day) - self._units_to(day - timedelta(days=1)) > 0

    def _valid_merge_pairs(self) -> List[tuple]:
        """两端都计档的临时合并对（已解析为 date，保持配置中的顺序）。

        「是否计档」只取决于配置、与查询日期无关，所以整月 42 天只需算一次；
        之前每天都要对每一对重复做日期解析 + 4 次 _units_to，是月历的主要热点。
        顺序必须保持配置顺序：扣减的兜底路径按此顺序分配，重排会改变结果。

        顺带把「末日升序表」算进 _merge_ends，供 _merge_reduction 二分使用。
        """
        key = (self._rotation_fingerprint(), tuple(self._merge_pairs))
        cached = self._merge_valid
        if cached is not None and cached[0] == key:
            return cached[1]

        pairs: List[tuple] = []
        seen: set = set()
        overlap = False
        for a_iso, b_iso in self._merge_pairs:
            try:
                a, b = date.fromisoformat(a_iso), date.fromisoformat(b_iso)
            except ValueError:
                continue
            if not (self._counts_day(a) and self._counts_day(b)):
                continue
            pairs.append((a, b))
            if a in seen or b in seen:
                overlap = True
            seen.add(a)
            seen.add(b)
        self._merge_valid = (key, pairs)
        # 端点互不重叠时（_parse_merge_pairs 已保证，理论上不会走到另一分支），
        # 「扣减几档」只取决于末日 <= 查询日的对数，可以二分；
        # 一旦真出现重叠，置 None 让 _merge_reduction 退回逐对扫描。
        self._merge_ends = None if overlap else tuple(sorted(b for _, b in pairs))
        return pairs

    def _merge_reduction(self, today: date) -> int:
        """临时合并扣减的档数：每一对有效日期合计 1 档，故总档数 -1。

        生效条件：两端都必须是计档日（假期等不计档的日期无从合并），
        且另一端不能晚于 today（还没到就不折算）。

        复杂度 O(log P)：端点互不重叠时扣减数就是「末日 <= today 的有效对数」。
        """
        if not self._merge_pairs:
            return 0
        self._valid_merge_pairs()  # 确保 _merge_ends 与当前配置同步
        ends = self._merge_ends
        if ends is None:  # 端点重叠（理论外）：按配置顺序逐对判定，保持旧语义
            reduction = 0
            used: set = set()
            for a, b in self._valid_merge_pairs():
                if b > today or a in used or b in used:
                    continue
                reduction += 1
                used.add(a)
                used.add(b)
            return reduction
        return bisect_right(ends, today)

    def _merge_partner_map(self) -> Dict[str, str]:
        """{日期 ISO: 对方日期 ISO} 索引，供月历与排班表 O(1) 查询。

        之前 _merge_partner 对每个日期都要线性扫描全部日期对，
        排班表 182 天 × 200 对 = 3.6 万次字符串比较。
        """
        key = tuple(self._merge_pairs)
        cached = self._merge_index
        if cached is not None and cached[0] == key:
            return cached[1]
        index: Dict[str, str] = {}
        for a, b in self._merge_pairs:
            index[a] = b
            index[b] = a
        self._merge_index = (key, index)
        return index

    def _merge_partner(self, day: date) -> str:
        """该日已与哪一天合并（返回对方 ISO 日期；未合并返回空串）。"""
        return self._merge_partner_map().get(day.isoformat(), "")

    def _units_elapsed(self, today: date) -> int:
        """(start, today] 内实际累计的轮换单位数（已扣临时合并，未除步长）。"""
        start = self._start_day
        if today <= start:
            return 0
        units = self._compute_elapsed_slots(start, today)
        units -= self._merge_reduction(today)
        return units if units > 0 else 0

    def _day_delta(self, day: date) -> int:
        """该日为累计档数贡献的增量（0 或 1）。

        units(d) - units(d-1) 的闭式写法：只取决于当天与配置，与查询区间无关。
        连续多日查询时用它做前缀累加，就能把「N 天各从起始日算一遍」的
        O(N × 跨度) 降成 O(N)。等价性由 tests/test_rotation.py 的差分用例保证。
        """
        start = self._start_day
        if day <= start:
            return 0

        if self._rotation_mode == MODE_WEEKLY:
            # 区块 [start+7k, start+7k+6]：只在区块首日 +1，整周都是假期则不计
            k = (day - start).days
            if k % 7:
                return 0
            merged_starts, merged = self._holiday_index()
            i = bisect_right(merged_starts, day) - 1
            if i >= 0 and merged[i][1] >= day + timedelta(days=6):
                return 0
            return 1

        if self._is_holiday(day):
            return 0
        # daily 与 workday/each 都是「每个非假期自然日 +1」
        if self._rotation_mode == MODE_DAILY or self._weekend_mode == WEEKEND_EACH:
            return 1

        wd = day.weekday()
        if wd < 5:
            return 1
        if self._weekend_mode == WEEKEND_SKIP:
            return 0
        if wd == 5:
            return 1  # 周六代表整个周末档
        # 周日：仅当其周六为假期（周六被跳过、未计档）且周六晚于起始日时补一档
        one = timedelta(days=1)
        return 1 if (day > start + one and self._is_holiday(day - one)) else 0

    def _units_series(self, first: date, count: int) -> List[int]:
        """连续 count 天（自 first 起）各自累计的原始档数（已扣合并、未除步长）。

        一次前向扫描取代「每天各调一次 _units_elapsed」，
        月历 42 天 / 排班 182 天因此从 O(N × 起始至今) 降为 O(N)。
        """
        start = self._start_day
        raw = self._compute_elapsed_slots(start, first)
        one = timedelta(days=1)
        day = first
        series: List[int] = []
        for i in range(count):
            if i:
                raw += self._day_delta(day)
            units = raw - self._merge_reduction(day)
            series.append(units if units > 0 else 0)
            day += one
        return series

    def _slot_progress(self, day: date) -> tuple:
        """当前这一「次值日」的进度：(档内第几个单位, 每档单位数)。

        步长=1 时恒为 (1, 1)；步长=2 时连续两天返回 (1, 2)、(2, 2)，
        便于部件显示「第 3 次（1/2）」。
        """
        step = self._slot_days
        if step <= 1 or day <= self._start_day:
            return 1, step if step > 1 else 1
        return self._units_elapsed(day) % step + 1, step

    def _compute_elapsed_slots(self, start: date, today: date) -> int:
        """按模式计算 (start, today] 内的轮换档数。

        daily/weekly 为闭式公式（O(H)，与跨度天数无关）；
        workday 逐日但假期整段跳过（迭代次数 ≈ 非假期天数 + 假期段数）。
        语义与旧逐日实现完全一致（由 tests/test_rotation.py 差分验证）。
        """
        mode = self._rotation_mode
        days = (today - start).days
        if days <= 0:
            return 0
        merged_starts, merged = self._holiday_index()
        one = timedelta(days=1)

        if mode == MODE_DAILY:
            # 总天数 - 窗口内假期天数（合并区间逐段裁剪求交）
            holiday_days = 0
            win_start = start + one
            for s, e in merged:
                lo = s if s > win_start else win_start
                hi = e if e < today else today
                if hi >= lo:
                    holiday_days += (hi - lo).days + 1
            return days - holiday_days

        if mode == MODE_WEEKLY:
            # 区块 k = [start+7k, start+7k+6]，k = 1..days//7；整周都是假期才跳过
            k_max = days // 7
            covered = 0
            for s, e in merged:
                # 完全落在假期内的周：start+7k >= s 且 start+7k+6 <= e
                # 即 k >= ceil((s-start)/7) 且 k <= floor((e-start-6)/7)
                lo = max(((s - start).days + 6) // 7, 1)
                hi = min(((e - start).days - 6) // 7, k_max)
                if hi >= lo:
                    covered += hi - lo + 1
            return k_max - covered

        # workday：非假期每天一档；周末处理由 _weekend_mode 决定
        # each=周末逐日计档，等价于所有非假期日 +1（与 daily 同公式）
        if self._weekend_mode == WEEKEND_EACH:
            holiday_days = 0
            win_start = start + one
            for s, e in merged:
                lo = s if s > win_start else win_start
                hi = e if e < today else today
                if hi >= lo:
                    holiday_days += (hi - lo).days + 1
            return days - holiday_days

        slots = 0
        count_weekend = self._weekend_mode != WEEKEND_SKIP
        cur = start + one
        while cur <= today:
            i = bisect_right(merged_starts, cur) - 1
            if i >= 0 and cur <= merged[i][1]:
                cur = merged[i][1] + one  # 整段假期跳过
                continue
            wd = cur.weekday()
            if wd < 5:
                slots += 1
            elif count_weekend:
                if wd == 5:
                    slots += 1  # 周六代表整个周末档
                else:  # 周日：仅当其周六为假期（周六被跳过、未计档）且晚于起始日时补一档
                    saturday = cur - one
                    if cur > start + one and self._is_holiday(saturday):
                        slots += 1
            cur += one
        return slots

    def _group_for_day(self, day: date) -> Optional[tuple]:
        """某一天的值日结果：(已轮换档数, 实际组下标, DutyGroup)；无分组返回 None。

        实际下标 = 自动轮换 + 手动调换偏移，与部件显示完全一致。
        """
        groups = self._groups
        if not groups:
            return None
        slots = self._elapsed_slots(day)
        idx = (slots + self._manual_offset) % len(groups)
        return slots, idx, groups[idx]

    def _group_result(self, slots: int, day: date) -> Optional[tuple]:
        """已知档数时的当日值日结果：(slots, idx, group, auto_idx, is_swap)。

        把「算档数」与「按档数取组」拆开：连续多日的场景（月历 / 排班）
        可以用 _units_series 一次算完全部档数，再复用这里的取组逻辑，
        不必每天都走一遍 _elapsed_slots。
        """
        groups = self._groups
        if not groups:
            return None
        auto_idx = (slots + self._manual_offset) % len(groups)
        swap_idx = self._temp_swaps.get(day.isoformat())
        if swap_idx is not None and 0 <= swap_idx < len(groups):
            return slots, swap_idx, groups[swap_idx], auto_idx, True
        return slots, auto_idx, groups[auto_idx], auto_idx, False

    def _actual_group_for_day(self, day: date) -> Optional[tuple]:
        """含临时调班的当日值日：(slots, idx, group, auto_idx, is_swap)。

        若该日期在 _temp_swaps 中存在合法组下标，则覆盖自动轮换结果；
        否则回退到自动轮换 + 手动偏移。
        """
        if not self._groups:
            return None
        return self._group_result(self._elapsed_slots(day), day)

    def _persist(self) -> None:
        # 只写插件私有配置文件（小、防抖），完全不触碰核心 configs.json
        self._schedule_config_flush()
        QTimer.singleShot(0, self.dutyChanged.emit)

    def _emit_duty_changed(self) -> None:
        QTimer.singleShot(0, self.dutyChanged.emit)

    def _display_payload(self) -> Dict[str, Any]:
        s = self._settings
        return {
            "fontGroup": s["font_group"],
            "fontMeta": s["font_meta"],
            "fontName": s["font_name"],
            "fontTask": s["font_task"],
            "showGroup": bool(s.get("show_group", True)),
            "showName": bool(s.get("show_name", True)),
            "showTask": bool(s.get("show_task", True)),
            "showMeta": bool(s.get("show_meta", True)),
            "memberLayout": s["member_layout"],
            "pairStyle": s["pair_style"],
            "showTomorrow": s["show_tomorrow"],
        }

    def _tomorrow_payload(self, today: date, today_idx: int) -> Optional[Dict[str, Any]]:
        """构造明日预告数据（不含考勤状态，明天的记录尚未生成）。"""
        tom = today + timedelta(days=1)
        found = self._actual_group_for_day(tom)
        if found is None:
            return None
        _, idx, group, _, _ = found
        holiday = self._holiday_name(tom)
        return {
            "date": tom.isoformat(),
            "shortDate": f"{tom.month:02d}-{tom.day:02d}",
            "weekday": self.WEEKDAY_CN[tom.weekday()],
            "groupName": group.name,
            "sameAsToday": idx == today_idx,
            "isHoliday": bool(holiday),
            "holidayName": holiday,
            "members": self._members_payload(group),
        }

    # ------------------------------------------------- history (standalone)
    @staticmethod
    def _is_valid_record(item: Any) -> bool:
        return (
            isinstance(item, dict)
            and isinstance(item.get("date"), str)
            and isinstance(item.get("members"), list)
        )

    @staticmethod
    def _sanitize_record(item: Dict[str, Any], profile: str = "") -> Dict[str, Any]:
        members: List[Dict[str, str]] = []
        for m in item.get("members", []):
            if not isinstance(m, dict):
                continue
            status = m.get("status")
            if status not in (STATUS_NORMAL, STATUS_ABSENT):
                status = STATUS_NORMAL
            members.append({
                "name": str(m.get("name", "") or ""),
                "task": str(m.get("task", "") or ""),
                "status": status,
            })
        return {
            "date": str(item.get("date", "")),
            "group_name": str(item.get("group_name", "") or ""),
            "auto_group_name": str(item.get("auto_group_name", "") or ""),
            "members": members,
            "profile": str(profile or ""),
        }

    def _load_history_file(self) -> List[Dict[str, Any]]:
        """读历史记录：插件目录优先，缺失时回退到外部备份副本。"""
        try:
            records = self._store.read_history()
        except Exception as e:
            logger.warning(f"[值日生] 读取历史记录失败: {e}")
            return []
        if not isinstance(records, list):
            return []
        return [
            self._sanitize_record(r)
            for r in records
            if self._is_valid_record(r)
        ]

    def _flush_history(self) -> None:
        """把 history 同步写入独立数据文件（原子替换），并留一份外部副本。"""
        try:
            if not self._store.write_history(self._history):
                logger.warning("[值日生] 历史记录写入失败")
        except Exception as e:
            logger.warning(f"[值日生] 历史记录写入失败: {e}")

    def _schedule_history_flush(self) -> None:
        self._history_timer.start(HISTORY_FLUSH_DELAY_MS)

    def _trim_history(self) -> None:
        if len(self._history) > HISTORY_LIMIT:
            self._history.sort(key=lambda r: r["date"])
            del self._history[: len(self._history) - HISTORY_LIMIT]

    def _migrate_legacy_history(self, plugin_id: str) -> bool:
        """从 configs.json 迁移 <=1.1.2 版本存放在注册模型中的 history。

        返回是否发现旧数据（调用方据此决定是否保存一次以瘦身 configs.json）。
        """
        self._history = self._load_history_file()

        old_cfg = self._read_legacy_plugin_config(plugin_id)
        legacy_raw = old_cfg.get("history") if isinstance(old_cfg.get("history"), list) else []

        legacy = [
            self._sanitize_record(r)
            for r in legacy_raw
            if self._is_valid_record(r)
        ]
        if not legacy:
            return False

        # 独立文件中的记录优先，旧 configs 数据按日期补全
        merged: Dict[str, Dict[str, Any]] = {r["date"]: r for r in legacy}
        for r in self._history:
            merged[r["date"]] = r
        self._history = sorted(merged.values(), key=lambda r: r["date"])
        self._trim_history()
        self._flush_history()
        return True

    def _tag_untagged_history(self) -> bool:
        """给没有 profile 标签的历史记录补上当前方案 id；返回是否有变更。"""
        if not self._history:
            return False
        active = getattr(self, "_active_profile_id", "")
        changed = False
        for r in self._history:
            if not r.get("profile"):
                r["profile"] = active
                changed = True
        if changed:
            self._schedule_history_flush()
        return changed

    def _ensure_today_record(
        self, today: date, auto_idx: int, group: DutyGroup
    ) -> Dict[str, Any]:
        """确保今日快照存在（纯内存操作，变更时防抖写入独立文件）。

        一天一条；手动换组后当日记录组名变化时重置考勤。
        不触碰注册模型、不写 configs.json、不触发 configChanged。
        """
        iso = today.isoformat()
        # 历史按方案隔离：同一天允许每个方案各有一条记录，按 (date, profile) 命中
        active = getattr(self, "_active_profile_id", "")
        record = next(
            (r for r in self._history
             if r["date"] == iso and r.get("profile", "") == active),
            None,
        )
        auto_name = (
            self._groups[auto_idx].name if self._groups else ""
        )

        if record is None:
            record = {
                "date": iso,
                "group_name": group.name,
                "auto_group_name": auto_name,
                "members": [
                    {"name": m.name, "task": m.task, "status": STATUS_NORMAL}
                    for m in group.members
                ],
                "profile": active,
            }
            self._history.append(record)
            self._trim_history()
            self._schedule_history_flush()
            return record

        changed = False
        if record["group_name"] != group.name:
            record["group_name"] = group.name
            record["members"] = [
                {"name": m.name, "task": m.task, "status": STATUS_NORMAL}
                for m in group.members
            ]
            changed = True
        if record["auto_group_name"] != auto_name:
            record["auto_group_name"] = auto_name
            changed = True
        if changed:
            self._schedule_history_flush()
        return record

    # ---------------------------------------------------------------- slots
    @Slot(result="QVariant")
    def get_today_duty(self) -> Dict[str, Any]:
        today = date.today()
        groups = self._groups
        found = self._actual_group_for_day(today)
        holiday = self._holiday_name(today)  # 今日假期名（空串=非假期），只查一次

        auto_idx = found[3] if found else 0
        result: Dict[str, Any] = {
            "rotationMode": self._rotation_mode,
            "periodNumber": (found[0] + 1) if found else 1,
            "totalGroups": len(groups),
            "autoIndex": auto_idx,
            "currentIndex": 0,
            "groupName": "未配置",
            "members": [],
            "date": today.isoformat(),
            "offset": self._manual_offset,
            "switched": False,
            "isHoliday": bool(holiday),
            "holidayName": holiday,
            "tomorrow": None,
            # 轮换步长：>1 时 periodNumber 表示「第几次值日」，
            # slotPosition 为本次值日中的第几个单位（1..slotDays）
            "slotDays": self._slot_days,
            "slotPosition": self._slot_progress(today)[0],
            # 临时任务调整（当轮有效）
            "taskSwapActive": False,
        }
        result.update(self._display_payload())

        if found:
            slots, idx, group, auto_idx, is_swap = found
            # 纯内存 + 独立文件防抖写；不调用 config.save()，不触发 configChanged
            record = self._ensure_today_record(today, auto_idx, group)
            statuses = (
                [m["status"] for m in record["members"]]
                if record["group_name"] == group.name
                else []
            )
            # 临时任务调整：只影响展示与提醒，历史记录仍按配置原样留存
            over = self._task_swap_map(slots, idx)
            result.update({
                "currentIndex": idx,
                "groupName": group.name,
                "switched": idx != auto_idx,
                "taskSwapActive": bool(over),
                "members": [
                    {
                        "name": m.name,
                        "task": over.get(i, m.task),
                        "origTask": m.task,
                        "swapped": i in over,
                        "status": statuses[i] if i < len(statuses) else STATUS_NORMAL,
                    }
                    for i, m in enumerate(group.members)
                ],
            })
            result["tomorrow"] = self._tomorrow_payload(today, idx)
        return result

    @Slot(result="QVariant")
    def get_groups(self) -> List[Dict[str, Any]]:
        return self._groups_payload()

    @Slot(str, str, "QVariant")
    def save_all(self, start_date: str, rotation_mode: str, data: Any) -> None:
        try:
            groups = self._parse_groups(self._coerce_data(data))

            start = str(start_date or "").strip()
            self._set_start_date(start if DATE_RE.fullmatch(start) else DEFAULT_START_DATE)
            self._rotation_mode = (
                rotation_mode if rotation_mode in VALID_MODES else MODE_WEEKLY
            )
            self._groups = groups
            self._slots_cache.clear()
            self._invalidate_holiday_cache()
            logger.info(
                f"[值日生] 保存成功：{len(groups)} 组, 模式={self._rotation_mode}, "
                f"起始日期={self._start_date}"
            )
            self._persist()
        except Exception:
            logger.exception("[值日生] 保存失败")

    @Slot(result=str)
    def get_start_date(self) -> str:
        return self._start_date

    @Slot(result=str)
    def get_rotation_mode(self) -> str:
        return self._rotation_mode

    @Slot(result=str)
    def get_weekend_mode(self) -> str:
        """工作日轮换的周末处理方式：merge / skip / each。"""
        return self._weekend_mode

    @Slot(str, result=bool)
    def save_weekend_mode(self, mode: str) -> bool:
        mode = str(mode or "").strip()
        if mode not in VALID_WEEKEND_MODES:
            logger.error(f"[值日生] 周末处理方式无效：{mode!r}")
            return False
        self._weekend_mode = mode
        self._slots_cache.clear()
        self._persist()
        logger.info(f"[值日生] 周末处理方式已保存：{mode}")
        return True

    @Slot(result="QVariant")
    def get_merge_pairs(self) -> List[Dict[str, str]]:
        """临时合并的日期对：[{"a": 日期A, "b": 日期B}]，每对合计 1 档。"""
        return self._merge_pairs_payload()

    @Slot(str, str, result=bool)
    def add_merge_pair(self, day_a: str, day_b: str) -> bool:
        """把两个日期绑定为一对，合计 1 档（任意两天，不限于相邻）。

        同一天只属于一对：新配对会顶掉两端已存在的旧配对。
        """
        a = str(day_a or "").strip()
        b = str(day_b or "").strip()
        if not (DATE_RE.fullmatch(a) and DATE_RE.fullmatch(b)):
            logger.error(f"[值日生] 临时合并日期无效：{a!r} / {b!r}")
            return False
        try:
            da, db = date.fromisoformat(a), date.fromisoformat(b)
        except ValueError:
            logger.error(f"[值日生] 临时合并日期不存在：{a!r} / {b!r}")
            return False
        if da == db:
            logger.error(f"[值日生] 临时合并不能是同一天：{a!r}")
            return False

        kept = [p for p in self._merge_pairs if a not in p and b not in p]
        pairs = self._parse_merge_pairs(kept + [(a, b)])
        if tuple(sorted((a, b))) not in pairs:
            logger.error(f"[值日生] 临时合并已达上限 {MERGE_PAIRS_LIMIT}")
            return False
        self._merge_pairs = pairs
        self._slots_cache.clear()
        self._persist()
        logger.info(f"[值日生] 临时合并已建立：{a} + {b} 计 1 档")
        return True

    @Slot(str, result=bool)
    def remove_merge_pair(self, day: str) -> bool:
        """取消某日所在的临时合并配对。"""
        day = str(day or "").strip()
        if not DATE_RE.fullmatch(day):
            logger.error(f"[值日生] 临时合并日期无效：{day!r}")
            return False
        kept = [p for p in self._merge_pairs if day not in p]
        if len(kept) == len(self._merge_pairs):
            return True  # 本来就没有配对，视为已取消
        self._merge_pairs = kept
        self._slots_cache.clear()
        self._persist()
        logger.info(f"[值日生] 临时合并已取消：{day}")
        return True

    @Slot(result=int)
    def get_slot_days(self) -> int:
        """轮换步长：每 N 个轮换单位（天/周）算一次值日。"""
        return self._slot_days

    @Slot(int, result=bool)
    def save_slot_days(self, value: int) -> bool:
        """设置轮换步长（如 2 = 两天算一次值日）。越界/非法值直接拒绝。"""
        if isinstance(value, bool) or not isinstance(value, int):
            try:
                value = int(str(value).strip())
            except (ValueError, TypeError):
                logger.error(f"[值日生] 轮换步长无效：{value!r}")
                return False
        if not SLOT_DAYS_MIN <= value <= SLOT_DAYS_MAX:
            logger.error(f"[值日生] 轮换步长越界：{value}")
            return False
        if value != self._slot_days:
            self._slot_days = value
            self._slots_cache.clear()
            self._persist()
            logger.info(f"[值日生] 轮换步长已保存：每 {value} 个单位换一次")
        return True

    # --------------------------------------------------------- display
    @Slot(result="QVariant")
    def get_display_settings(self) -> Dict[str, Any]:
        return self._display_payload()

    @Slot(bool, bool, bool, bool, int, int, int, int, str, str, bool, result=bool)
    def save_display_settings(
        self,
        show_group: bool,
        show_name: bool,
        show_task: bool,
        show_meta: bool,
        font_group: int,
        font_meta: int,
        font_name: int,
        font_task: int,
        member_layout: str,
        pair_style: str,
        show_tomorrow: bool,
    ) -> bool:
        """保存显示设置到插件私有文件。滑块拖动时高频调用：
        内存即时更新（实时预览），写盘防抖 400ms 合并，不触碰核心配置。"""
        # 以当前值为底（非法枚举回退当前值而非默认值），统一走归一化
        raw = dict(self._settings)
        raw.update({
            "show_group": bool(show_group),
            "show_name": bool(show_name),
            "show_task": bool(show_task),
            "show_meta": bool(show_meta),
            "font_group": font_group,
            "font_meta": font_meta,
            "font_name": font_name,
            "font_task": font_task,
            "member_layout": member_layout,
            "pair_style": pair_style,
            "show_tomorrow": bool(show_tomorrow),
        })
        self._settings = self._normalize_settings(raw, base=self._settings)
        self._emit_duty_changed()
        self._schedule_config_flush()
        return True

    @Slot()
    def prev_group(self) -> None:
        if self._groups:
            self._manual_offset -= 1
            self._persist()

    @Slot()
    def next_group(self) -> None:
        if self._groups:
            self._manual_offset += 1
            self._persist()

    @Slot()
    def reset_group(self) -> None:
        self._manual_offset = 0
        self._persist()

    # -------------------------------------------------------------- holidays
    @Slot(result="QVariant")
    def get_holidays(self) -> List[Dict[str, Any]]:
        return self._holidays_payload()

    @Slot("QVariant", result=bool)
    def save_holidays(self, data: Any) -> bool:
        try:
            normalized = self._parse_holidays(self._coerce_data(data))
            self._holidays = normalized
            self._slots_cache.clear()
            self._invalidate_holiday_cache()
            logger.info(f"[值日生] 假期已保存：{len(normalized)} 个时间段")
            self._persist()
            return True
        except Exception as e:
            logger.error(f"[值日生] 假期保存失败: {e}")
            return False

    # --------------------------------------------------------- attendance
    @Slot(str, int, str, result=bool)
    def set_member_status(self, day: str, member_index: int, status: str) -> bool:
        if status not in (STATUS_NORMAL, STATUS_ABSENT):
            return False
        # 历史按方案隔离：按 (date, profile) 命中当前方案的当日记录
        active = getattr(self, "_active_profile_id", "")
        record = next(
            (r for r in self._history
             if r["date"] == day and r.get("profile", "") == active),
            None,
        )
        if record is None or not (0 <= member_index < len(record["members"])):
            return False
        record["members"][member_index]["status"] = status
        logger.info(
            f"[值日生] 考勤已记录：{day} "
            f"{record['members'][member_index]['name']} -> {status}"
        )
        # 只写独立 history 文件，不触发 configs.json 全量保存
        self._schedule_history_flush()
        self._emit_duty_changed()
        return True

    def _records_for_active(self) -> List[Dict[str, Any]]:
        """当前方案的考勤记录（历史按方案隔离，旧记录 profile 为 ""）。

        getattr 兜底：测试桩可能用 object.__new__ 构造实例而没有
        _active_profile_id 属性，此时 profile 为空的记录视为当前方案。
        """
        active = getattr(self, "_active_profile_id", "")
        return [r for r in self._history if r.get("profile", "") == active]

    @Slot(result="QVariant")
    def get_stats(self) -> Dict[str, Any]:
        per_person: Dict[str, Dict[str, Any]] = {}

        records = sorted(self._records_for_active(), key=lambda r: r["date"])
        # 按人统计必须遍历全部记录；但「最近记录」只取末 15 条，
        # 所以成员明细只为这 15 条构建——旧实现给每条记录都建一份，
        # 400 天 × 数名成员里 96% 的字典刚建完就被丢掉。
        for r in records:
            seen = set()
            for m in r["members"]:
                if not m["name"] or m["name"] in seen:
                    continue
                seen.add(m["name"])
                entry = per_person.setdefault(m["name"], {
                    "name": m["name"],
                    "count": 0, "absent": 0,
                })
                entry["count"] += 1
                if m["status"] == STATUS_ABSENT:
                    entry["absent"] += 1

        recent: List[Dict[str, Any]] = [
            {
                "date": r["date"],
                "groupName": r["group_name"],
                "switched": (
                    bool(r["auto_group_name"])
                    and r["group_name"] != r["auto_group_name"]
                ),
                "members": [
                    {"name": m["name"], "task": m["task"], "status": m["status"]}
                    for m in r["members"]
                ],
            }
            for r in records[-15:][::-1]
        ]

        rows = sorted(
            per_person.values(),
            key=lambda e: (-e["count"], e["name"]),
        )
        return {
            "days": len(records),
            "rows": rows,
            "recent": recent[-15:][::-1],
            "byWeek": self._stats_by_week(records),
            "byGroup": self._stats_by_group(records),
        }

    # 周数上限：图表只看最近这么多周，历史再长也不会把界面撑爆
    STATS_WEEKS_LIMIT = 12

    @staticmethod
    def _record_absent(record: Dict[str, Any]) -> int:
        """该日记录的请假人次（无姓名成员的记录不计）。"""
        return sum(
            1 for m in record.get("members", [])
            if m.get("name") and m.get("status") == STATUS_ABSENT
        )

    def _stats_by_week(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """按自然周（周一起）聚合：最近 STATS_WEEKS_LIMIT 周的值日天数与请假人次。"""
        buckets: Dict[str, Dict[str, Any]] = {}
        for r in records:
            try:
                day = date.fromisoformat(r["date"])
            except (ValueError, TypeError):
                continue  # 脏日期不参与图表
            monday = day - timedelta(days=day.weekday())
            slot = buckets.setdefault(monday.isoformat(), {
                "label": f"{monday.month}/{monday.day}",
                "count": 0,
                "absent": 0,
            })
            slot["count"] += 1
            slot["absent"] += self._record_absent(r)
        return [buckets[k] for k in sorted(buckets)[-self.STATS_WEEKS_LIMIT:]]

    def _stats_by_group(self, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """按值日组聚合：各组值日天数与请假人次，按次数降序。"""
        buckets: Dict[str, Dict[str, Any]] = {}
        for r in records:
            name = r.get("group_name") or "（未命名组）"
            slot = buckets.setdefault(name, {"name": name, "count": 0, "absent": 0})
            slot["count"] += 1
            slot["absent"] += self._record_absent(r)
        return sorted(buckets.values(), key=lambda e: (-e["count"], e["name"]))

    @Slot()
    def clear_history(self) -> None:
        # 多方案下只清当前方案的记录，其他方案的历史不受影响
        active = getattr(self, "_active_profile_id", "")
        self._history = [
            r for r in self._history if r.get("profile", "") != active
        ]
        self._history_timer.stop()
        self._flush_history()
        logger.info("[值日生] 历史记录已清空")
        self._emit_duty_changed()

    # -------------------------------------------------------- duty profiles
    @Slot(result="QVariant")
    def get_profiles(self) -> Dict[str, Any]:
        return {
            "active": self._active_profile_id,
            "items": [
                {"id": p.get("id", ""), "name": p.get("name", "")}
                for p in self._profiles
            ],
        }

    @Slot(str, result=bool)
    def switch_profile(self, pid: str) -> bool:
        """切换值日方案：当前运行时写回原方案条目，再装载目标方案。

        _apply_config 内部统一失效 _slots_cache 与假期/合并缓存；
        _units_memo / _merge_* 的 key 含轮换指纹，配置变化自动失效。
        """
        pid = str(pid or "")
        if not any(p.get("id") == pid for p in self._profiles):
            return False
        if pid == self._active_profile_id:
            return True
        self._sync_active_profile()
        self._active_profile_id = pid
        target = next(p for p in self._profiles if p.get("id") == pid)
        self._apply_config(dict(target))
        logger.info(f"[值日生] 已切换值日方案：{target.get('name', '')}")
        self._schedule_config_flush()
        self._emit_duty_changed()
        return True

    @Slot(str, bool, result=str)
    def add_profile(self, name: str, copy_current: bool) -> str:
        """新增方案（默认复制当前方案的组员/轮换/假期），返回新方案 id。"""
        if copy_current:
            base = self._build_config_payload()
            base.pop("settings", None)
        else:
            base = {
                "groups": [dict(g) for g in DEFAULT_GROUPS_RAW],
                "start_date": DEFAULT_START_DATE,
                "rotation_mode": MODE_WEEKLY,
            }
        pid = self._new_profile_id()
        clean = str(name or "").strip()[:30] or f"方案{len(self._profiles) + 1}"
        entry: Dict[str, Any] = {"id": pid, "name": clean}
        entry.update(base)
        self._profiles.append(entry)
        logger.info(f"[值日生] 新增值日方案：{clean}")
        self.switch_profile(pid)
        return pid

    @Slot(str, str, result=bool)
    def rename_profile(self, pid: str, name: str) -> bool:
        pid = str(pid or "")
        clean = str(name or "").strip()[:30]
        if not clean:
            return False
        for p in self._profiles:
            if p.get("id") == pid:
                p["name"] = clean
                self._schedule_config_flush()
                logger.info(f"[值日生] 方案已重命名为：{clean}")
                return True
        return False

    @Slot(str, result=bool)
    def delete_profile(self, pid: str) -> bool:
        """删除方案（最后一个不可删），其考勤历史一并删除，不可恢复。"""
        pid = str(pid or "")
        if len(self._profiles) <= 1:
            return False
        idx = next(
            (i for i, p in enumerate(self._profiles) if p.get("id") == pid), -1
        )
        if idx < 0:
            return False
        removed = self._profiles.pop(idx)
        # 连带删除该方案的考勤历史（历史按方案隔离）
        self._history = [
            r for r in self._history if r.get("profile", "") != pid
        ]
        logger.info(f"[值日生] 已删除值日方案：{removed.get('name', '')}")
        if self._active_profile_id == pid and self._profiles:
            first = self._profiles[0]
            self._active_profile_id = first.get("id", "")
            self._apply_config(dict(first))
        self._schedule_config_flush()
        self._schedule_history_flush()
        self._emit_duty_changed()
        return True

    # ------------------------------------------------------- history browse
    @Slot(result="QVariant")
    def get_history_overview(self) -> Dict[str, Any]:
        """历史浏览页的概览：可用月份、出现过的成员（限当前方案）。"""
        records = self._records_for_active()
        months: set = set()
        for r in records:
            try:
                months.add(date.fromisoformat(str(r.get("date", ""))).strftime("%Y-%m"))
            except ValueError:
                continue  # 脏日期不进月份列表
        names = sorted({
            m.get("name", "") for r in records for m in r.get("members", [])
            if m.get("name")
        })
        return {"months": sorted(months), "members": names, "total": len(records)}

    @Slot(str, result="QVariant")
    def get_history_month(self, month: str) -> Dict[str, Any]:
        """某月（YYYY-MM）的历史记录，按日期升序；结构对齐 get_stats 的 recent。"""
        month = str(month or "").strip()
        if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month):
            return {"records": []}
        picked = sorted(
            (r for r in self._records_for_active()
             if str(r.get("date", "")).startswith(month)),
            key=lambda r: r["date"],
        )
        return {"records": [
            {
                "date": r["date"],
                "groupName": r["group_name"],
                "switched": (
                    bool(r["auto_group_name"])
                    and r["group_name"] != r["auto_group_name"]
                ),
                "members": [
                    {"name": m["name"], "task": m["task"], "status": m["status"]}
                    for m in r["members"]
                ],
            }
            for r in picked
        ]}

    # ------------------------------------------------------------ reminder
    def _register_notifier(self) -> None:
        """注册系统通知提供者；核心不支持 notification API 时静默降级。"""
        if self.pid is None:
            return
        try:
            self._notifier = self.api.notification.register_provider(
                f"{self.pid}.reminder",
                name="值日提醒",
                icon="ic_fluent_alert_20_regular",
                use_system_notify=True,
            )
        except Exception as e:
            self._notifier = None
            logger.warning(f"[值日生] 当前版本不支持通知提醒：{e}")

    def _duty_brief(self, day: date) -> Optional[tuple]:
        """某日提醒文案：(组名, 成员一行文本)；无分组返回 None。"""
        found = self._actual_group_for_day(day)
        if found is None:
            return None
        slots, idx, group = found[0], found[1], found[2]
        over = self._task_swap_map(slots, idx)
        return group.name, self._member_line(group, over=over)

    def _fire_reminder(self, day: date) -> bool:
        if self._notifier is None:
            return False
        brief = self._duty_brief(day)
        if brief is None:
            return False
        group_name, members_text = brief
        lines = [members_text]
        holiday = self._holiday_name(day)  # 同时得到是否假期与名称，只扫一次
        if holiday:
            lines.append(f"今天是{holiday}，请留意值日安排")
        self._notifier.push(
            level=REMINDER_PUSH_LEVEL,
            title=f"今日值日生 · {group_name}",
            message="\n".join(lines),
            duration=REMINDER_DURATION_MS,
            closable=True,
        )
        logger.info(f"[值日生] 已推送值日提醒：{day} {group_name}")
        return True

    def _check_reminder(self) -> None:
        """20s 轮询：进入设定时间的宽限窗口且当天未推送过则发一次。

        用「当前时间 >= 设定时间且仍在宽限窗口内」替代精确分钟匹配，
        避免该分钟内程序被挂起/阻塞导致当天提醒永久丢失；
        窗口外（如中午才启动程序）视为过期，不补推旧提醒。
        """
        s = self._settings
        if not s["reminder_enabled"] or self._notifier is None:
            return
        now = datetime.now()
        today_iso = now.date().isoformat()
        if self._reminder_fired_date == today_iso:
            return
        try:
            hh, mm = s["reminder_time"].split(":")
            target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        except ValueError:
            return
        late_min = (now - target).total_seconds() / 60.0
        if late_min < 0 or late_min > REMINDER_GRACE_MIN:
            return
        if s["reminder_skip_holiday"] and self._is_holiday(now.date()):
            # 假期跳过，同样标记当日已处理，避免窗口内重复检查
            self._reminder_fired_date = today_iso
            return
        try:
            if self._fire_reminder(now.date()):
                self._reminder_fired_date = today_iso
        except Exception as e:
            logger.warning(f"[值日生] 值日提醒推送失败：{e}")

    @Slot(result="QVariant")
    def get_reminder_settings(self) -> Dict[str, Any]:
        s = self._settings
        return {
            "enabled": s["reminder_enabled"],
            "time": s["reminder_time"],
            "skipHoliday": s["reminder_skip_holiday"],
            "supported": self._notifier is not None,
        }

    @Slot(bool, str, bool, result=bool)
    def save_reminder_settings(
        self, enabled: bool, time_str: str, skip_holiday: bool
    ) -> bool:
        try:
            time_str = str(time_str or "").strip()
            if not REMINDER_TIME_RE.fullmatch(time_str):
                logger.error(f"[值日生] 提醒时间格式无效：{time_str!r}")
                return False
            self._settings["reminder_enabled"] = bool(enabled)
            self._settings["reminder_time"] = time_str
            self._settings["reminder_skip_holiday"] = bool(skip_holiday)
            # 让修改后的时间在当天即可生效
            self._reminder_fired_date = ""
            self._schedule_config_flush()
            logger.info(
                f"[值日生] 提醒设置已保存：启用={self._settings['reminder_enabled']}, "
                f"时间={time_str}, 假期跳过={self._settings['reminder_skip_holiday']}"
            )
            return True
        except Exception as e:
            logger.error(f"[值日生] 提醒设置保存失败: {e}")
            return False

    @Slot(result="QVariant")
    def test_reminder(self) -> Dict[str, Any]:
        if self._notifier is None:
            return {"ok": False, "msg": "当前 Class Widgets 版本不支持通知"}
        try:
            ok = self._fire_reminder(date.today())
            return (
                {"ok": True, "msg": "已推送测试提醒，请注意查看通知"}
                if ok else {"ok": False, "msg": "暂无值日分组"}
            )
        except Exception as e:
            logger.error(f"[值日生] 测试提醒失败: {e}")
            return {"ok": False, "msg": str(e)}

    # ------------------------------------------------- 备用更新服务
    @staticmethod
    def _version_key(version: str) -> tuple:
        """把版本串解析成可比较的元组：'1.9.10' -> (1, 9, 10)。

        必须按数字分段比较：字符串比较会把 '1.9.10' 判成小于 '1.9.9'。
        非数字段（如 1.10.0-beta.2 的 beta）按 0 处理并排在正式版之后。
        """
        head, _, tail = str(version or "").strip().lstrip("vV").partition("-")
        nums = []
        for part in head.split("."):
            try:
                nums.append(int(part))
            except ValueError:
                break
        # 有预发布后缀的版本视为「低于同号正式版」
        return (tuple(nums) or (0,), 0 if tail else 1)

    @classmethod
    def _is_newer(cls, latest: str, current: str) -> bool:
        a = cls._version_key(latest)
        b = cls._version_key(current)
        length = max(len(a[0]), len(b[0]))
        pa = a[0] + (0,) * (length - len(a[0]))
        pb = b[0] + (0,) * (length - len(b[0]))
        return (pa, a[1]) > (pb, b[1])

    @staticmethod
    def _extract_update(payload: Any) -> tuple:
        """从更新源响应里取出 (版本, 下载直链, 展示页)。

        同时兼容两类响应：
          - GitHub Release API：{tag_name, html_url, assets:[{browser_download_url}]}
          - 通用 JSON：{version, download, page}
        """
        if not isinstance(payload, dict):
            return "", "", ""
        version = str(payload.get("tag_name") or payload.get("version") or "")
        version = version.strip().lstrip("vV")
        download = str(payload.get("download") or "")
        page = str(payload.get("page") or payload.get("html_url") or "")
        for asset in payload.get("assets") or []:
            if not isinstance(asset, dict):
                continue
            url = str(asset.get("browser_download_url") or "")
            if url.endswith(".cwplugin"):
                download = url
                break
            if not download and url:
                download = url
        if not page and download:
            page = download
        return version, download, page

    @staticmethod
    def _parse_source_list(raw: Any) -> List[str]:
        """把用户填的备用地址拆成有序、去重的 http/https 列表。

        支持换行 / 逗号 / 顿号分隔；非法项直接丢弃，不影响其余地址。
        """
        text = str(raw or "")
        parts = text.replace(",", "\n").replace("、", "\n").split("\n")
        out: List[str] = []
        for part in parts:
            url = part.strip()
            if not url or url in out:
                continue
            if url.lower().startswith(("http://", "https://")):
                out.append(url)
        return out

    def _candidate_sources(self) -> List[str]:
        """本次要依次尝试的更新源：用户填的在前，内置源兜底。

        单个地址不通时会自动试下一个（官方广场/网络抖动时用户体验差别很大）。
        """
        out = self._parse_source_list(self._settings.get("update_source"))
        for url in BUILTIN_UPDATE_SOURCES:
            if url not in out:
                out.append(url)
        return out

    def _update_source_url(self) -> str:
        """主更新源（第一个候选），仅用于展示。"""
        sources = self._candidate_sources()
        return sources[0] if sources else ""

    def _auto_check_update(self) -> None:
        """启动后的延迟自动检查（只查一次，且用户开了开关才查）。"""
        if self._settings.get("update_auto") and self._update_state["status"] != "checking":
            self.check_update()

    @Slot(result=bool)
    def check_update(self) -> bool:
        """检查更新；所有候选源依次尝试，请求放到后台线程，绝不阻塞 UI。"""
        if self._update_state["status"] == "checking":
            return False
        self._update_cancelled.clear()
        self._update_state = {
            "status": "checking", "latest": "", "current": self.current_version(),
            "download": "", "page": "", "msg": "", "source": "", "tried": 0,
        }
        threading.Thread(target=self._fetch_update, daemon=True).start()
        return True

    def _probe_source(self, url: str) -> Dict[str, Any]:
        """试一个更新源。返回单源结论，绝不抛异常。

        ok=True 表示成功读到版本号（无论是否比当前版本新）；
        ok=False 时 error 里是可读的原因，供汇总成最终提示。
        """
        import urllib.error
        import urllib.request

        result: Dict[str, Any] = {"ok": False, "version": "", "download": "",
                                  "page": "", "error": ""}
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "cw2-duty-plugin",
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(req, timeout=UPDATE_TIMEOUT_SEC) as resp:
                raw = resp.read(512_000)  # 限流：更新源不该返回巨大的包
            version, download, page = self._extract_update(json.loads(raw.decode("utf-8")))
            if not version:
                result["error"] = "没有返回可识别的版本号"
                return result
            result.update({"ok": True, "version": version,
                           "download": download, "page": page})
        except urllib.error.HTTPError as e:
            result["error"] = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError) as e:
            result["error"] = f"连接失败：{getattr(e, 'reason', e)}"
        except (ValueError, OSError) as e:
            result["error"] = f"响应无法解析：{e}"
        except Exception as e:  # 兜底：网络栈可能抛出任何东西
            logger.warning(f"[值日生] 检查更新异常（{url}）：{e}")
            result["error"] = f"检查失败：{e}"
        return result

    def _fetch_update(self) -> None:
        """后台线程：依次尝试所有候选源，第一个成功的说了算。

        全部失败时把每个源的原因都列出来，而不是只报最后一个 ——
        「两个地址都不通」和「地址填错了」需要看到的线索完全不同。
        """
        current = self.current_version()
        failures: List[str] = []
        tried = 0
        state: Dict[str, Any] = {
            "status": "error", "latest": "", "current": current,
            "download": "", "page": "", "msg": "", "source": "", "tried": 0,
        }
        for url in self._candidate_sources():
            if self._update_cancelled.is_set():
                logger.info("[值日生] 插件已卸载，中止更新检查")
                return
            tried += 1
            got = self._probe_source(url)
            if got["ok"]:
                state.update({
                    "latest": got["version"], "download": got["download"],
                    "page": got["page"], "source": url, "tried": tried,
                    "status": ("available" if self._is_newer(got["version"], current)
                               else "latest"),
                    "msg": "",
                })
                if tried > 1:
                    logger.info(
                        f"[值日生] 前 {tried - 1} 个更新源不可用，已改用：{url}"
                    )
                break
            failures.append(f"{url}（{got['error']}）")
        else:
            state["msg"] = ("所有更新源都不可用：" + "；".join(failures)
                            if failures else "没有配置任何可用的更新源")

        self._update_state = state
        # 必须在持有 self 的前提下先看取消标志：线程回来时插件可能已卸载，
        # 那时 self 对应的 C++ QObject 已销毁，emit 会直接崩掉整个宿主。
        if self._update_cancelled.is_set():
            logger.info("[值日生] 插件已卸载，丢弃本次更新检查结果")
            return
        # 直接 emit，而不是 QTimer.singleShot(0, ...)：
        # 后者在没有事件循环的线程里调用**永远不会触发**（已实测），
        # 结果就是界面永远停在「检查中…」。QObject 信号从工作线程发出时，
        # Qt 会按 AutoConnection 自动排队投递回主线程。
        self.updateReady.emit()

    @Slot(result="QVariant")
    def get_update_state(self) -> Dict[str, Any]:
        """当前更新状态；界面只读，不再发请求。"""
        s = dict(self._update_state)
        s["sources"] = self._candidate_sources()
        s["source"] = s.get("source") or (s["sources"][0] if s["sources"] else "")
        # configured 是用户实际填了什么（供输入框回填），与「本次命中哪个源」区分开
        s["configured"] = self._settings.get("update_source") or ""
        s["auto"] = bool(self._settings.get("update_auto"))
        s["builtin"] = not self._parse_source_list(self._settings.get("update_source"))
        return s

    @Slot(result=bool)
    def open_update_link(self) -> bool:
        """用系统默认浏览器打开下载/详情页。"""
        link = self._update_state.get("download") or self._update_state.get("page")
        if not link:
            return False
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            ok = QDesktopServices.openUrl(QUrl(link))
            logger.info(f"[值日生] 打开更新链接：{link}（{ok}）")
            return bool(ok)
        except Exception as e:
            logger.error(f"[值日生] 打开更新链接失败: {e}")
            return False

    @Slot(bool, str, result=bool)
    def save_update_settings(self, auto: bool, source: str) -> bool:
        """保存备用更新设置；source 非法（非 http/https）时拒绝。"""
        raw = dict(self._settings)
        raw["update_auto"] = bool(auto)
        raw["update_source"] = str(source or "").strip()
        self._settings = self._normalize_settings(raw, base=self._settings)
        self._schedule_config_flush()
        logger.info(
            f"[值日生] 更新设置已保存：自动={self._settings['update_auto']}, "
            f"备用源={self._settings['update_source'] or '（内置）'}"
        )
        return True

    @Slot(result=str)
    def current_version(self) -> str:
        # 启动时已从 cwplugin.json 读过一次，这里直接返回常量：
        # 避免每次检查都在（可能是后台线程里）重复读磁盘，
        # 也确保它永远不会抛异常把状态机卡在 checking。
        return _PLUGIN_VERSION

    # -------------------------------------------------------- import/export
    @Slot(str, result="QVariant")
    def export_config(self, path: str) -> Dict[str, Any]:
        """把分组、轮换、假期导出为 JSON 文件（不含 manual_offset / history）。"""
        try:
            path = os.path.expanduser(path.strip())
            if not path:
                return {"ok": False, "msg": "路径不能为空"}

            data = {
                "groups": self._groups_payload(),
                "start_date": self._start_date,
                "rotation_mode": self._rotation_mode,
                "weekend_mode": self._weekend_mode,
                "slot_days": self._slot_days,
                "merge_pairs": self._merge_pairs_payload(),
                "holidays": self._holidays_payload(),
            }

            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            logger.info(f"[值日生] 配置已导出到 {path}")
            return {"ok": True, "msg": path}
        except Exception as e:
            logger.error(f"[值日生] 导出失败: {e}")
            return {"ok": False, "msg": str(e)}

    @Slot(str, result="QVariant")
    def import_config(self, path: str) -> Dict[str, Any]:
        """从 JSON 文件导入分组、轮换、假期。"""
        try:
            path = os.path.expanduser(path.strip())
            if not path or not os.path.isfile(path):
                return {"ok": False, "msg": "文件不存在"}

            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                return {"ok": False, "msg": "格式无效：根对象不是字典"}

            groups = self._parse_groups(data.get("groups"))
            holidays = self._parse_holidays(data.get("holidays", []))

            start = str(data.get("start_date", "") or "").strip()
            if DATE_RE.fullmatch(start):
                self._set_start_date(start)
            mode = str(data.get("rotation_mode", "") or "")
            if mode in VALID_MODES:
                self._rotation_mode = mode
            wm = str(data.get("weekend_mode", "") or "")
            if wm in VALID_WEEKEND_MODES:
                self._weekend_mode = wm
            self._slot_days = self._clamp_slot_days(data.get("slot_days"))
            self._merge_pairs = self._parse_merge_pairs(data.get("merge_pairs"))
            self._groups = groups
            self._holidays = holidays
            self._manual_offset = 0
            self._temp_swaps = {}
            self._task_swaps = {}
            self._slots_cache.clear()
            self._invalidate_holiday_cache()

            logger.info(
                f"[值日生] 配置已导入：{len(groups)} 组, {len(holidays)} 个假期, "
                f"模式={self._rotation_mode}, 起始={self._start_date}"
            )
            self._persist()
            return {"ok": True, "msg": f"导入成功：{len(groups)} 组, {len(holidays)} 个假期"}
        except Exception as e:
            logger.error(f"[值日生] 导入失败: {e}")
            return {"ok": False, "msg": str(e)}

    # ----------------------------------------------------- backup / restore
    @Slot(str, bool, bool, bool, bool, result="QVariant")
    def export_backup(
        self, path: str, include_display: bool, include_people: bool,
        include_rotation: bool, include_history: bool,
    ) -> Dict[str, Any]:
        """按勾选分节导出完整备份（JSON），分节结构见 import_backup。"""
        try:
            path = os.path.expanduser(path.strip())
            if not path:
                return {"ok": False, "msg": "路径不能为空"}

            sections: Dict[str, Any] = {}
            if include_display:
                sections["display"] = dict(self._settings)
            if include_people:
                # 2.0.0 起人员设置是「一整套值日方案」，必须整份备份；
                # 只存活动方案的话，恢复后其余方案会连同人员一起丢失。
                self._sync_active_profile()
                sections["profiles"] = {
                    "active": self._active_profile_id,
                    "items": [dict(p) for p in self._profiles],
                }
                sections["groups"] = self._groups_payload()
            if include_rotation:
                sections["rotation"] = {
                    "start_date": self._start_date,
                    "rotation_mode": self._rotation_mode,
                    "weekend_mode": self._weekend_mode,
                    "slot_days": self._slot_days,
                    "merge_pairs": self._merge_pairs_payload(),
                    "holidays": self._holidays_payload(),
                    "temp_swaps": dict(self._temp_swaps),
                    "task_swaps": self._task_swaps_payload(),
                }
            if include_history:
                sections["history"] = self._history
            if not sections:
                return {"ok": False, "msg": "请至少勾选一项备份内容"}

            payload = {"type": "duty_backup", "version": 1, "sections": sections}
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)

            logger.info(f"[值日生] 备份已导出到 {path}")
            return {"ok": True, "msg": path}
        except Exception as e:
            logger.error(f"[值日生] 备份导出失败: {e}")
            return {"ok": False, "msg": str(e)}

    @Slot(str, bool, bool, bool, bool, result="QVariant")
    def import_backup(
        self, path: str, include_display: bool, include_people: bool,
        include_rotation: bool, include_history: bool,
    ) -> Dict[str, Any]:
        """从备份文件按勾选分节恢复；兼容旧版 export_config 平铺格式。"""
        try:
            path = os.path.expanduser(path.strip())
            if not path or not os.path.isfile(path):
                return {"ok": False, "msg": "文件不存在"}

            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"ok": False, "msg": "格式无效：根对象不是字典"}

            if data.get("type") == "duty_backup" and isinstance(data.get("sections"), dict):
                sections = data["sections"]
            else:
                # 旧版平铺格式：groups/start_date/rotation_mode/holidays
                sections = {
                    "groups": data.get("groups"),
                    "rotation": {
                        "start_date": data.get("start_date", ""),
                        "rotation_mode": data.get("rotation_mode", ""),
                        "weekend_mode": data.get("weekend_mode", ""),
                        "slot_days": data.get("slot_days", ""),
                        "merge_pairs": data.get("merge_pairs", []),
                        "holidays": data.get("holidays", []),
                    },
                }

            applied: List[str] = []
            if include_display and isinstance(sections.get("display"), dict):
                self._settings = self._normalize_settings(
                    sections["display"], base=self._settings
                )
                applied.append("界面设置")

            if include_people and isinstance(sections.get("groups"), list):
                # 2.0.0 的备份带整份方案列表：有就整份恢复（活动方案的成员
                # 已经在方案条目里，不必再单独套用），没有则退回旧的单方案行为。
                raw_profiles = sections.get("profiles")
                items = raw_profiles.get("items") if isinstance(raw_profiles, dict) else None
                profiles = self._parse_profiles(items)
                if profiles:
                    active = str(raw_profiles.get("active", "") or "")
                    if not any(p["id"] == active for p in profiles):
                        active = profiles[0]["id"]
                    self._profiles = profiles
                    self._active_profile_id = active
                    target = next(p for p in profiles if p["id"] == active)
                    self._apply_config(dict(target))
                    applied.append(f"值日方案（{len(profiles)} 套）")
                else:
                    self._groups = self._parse_groups(sections["groups"])
                    applied.append(f"人员设置（{len(self._groups)} 组）")

            rot = sections.get("rotation")
            if include_rotation and isinstance(rot, dict):
                start = str(rot.get("start_date", "") or "").strip()
                if DATE_RE.fullmatch(start):
                    self._set_start_date(start)
                mode = str(rot.get("rotation_mode", "") or "")
                if mode in VALID_MODES:
                    self._rotation_mode = mode
                wm = str(rot.get("weekend_mode", "") or "")
                if wm in VALID_WEEKEND_MODES:
                    self._weekend_mode = wm
                if "slot_days" in rot:
                    self._slot_days = self._clamp_slot_days(rot.get("slot_days"))
                self._merge_pairs = self._parse_merge_pairs(rot.get("merge_pairs"))
                self._holidays = self._parse_holidays(rot.get("holidays", []))
                self._temp_swaps = self._parse_temp_swaps(rot.get("temp_swaps"))
                self._task_swaps = self._parse_task_swaps(rot.get("task_swaps"))
                applied.append("轮换配置及方式")

            if include_history and isinstance(sections.get("history"), list):
                imported = [
                    # 无 profile 标签的旧备份记录挂到当前方案名下
                    self._sanitize_record(r, profile=getattr(self, "_active_profile_id", ""))
                    for r in sections["history"]
                    if self._is_valid_record(r)
                ]
                # 只替换当前方案的记录，其他方案的历史保留
                active = getattr(self, "_active_profile_id", "")
                kept = [
                    r for r in self._history if r.get("profile", "") != active
                ]
                self._history = kept + imported
                self._trim_history()
                self._flush_history()
                applied.append(f"请假记录（{len(imported)} 天）")

            if not applied:
                return {"ok": False, "msg": "备份中没有可导入的所选内容"}

            self._slots_cache.clear()
            self._invalidate_holiday_cache()
            self._persist()
            logger.info(f"[值日生] 备份导入完成：{'、'.join(applied)}")
            return {"ok": True, "msg": "已导入：" + "、".join(applied)}
        except Exception as e:
            logger.error(f"[值日生] 备份导入失败: {e}")
            return {"ok": False, "msg": str(e)}

    # ----------------------------------------------------- schedule export
    WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    MODE_LABELS = {
        MODE_WEEKLY: "按周轮换",
        MODE_DAILY: "每天轮换",
        MODE_WORKDAY: "工作日轮换",
    }
    SCHEDULE_MAX_WEEKS = 26

    def _desktop_dir(self) -> Path:
        """导出目录：优先系统桌面，取不到时回退用户主目录。"""
        try:
            from PySide6.QtCore import QStandardPaths

            location = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DesktopLocation
            )
            if location:
                return Path(location)
        except Exception:
            pass
        return Path.home()

    def _schedule_note(self, day: date, partner: str = "") -> str:
        """排班行的备注文本（值日表导出、排班速查、日历导出共用）。"""
        holiday = self._holiday_name(day)
        if holiday:
            note = f"假期：{holiday}"
        elif day.weekday() >= 5:
            note = "周末"
        else:
            note = ""
        if partner:
            note = f"{note} · 与 {partner} 合并计 1 档" if note else f"与 {partner} 合并计 1 档"
        return note

    def _build_schedule_rows(
        self, start_day: date, weeks: int
    ) -> List[Dict[str, str]]:
        """逐日生成排班行，轮换结果与 widget 完全一致（含手动换组偏移）。"""
        groups = self._groups
        offset = self._manual_offset
        step = self._slot_days
        span = weeks * 7
        # 一次前向扫描算完全部档数（旧实现每天各从起始日重算一遍）
        series = self._units_series(start_day, span)
        partner_map = self._merge_partner_map()
        # 成员行文本只有 len(groups) 种取值，预生成一次，
        # 避免 182 天 × N 名成员反复做同样的字符串拼接
        member_lines = [self._member_line(g, empty_text="（无成员）") for g in groups]
        one = timedelta(days=1)

        rows: List[Dict[str, str]] = []
        day = start_day
        for k in range(span):
            units = series[k]
            slots = units // step if step > 1 else units
            idx = (slots + offset) % len(groups)
            group = groups[idx]

            members_text = member_lines[idx]

            partner = partner_map.get(day.isoformat(), "")
            note = self._schedule_note(day, partner)

            # 轮次：步长 > 1 时同一组内多天共享一个「值日次数」
            period = f"{slots + 1}"
            if step > 1:
                period += f"（{units % step + 1}/{step}）"

            rows.append({
                "date": day.isoformat(),
                "weekday": self.WEEKDAY_CN[day.weekday()],
                "group": group.name,
                "members": members_text,
                "period": period,
                "note": note,
            })
            day += one
        return rows

    @staticmethod
    def _write_schedule_csv(path: Path, rows: List[Dict[str, str]]) -> None:
        import csv

        # utf-8-sig：Excel/WPS 直接打开中文不乱码
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["日期", "星期", "值日组", "成员（任务）", "备注", "轮次"])
            for r in rows:
                writer.writerow(
                    [
                        r["date"], r["weekday"], r["group"], r["members"],
                        r["note"], r.get("period", ""),
                    ]
                )

    @staticmethod
    def _xml_escape(value: Any) -> str:
        """XML 文本转义（手写 OOXML 用）。"""
        return (
            str(value)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    # xlsx 就是「zip + 一组 OOXML」，用标准库 zipfile 手写即可，
    # 不给插件引入 openpyxl —— CW2 运行时未必装了第三方包，
    # 缺依赖会直接让插件加载失败。样式索引与 _xlsx_styles() 一一对应。
    XLSX_HEADER = 1      # 表头：加粗白字 + 深色底 + 边框 + 居中
    XLSX_TEXT = 2        # 正文：左对齐 + 边框
    XLSX_CENTER = 3      # 正文：居中 + 边框
    XLSX_HOLIDAY = 4     # 假期行：琥珀底
    XLSX_WEEKEND = 5     # 周末行：浅灰底
    XLSX_HEADERS = ("日期", "星期", "值日组", "成员（任务）", "备注", "轮次")
    XLSX_WIDTHS = (12, 7, 14, 42, 26, 12)

    @classmethod
    def _xlsx_styles(cls) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2">'
            '<font><sz val="11"/><name val="等线"/></font>'
            '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="等线"/></font>'
            '</fonts>'
            '<fills count="4">'
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid">'
            '<fgColor rgb="FF4C5B78"/><bgColor indexed="64"/></patternFill></fill>'
            '<fill><patternFill patternType="solid">'
            '<fgColor rgb="FFFFF3D6"/><bgColor indexed="64"/></patternFill></fill>'
            '</fills>'
            '<borders count="2">'
            '<border><left/><right/><top/><bottom/><diagonal/></border>'
            '<border>'
            '<left style="thin"><color rgb="FFC9CBD6"/></left>'
            '<right style="thin"><color rgb="FFC9CBD6"/></right>'
            '<top style="thin"><color rgb="FFC9CBD6"/></top>'
            '<bottom style="thin"><color rgb="FFC9CBD6"/></bottom>'
            '<diagonal/></border>'
            '</borders>'
            '<cellStyleXfs count="1">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            '</cellStyleXfs>'
            '<cellXfs count="6">'
            # 0 默认
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            # 1 表头
            '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1"'
            ' applyFill="1" applyBorder="1" applyAlignment="1">'
            '<alignment horizontal="center" vertical="center"/></xf>'
            # 2 正文左对齐
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"'
            ' applyAlignment="1"><alignment vertical="center"/></xf>'
            # 3 正文居中
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"'
            ' applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
            # 4 假期行
            '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFill="1"'
            ' applyBorder="1" applyAlignment="1"><alignment vertical="center"/></xf>'
            # 5 周末行
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"'
            ' applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
            '</cellXfs>'
            '<cellStyles count="1">'
            '<cellStyle name="常规" xfId="0" builtinId="0"/>'
            '</cellStyles>'
            '</styleSheet>'
        )

    @staticmethod
    def _schedule_row_style(note: str) -> int:
        """按备注给整行选样式（假期琥珀 / 周末居中灰 / 普通左对齐）。"""
        if note.startswith("假期"):
            return Plugin.XLSX_HOLIDAY
        if note == "周末":
            return Plugin.XLSX_WEEKEND
        return Plugin.XLSX_TEXT

    def _write_schedule_xlsx(
        self,
        path: Path,
        rows: List[Dict[str, str]],
        start_day: date,
        end_day: date,
        weeks: int,
    ) -> None:
        """写出 .xlsx 值日表：加粗表头、冻结首行、自动筛选、列宽、假期/周末底色。"""
        import zipfile

        def cell(col: int, row: int, text: str, style: int) -> str:
            # inlineStr：不引 sharedStrings，少一份部件、少一层索引
            ref = f"{chr(ord('A') + col)}{row}"
            return (
                f'<c r="{ref}" s="{style}" t="inlineStr">'
                f'<is><t xml:space="preserve">{self._xml_escape(text)}</t></is></c>'
            )

        header_cells = "".join(
            cell(i, 1, name, self.XLSX_HEADER)
            for i, name in enumerate(self.XLSX_HEADERS)
        )
        body: List[str] = []
        for k, r in enumerate(rows):
            row_no = k + 2
            base = self._schedule_row_style(r["note"])
            # 星期与轮次居中，其余左对齐（假期行整行统一用琥珀底）
            values = [r["date"], r["weekday"], r["group"], r["members"],
                      r["note"], r.get("period", "")]
            cells = "".join(
                cell(i, row_no, v, self.XLSX_CENTER if (base != self.XLSX_HOLIDAY and i in (1, 5)) else base)
                for i, v in enumerate(values)
            )
            body.append(f'<row r="{row_no}">{cells}</row>')

        last = len(rows) + 1
        cols = "".join(
            f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(self.XLSX_WIDTHS)
        )
        sheet = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetPr><outlinePr/></sheetPr>'
            f'<dimension ref="A1:F{last}"/>'
            # 冻结首行：向下滚动时表头始终可见
            '<sheetViews><sheetView workbookViewId="0" tabSelected="1">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="18"/>'
            f'<cols>{cols}</cols>'
            '<sheetData>'
            f'<row r="1" ht="22" customHeight="1">{header_cells}</row>'
            f'{"".join(body)}'
            '</sheetData>'
            f'<autoFilter ref="A1:F{last}"/>'
            '</worksheet>'
        )
        # 工作表名带上起止周次，方便直接交作业时一眼认出是哪份表
        title = self._xml_escape(f"值日表 {start_day.isoformat()}起{weeks}周")
        workbook = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{title}" sheetId="1" r:id="rId1"/></sheets>'
            '</workbook>'
        )
        parts = {
            "[Content_Types].xml":
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                '</Types>',
            "_rels/.rels":
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1"'
                ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
                ' Target="xl/workbook.xml"/>'
                '</Relationships>',
            "xl/workbook.xml": workbook,
            "xl/_rels/workbook.xml.rels":
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1"'
                ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
                ' Target="worksheets/sheet1.xml"/>'
                '<Relationship Id="rId2"'
                ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"'
                ' Target="styles.xml"/>'
                '</Relationships>',
            "xl/styles.xml": self._xlsx_styles(),
            "xl/worksheets/sheet1.xml": sheet,
        }
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, content in parts.items():
                zf.writestr(name, content.encode("utf-8"))

    def _write_schedule_html(
        self,
        path: Path,
        rows: List[Dict[str, str]],
        start_day: date,
        end_day: date,
        weeks: int,
    ) -> None:
        import html

        def esc(v: str) -> str:
            return html.escape(v or "", quote=True)

        body_rows = []
        for r in rows:
            if r["note"].startswith("假期"):
                cls = "holiday"
            elif r["note"] == "周末":
                cls = "weekend"
            else:
                cls = "workday"
            body_rows.append(
                f'<tr class="{cls}">'
                f"<td>{esc(r['date'])}</td>"
                f"<td>{esc(r['weekday'])}</td>"
                f"<td>{esc(r['group'])}</td>"
                f"<td>{esc(r['members'])}</td>"
                f"<td>{esc(r['note'])}</td>"
                f"<td>{esc(r.get('period', ''))}</td></tr>"
            )

        mode_label = self.MODE_LABELS.get(self._rotation_mode, "")
        step = self._slot_days
        if step > 1:
            unit = "周" if self._rotation_mode == MODE_WEEKLY else "天"
            mode_label = f"{mode_label}（每 {step} {unit}换一次）"
        generated = datetime.now().strftime("%Y-%m-%d %H:%M")
        doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>班级值日表 {esc(start_day.isoformat())} 起 {weeks} 周</title>
<style>
@page {{ size: A4; margin: 14mm; }}
* {{ box-sizing: border-box; }}
body {{
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    margin: 24px; color: #1B1B1F;
}}
h1 {{ font-size: 22px; margin: 0 0 6px; }}
.meta {{ font-size: 12px; color: #666; margin-bottom: 14px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #C5C6CE; padding: 6px 8px; text-align: left; vertical-align: top; }}
th {{ background: #EEF3FF; font-weight: 600; white-space: nowrap; }}
td:nth-child(1), td:nth-child(2), td:nth-child(5) {{ white-space: nowrap; }}
tr.holiday td {{ background: #FFF5DC; }}
tr.weekend td {{ background: #F4F4F7; color: #777; }}
@media print {{
    body {{ margin: 0; }}
    tr {{ page-break-inside: avoid; }}
}}
</style>
</head>
<body>
<h1>班级值日表</h1>
<div class="meta">
日期范围：{esc(start_day.isoformat())} ~ {esc(end_day.isoformat())}（共 {weeks} 周）
｜{esc(mode_label)}｜生成时间：{esc(generated)}
</div>
<table>
<thead><tr><th>日期</th><th>星期</th><th>值日组</th><th>成员（任务）</th><th>备注</th><th>轮次</th></tr></thead>
<tbody>
{os.linesep.join(body_rows)}
</tbody>
</table>
</body>
</html>
"""
        with open(path, "w", encoding="utf-8") as f:
            f.write(doc)

    @Slot(int, int, result="QVariant")
    def get_month_info(self, year: int, month: int) -> Dict[str, Any]:
        """返回覆盖某月的日历数据（前后补齐整周），供设置页月历使用。

        每天含：日期、日号、星期、是否当月/今日、假期名、是否临时调班、
        当日组名与自动组名（调班时显示对比），以及临时合并标记
        isMerge（已与其他日期合并）/ mergeWith（对方的 ISO 日期）。
        """
        try:
            first = date(int(year), int(month), 1)
        except (ValueError, TypeError):
            return {"year": 0, "month": 0, "days": []}
        today = date.today()
        nxt = date(
            first.year + (1 if first.month == 12 else 0),
            1 if first.month == 12 else first.month + 1,
            1,
        )
        last = nxt - timedelta(days=1)
        grid_start = first - timedelta(days=first.weekday())
        grid_end = last + timedelta(days=6 - last.weekday())

        # 整段连续日期一次前向扫描算完档数（旧实现每天各从起始日重算一遍）
        span = (grid_end - grid_start).days + 1
        step = self._slot_days
        series = self._units_series(grid_start, span)
        partner_map = self._merge_partner_map()
        one = timedelta(days=1)

        days: List[Dict[str, Any]] = []
        cur = grid_start
        for k in range(span):
            units = series[k]
            slots = units // step if step > 1 else units
            found = self._group_result(slots, cur)
            auto_idx = found[3] if found else 0
            partner = partner_map.get(cur.isoformat(), "")
            days.append({
                "date": cur.isoformat(),
                "day": cur.day,
                "weekday": cur.weekday(),
                "inMonth": cur.year == first.year and cur.month == first.month,
                "isToday": cur == today,
                "holidayName": self._holiday_name(cur),
                "groupName": found[2].name if found else "",
                "autoGroupName": self._groups[auto_idx].name if found else "",
                "isSwap": bool(found and found[4]),
                "isMerge": bool(partner),
                "mergeWith": partner,
            })
            cur += one
        return {"year": first.year, "month": first.month, "days": days}

    @Slot(result="QVariant")
    def get_week_schedule(self) -> Dict[str, Any]:
        """返回本周（周一~周日）的值日排班，供设置页周历预览。

        每天含：日期、星期、组名、成员（姓名+任务）、是否假期、假期名、
        是否临时调班、自动组名（调班时显示对比）。
        """
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        days: List[Dict[str, Any]] = []
        for i in range(7):
            day = monday + timedelta(days=i)
            found = self._actual_group_for_day(day)
            holiday = self._holiday_name(day)
            entry: Dict[str, Any] = {
                "date": day.isoformat(),
                "weekday": self.WEEKDAY_CN[i],
                "isToday": day == today,
                "isHoliday": bool(holiday),
                "holidayName": holiday,
                "isSwap": False,
                "autoGroupName": "",
                "groupName": "—",
                "members": [],
            }
            if found is not None:
                _, idx, group, auto_idx, is_swap = found
                entry["groupName"] = group.name
                entry["autoGroupName"] = self._groups[auto_idx].name
                entry["isSwap"] = is_swap
                entry["members"] = self._members_payload(group)
            days.append(entry)
        return {
            "monday": monday.isoformat(),
            "sunday": (monday + timedelta(days=6)).isoformat(),
            "days": days,
            "totalGroups": len(self._groups),
            "groupNames": [g.name for g in self._groups],
        }

    @Slot(str, int, result=bool)
    def set_temp_swap(self, day: str, group_index: int) -> bool:
        """设置某日的临时调班：group_index=-1 表示清除该日调班。

        仅覆盖当日自动轮换结果，不影响其他日期与轮换计数。
        """
        if not DATE_RE.fullmatch(str(day or "").strip()):
            return False
        iso = str(day).strip()
        n = len(self._groups)
        if n == 0:
            return False
        group_index = self._coerce_index(group_index)
        if group_index is None:
            return False
        if group_index < 0:
            self._temp_swaps.pop(iso, None)
        else:
            if group_index >= n:
                return False
            self._temp_swaps[iso] = group_index
        logger.info(f"[值日生] 临时调班：{iso} -> 组{group_index if group_index >= 0 else '(清除)'}")
        self._persist()
        return True

    # ------------------------------------------- 临时任务调整（当轮有效）
    @Slot(result="QVariant")
    def get_task_swaps(self) -> Dict[str, Any]:
        """当前生效的临时任务调整：{active, slot, groupIndex, tasks:{下标: 任务}}。

        active=False 表示本轮无调整，或记录已随轮换失效（UI 据此提示）。
        """
        ctx = self._task_swap_context()
        if ctx is None:
            return {"active": False, "slot": 0, "groupIndex": -1, "tasks": {}}
        slots, idx, _ = ctx
        tasks = self._task_swap_map(slots, idx)
        return {
            "active": bool(tasks),
            "slot": slots,
            "groupIndex": idx,
            "tasks": {str(i): t for i, t in tasks.items()},
        }

    @Slot(int, int, result=bool)
    def swap_member_tasks(self, member_a: int, member_b: int) -> bool:
        """互换今日值日组两名成员的任务（当轮有效）。

        基于成员的**原始**任务对调；若两人已处于对调状态，再点一次即还原。
        """
        member_a = self._coerce_index(member_a)
        member_b = self._coerce_index(member_b)
        if member_a is None or member_b is None:
            logger.error(f"[值日生] 临时互换成员下标无效：{member_a} / {member_b}")
            return False
        ctx = self._task_swap_context()
        if ctx is None:
            return False
        slots, idx, group = ctx
        members = group.members
        if not (0 <= member_a < len(members)) or not (0 <= member_b < len(members)):
            logger.error(f"[值日生] 临时互换成员下标无效：{member_a} / {member_b}")
            return False
        if member_a == member_b:
            return False

        over = self._task_swap_map(slots, idx)
        # 已处于对调状态 → 再点一次还原（toggle）
        already = (
            over.get(member_a, members[member_a].task) == members[member_b].task
            and over.get(member_b, members[member_b].task) == members[member_a].task
        )

        if self._task_swaps.get("slot") != slots or self._task_swaps.get("groupIndex") != idx:
            self._task_swaps = {"slot": slots, "groupIndex": idx, "tasks": {}}
        tasks = self._task_swaps.setdefault("tasks", {})

        if already:
            tasks.pop(member_a, None)
            tasks.pop(member_b, None)
            logger.info(
                f"[值日生] 临时任务已还原（第{slots}档 组{idx}）："
                f"{members[member_a].name} <-> {members[member_b].name}"
            )
        else:
            tasks[member_a] = members[member_b].task
            tasks[member_b] = members[member_a].task
            logger.info(
                f"[值日生] 临时任务互换（第{slots}档 组{idx}）："
                f"{members[member_a].name} <-> {members[member_b].name}"
            )
        if not tasks:
            self._task_swaps = {}
        self._persist()
        self._emit_duty_changed()
        return True

    @Slot(int, str, result=bool)
    def set_member_task(self, member_index: int, task: str) -> bool:
        """临时把某成员的任务改成 task（当轮有效）；task 为空串表示恢复原任务。"""
        member_index = self._coerce_index(member_index)
        if member_index is None:
            logger.error(f"[值日生] 临时改任务成员下标无效：{member_index}")
            return False
        ctx = self._task_swap_context()
        if ctx is None:
            return False
        slots, idx, group = ctx
        if not (0 <= member_index < len(group.members)):
            logger.error(f"[值日生] 临时改任务成员下标无效：{member_index}")
            return False

        if self._task_swaps.get("slot") != slots or self._task_swaps.get("groupIndex") != idx:
            self._task_swaps = {"slot": slots, "groupIndex": idx, "tasks": {}}
        tasks = self._task_swaps.setdefault("tasks", {})
        value = str(task or "").strip()
        if value:
            tasks[member_index] = value
            logger.info(f"[值日生] 临时任务：{group.members[member_index].name} -> {value}")
        else:
            if tasks.pop(member_index, None) is None:
                self._task_swaps = {}
                return True
            logger.info(f"[值日生] 临时任务已恢复：{group.members[member_index].name}")
        if not tasks:
            self._task_swaps = {}
        self._persist()
        self._emit_duty_changed()
        return True

    @Slot(int, result=bool)
    def reset_member_task(self, member_index: int) -> bool:
        """取消某成员的临时任务调整，恢复其原始任务。"""
        return self.set_member_task(member_index, "")

    @Slot(result=bool)
    def clear_task_swaps(self) -> bool:
        """清空本轮全部临时任务调整。"""
        if not self._task_swaps:
            return True
        self._task_swaps = {}
        logger.info("[值日生] 临时任务调整已全部清除")
        self._persist()
        self._emit_duty_changed()
        return True

    @Slot(int, str, result="QVariant")
    def export_schedule(self, weeks: int, out_dir: str = "") -> Dict[str, Any]:
        """导出未来 N 周值日表（CSV + HTML）。

        out_dir 为空时回落到系统桌面，保持与旧调用方式兼容。
        """
        try:
            weeks = int(weeks)
        except (ValueError, TypeError):
            return {"ok": False, "msg": "周数无效"}
        weeks = max(1, min(self.SCHEDULE_MAX_WEEKS, weeks))

        if not self._groups:
            return {"ok": False, "msg": "请先创建值日小组"}

        try:
            start_day = date.today()
            end_day = start_day + timedelta(days=weeks * 7 - 1)
            rows = self._build_schedule_rows(start_day, weeks)

            base = f"值日表_{start_day.isoformat()}起_{weeks}周"
            target = str(out_dir or "").strip()
            out_dir_path = (
                Path(os.path.expanduser(target)) if target else self._desktop_dir()
            )
            out_dir_path.mkdir(parents=True, exist_ok=True)
            csv_path = out_dir_path / f"{base}.csv"
            html_path = out_dir_path / f"{base}.html"
            xlsx_path = out_dir_path / f"{base}.xlsx"
            self._write_schedule_csv(csv_path, rows)
            self._write_schedule_html(html_path, rows, start_day, end_day, weeks)
            self._write_schedule_xlsx(xlsx_path, rows, start_day, end_day, weeks)

            logger.info(
                f"[值日生] 值日表已导出：{csv_path.name}, {html_path.name}, {xlsx_path.name}"
            )
            return {
                "ok": True,
                "msg": f"已导出到：{out_dir_path}\n{csv_path.name}\n{html_path.name}\n{xlsx_path.name}",
            }
        except Exception as e:
            logger.error(f"[值日生] 值日表导出失败: {e}")
            return {"ok": False, "msg": str(e)}

    # ------------------------------------------- member schedule / calendar
    def _clamp_schedule_weeks(self, weeks: Any) -> int:
        """周数入参归一化（QML 可能传来字符串或越界值）。"""
        try:
            weeks = int(weeks)
        except (ValueError, TypeError):
            weeks = 4
        return max(1, min(self.SCHEDULE_MAX_WEEKS, weeks))

    def _member_schedule_days(self, name: str, weeks: int) -> List[Dict[str, Any]]:
        """未来 weeks 周里某成员的值日日期，与值日表导出共用同一套轮换计算。

        只按「该成员属于当天的组」判定；本轮临时任务调整只作用于今天，
        不外推到未来排班，所以这里取的是成员的常驻任务。
        """
        groups = self._groups
        if not groups or not name:
            return []
        n = len(groups)
        step = self._slot_days
        offset = self._manual_offset
        start_day = date.today()
        series = self._units_series(start_day, weeks * 7)
        partner_map = self._merge_partner_map()

        # 每组只需算一次：该成员是否在此组、任务是什么、整组的成员文本
        matched = [False] * n
        tasks = [""] * n
        member_lines = [""] * n
        for i, group in enumerate(groups):
            for member in group.members:
                if member.name == name:
                    matched[i] = True
                    tasks[i] = member.task
                    break
            member_lines[i] = self._member_line(group, empty_text="（无成员）")
        if not any(matched):
            return []

        one = timedelta(days=1)
        day = start_day
        rows: List[Dict[str, Any]] = []
        for k, units in enumerate(series):
            slots = units // step if step > 1 else units
            idx = (slots + offset) % n
            if matched[idx]:
                iso = day.isoformat()
                rows.append({
                    "date": iso,
                    "weekday": self.WEEKDAY_CN[day.weekday()],
                    "group": groups[idx].name,
                    "task": tasks[idx],
                    "members": member_lines[idx],
                    "note": self._schedule_note(day, partner_map.get(iso, "")),
                    "inDays": k,
                })
            day += one
        return rows

    @Slot(str, int, result="QVariant")
    def get_member_schedule(self, name: str, weeks: int = 4) -> Dict[str, Any]:
        """设置页「排班速查」的数据源；结构固定，QML 无需判 undefined。"""
        name = (name or "").strip()
        weeks = self._clamp_schedule_weeks(weeks)
        empty = {
            "ok": False, "name": name, "weeks": weeks,
            "days": [], "total": 0, "next": "", "msg": "",
        }
        if not self._groups:
            empty["msg"] = "请先创建值日小组"
            return empty
        if not name:
            empty["msg"] = "请先选择成员"
            return empty
        days = self._member_schedule_days(name, weeks)
        if not days:
            empty["msg"] = f"未来 {weeks} 周内没有 {name} 的值日安排"
            return empty
        return {
            "ok": True, "name": name, "weeks": weeks, "days": days,
            "total": len(days), "next": days[0]["date"], "msg": "",
        }

    @staticmethod
    def _ics_escape(value: Any) -> str:
        """RFC 5545 TEXT：反斜杠 / 分号 / 逗号 / 换行转义。"""
        text = str(value if value is not None else "")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return (
            text.replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\n", "\\n")
        )

    @staticmethod
    def _ics_fold(line: str) -> List[str]:
        """RFC 5545 折行：每行 ≤75 UTF-8 字节，续行以空格开头，不切断汉字。"""
        if not line:
            return [""]
        chunks: List[str] = []
        current = ""
        size = 0
        for ch in line:
            width = len(ch.encode("utf-8"))
            if size + width > 75:
                chunks.append(current)
                current = " " + ch  # 续行前导空格也计入 75 字节
                size = 1 + width
            else:
                current += ch
                size += width
        chunks.append(current)
        return chunks

    def _write_schedule_ics(
        self,
        path: Path,
        days: List[Dict[str, Any]],
        name: str,
        start_day: date,
        weeks: int,
    ) -> None:
        """把某成员的值日日期写成全天事件的 .ics 日历（纯标准库）。

        UID 由姓名 + 日期确定性生成，重复导出同一段排班时日历软件会更新
        已有事件而不是叠出重复项。
        """
        stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Class Widgets 2//CW2 Duty Show//CN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:{self._ics_escape('值日日历 · ' + name)}",
            f"X-WR-TIMEZONE:{self._ics_escape('Asia/Shanghai')}",
        ]
        for item in days:
            day_str = item["date"]
            compact = day_str.replace("-", "")
            end = (
                date.fromisoformat(day_str) + timedelta(days=1)
            ).strftime("%Y%m%d")
            key = f"cw2zrs/{name}/{day_str}"
            uid = (
                f"{compact}-{uuid.uuid5(uuid.NAMESPACE_URL, key).hex[:12]}"
                "@com.studentondutyshow.com"
            )
            group = item["group"]
            desc = "\n".join(
                p for p in (
                    f"任务：{item['task']}" if item["task"] else "",
                    f"小组：{group}",
                    f"同组：{item['members']}",
                    f"备注：{item['note']}" if item["note"] else "",
                ) if p
            )
            lines.extend([
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{compact}",
                f"DTEND;VALUE=DATE:{end}",
                f"SUMMARY:{self._ics_escape(f'值日 · {name}（{group}）')}",
                f"DESCRIPTION:{self._ics_escape(desc)}",
                f"CATEGORIES:{self._ics_escape('值日')}",
                "TRANSP:TRANSPARENT",
                "END:VEVENT",
            ])
        lines.extend([
            f"X-WR-CALDESC:{self._ics_escape(f'未来 {weeks} 周（{start_day.isoformat()} 起）值日安排')}",
            "END:VCALENDAR",
        ])
        folded = [piece for line in lines for piece in self._ics_fold(line)]
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write("\r\n".join(folded) + "\r\n")

    @Slot(str, int, str, result="QVariant")
    def export_member_calendar(
        self, name: str, weeks: int = 4, out_dir: str = ""
    ) -> Dict[str, Any]:
        """导出某成员未来值日安排的 .ics 日历文件，可导入手机 / Outlook 日历。"""
        name = (name or "").strip()
        weeks = self._clamp_schedule_weeks(weeks)
        if not name:
            return {"ok": False, "msg": "请先选择成员"}
        days = self._member_schedule_days(name, weeks)
        if not days:
            return {"ok": False, "msg": f"未来 {weeks} 周内没有 {name} 的值日安排"}
        try:
            start_day = date.today()
            safe = re.sub(r'[\\/:*?"<>|]', "_", name)[:40] or "成员"
            target = str(out_dir or "").strip()
            out_dir_path = (
                Path(os.path.expanduser(target)) if target else self._desktop_dir()
            )
            out_dir_path.mkdir(parents=True, exist_ok=True)
            path = out_dir_path / f"值日日历_{safe}_{start_day.isoformat()}起_{weeks}周.ics"
            self._write_schedule_ics(path, days, name, start_day, weeks)
            logger.info(f"[值日生] 值日日历已导出：{path.name}（{len(days)} 天）")
            return {
                "ok": True,
                "count": len(days),
                "msg": (
                    f"已导出到：{out_dir_path}\n{path.name}\n"
                    f"共 {len(days)} 天值日，可导入手机 / Outlook 日历"
                ),
            }
        except Exception as e:
            logger.error(f"[值日生] 值日日历导出失败: {e}")
            return {"ok": False, "msg": str(e)}
