import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import RinUI
import ClassWidgets.Plugins

PluginPage {
    id: root

    title: qsTr("值日生设置")
    pluginId: "com.studentondutyshow.com"

    // ===== 数据属性（与后端一一对应）=====
    property var groupsData: []
    property string startDateText: ""
    property string rotationMode: "weekly"
    property string weekendMode: "merge"
    property int slotDays: 1          // 轮换步长：每 N 个轮换单位算一次值日
    property var mergePairs: []       // 临时合并：[{a, b}]，成对的任意两天合计 1 档
    property var holidaysData: []
    property var todayData: null
    property var statsData: {"days": 0, "rows": [], "recent": [], "byWeek": [], "byGroup": []}

    // 多套值日方案
    property var profilesData: { "active": "", "items": [] }
    property string newProfileName: ""
    property bool copyCurrentProfile: true
    property string renameText: ""

    // 历史记录浏览
    property var historyOverview: { "months": [], "members": [], "total": 0 }
    property string historyMonth: ""
    property var historyRecords: []
    property string historyMember: ""

    property var updateState: {"status": "idle", "latest": "", "current": "",
                               "download": "", "page": "", "msg": ""}
    property bool updateAuto: false
    property string updateSource: ""
    // 备用地址输入框只在首次加载时回填，之后不覆盖用户正在编辑的内容
    property bool updateSourceInit: false

    // ===== 备用更新服务 =====
    function reloadUpdateState() {
        if (!root.backend) return
        root.updateState = root.backend.get_update_state()
        root.updateAuto = root.updateState.auto
        if (!root.updateSourceInit) {
            root.updateSource = root.updateState.configured || ""
            root.updateSourceInit = true
        }
    }

    function pushUpdateSettings() {
        if (!root.backend) return
        root.backend.save_update_settings(root.updateAuto, root.updateSource)
    }

    function saveUpdateAuto(on) {
        root.updateAuto = on
        root.pushUpdateSettings()
    }

    function saveUpdateSource(text) {
        root.updateSource = String(text || "").trim()
        root.pushUpdateSettings()
    }

    function checkUpdateNow() {
        if (!root.backend) return
        root.pushUpdateSettings()          // 先把当前输入的地址存下去再查
        if (root.backend.check_update())
            root.updateState = root.backend.get_update_state()
        else
            root.setResult(updateResultText, qsTr("正在检查中，请稍候"), true)
    }

    function openUpdateLink() {
        if (!root.backend) return
        if (!root.backend.open_update_link())
            root.setResult(updateResultText, qsTr("没有可打开的更新链接"), false)
    }

    // 把更新源地址缩成可读名字：api.github.com/…/cw2zrs -> GitHub · cw2zrs
    function sourceLabel(url) {
        var u = String(url || "")
        if (u.indexOf("gitee.com") >= 0) return qsTr("Gitee")
        if (u.indexOf("github.com") >= 0) return qsTr("GitHub")
        if (!u) return qsTr("内置源")
        return u.length > 28 ? u.substring(0, 28) + "…" : u
    }

    function updateStatusText() {
        var s = root.updateState || {}
        if (s.status === "checking") return qsTr("正在检查更新…")
        if (s.status === "available")
            return qsTr("发现新版本 %1（当前 %2，来源：%3）")
                    .arg(s.latest).arg(s.current).arg(root.sourceLabel(s.source))
        if (s.status === "latest")
            return qsTr("已是最新版本 %1").arg(s.current || "")
        if (s.tried > 1)
            return qsTr("前 %1 个更新源不通，已自动改用：%2").arg(s.tried - 1).arg(root.sourceLabel(s.source))
        if (s.status === "error") return qsTr("检查失败：%1").arg(s.msg || "")
        return qsTr("尚未检查更新")
    }
    // 两个原因：一是比例尺只算一次而不是每根柱子各算一遍；
    // 二是 delegate 内每引用一次外层 id（如 root.xxx）qmllint 就多一条
    // Unqualified access，模型里带上像素值就能把告警压回基线。
    property var statsWeekBars: {
        var src = root.statsData.byWeek || []
        var m = 1
        for (var i = 0; i < src.length; i++)
            if (src[i].count > m) m = src[i].count
        var out = []
        for (var j = 0; j < src.length; j++)
            out.push({
                label: src[j].label,
                absent: src[j].absent,
                barHeight: Math.max(4, 76 * src[j].count / m)
            })
        return out
    }
    property var statsGroupBars: {
        var src = root.statsData.byGroup || []
        var m = 1
        for (var i = 0; i < src.length; i++)
            if (src[i].count > m) m = src[i].count
        var out = []
        for (var j = 0; j < src.length; j++)
            out.push({
                name: src[j].name,
                count: src[j].count,
                absent: src[j].absent,
                ratio: src[j].count / m
            })
        return out
    }
    property var weekSchedule: {"monday": "", "sunday": "", "days": [], "groupNames": []}
    property var monthInfo: {"year": 0, "month": 0, "days": []}

    // 显示设置（含组件显隐）
    property int fontGroup: 12
    property int fontMeta: 12
    property int fontName: 14
    property int fontTask: 14
    property bool showGroup: true
    property bool showName: true
    property bool showTask: true
    property bool showMeta: true
    property string memberLayout: "task"
    property string pairStyle: "paren"
    property bool showTomorrow: false
    property var pairStyleLabels: [
        qsTr("姓名（任务）"),
        qsTr("姓名·任务"),
        qsTr("两列对齐"),
        qsTr("任务：姓名")
    ]
    property var pairStyleValues: ["paren", "dot", "columns", "taskfirst"]

    // 值日提醒
    property bool reminderEnabled: false
    property string reminderTime: "07:30"
    property bool reminderSkipHoliday: true
    property bool reminderSupported: true

    // 备份内容勾选
    property bool backupDisplay: true
    property bool backupPeople: true
    property bool backupRotation: true
    property bool backupHistory: true

    // 月历状态
    property int calYear: 0
    property int calMonth: 0
    property string selectedDate: ""
    // 是否处于「点选配对日」模式：开启后点月历上的另一天即完成配对
    property bool mergePicking: false

    // 切换选中日期时，退出配对模式并把「合并对象」输入框恢复为该日的默认建议值
    onSelectedDateChanged: {
        root.mergePicking = false
        if (mergePartnerField)
            mergePartnerField.text = root.selectedMergeDefault()
    }

    // 编辑版本号：切换组/增删成员后强制刷新绑定
    property int editRev: 0
    // 当前编辑的组索引（必须显式声明：Qt 6 里给未声明属性赋值会静默失败，
    // 读取恒为 undefined，导致整页取不到组/成员数据）
    property int currentGroupIndex: 0

    // 系统文件对话框：当前待执行动作 + 选中的路径
    property string fileDialogAction: ""    // exportConfig / exportBackup / importConfig / importBackup
    property string pendingImportPath: ""
    // 值日表导出：待用周数 + 结果写入目标
    property int pendingWeeks: 4
    property string scheduleSink: "schedule"    // schedule / configTable / calendar

    // 排班速查：按成员查未来值日日期，并可导出 .ics 日历
    property string calMember: ""
    property int calWeeks: 4
    property int calLimit: 30         // 速查列表单页显示上限，可「显示更多」
    property var memberSchedule: { "ok": false, "name": "", "weeks": 4,
                                   "days": [], "total": 0, "next": "", "msg": "" }

    // 导航：当前激活页索引
    property int currentPage: 0
    property var navItems: [
        { title: qsTr("界面设置"), icon: "ic_fluent_text_font_size_20_regular" },
        { title: qsTr("人员设置"), icon: "ic_fluent_people_20_regular" },
        { title: qsTr("轮换管理"), icon: "ic_fluent_arrow_sync_20_regular" },
        { title: qsTr("临时调整"), icon: "ic_fluent_people_swap_20_regular" },
        { title: qsTr("请假管理"), icon: "ic_fluent_person_prohibited_20_regular" },
        { title: qsTr("历史记录"), icon: "ic_fluent_history_20_regular" },
        { title: qsTr("实验性功能"), icon: "ic_fluent_alert_20_regular" },
        { title: qsTr("备份 / 迁移"), icon: "ic_fluent_arrow_import_20_regular" },
        { title: qsTr("排班速查"), icon: "ic_fluent_calendar_ltr_20_regular" }
    ]

    function pairStyleIndex() {
        var i = root.pairStyleValues.indexOf(root.pairStyle)
        return i >= 0 ? i : 0
    }

    // 两位补零（saveStamp / nextDayOf / 设为今天 共用）
    function pad2(n) { return String(n).padStart(2, "0") }

    function saveStamp() {
        var d = new Date()
        return d.getFullYear() + "/" + root.pad2(d.getMonth() + 1) + "/" + root.pad2(d.getDate())
               + " " + root.pad2(d.getHours()) + ":" + root.pad2(d.getMinutes())
    }

    function clone(o) {
        return JSON.parse(JSON.stringify(o))
    }

    // 结果提示统一出口：各处不再重复写 text + color 两行
    // ok=true 绿色（成功）/ false 红色（失败）
    function setResult(target, msg, ok) {
        if (!target) return
        target.text = msg
        target.color = ok ? "#2E7D32" : "#E5594F"
    }

    // ===== 系统文件对话框 =====
    // file:///C:/a/b.json → C:/a/b.json（并还原中文/空格转义）
    function urlToLocalPath(u) {
        if (!u) return ""
        var s = String(u)
        if (s.indexOf("file:///") === 0) s = s.substring(8)
        try { s = decodeURIComponent(s) } catch (e) {}
        return s
    }

    // 兼容不同 Qt 版本：优先 selectedFile / selectedFolder(6.4+)，回退 fileUrls / file(6.2/6.3)
    function dialogPath(dlg) {
        var u = dlg.selectedFile
        if (u === undefined || u === null || u === "") u = dlg.selectedFolder  // FolderDialog
        if (u === undefined || u === null || u === "") {
            var fs = dlg.fileUrls
            if (fs !== undefined && fs !== null && fs.length) u = fs[0]
            else u = dlg.file
        }
        return root.urlToLocalPath(u)
    }

    function requestFile(action, dlg) {
        root.fileDialogAction = action
        dlg.open()
    }

    // 值日表导出：选目录后写出 CSV + HTML
    function requestScheduleFolder(weeks, sink) {
        root.pendingWeeks = weeks
        root.scheduleSink = sink === undefined ? "schedule" : sink
        folderDialog.title = qsTr("选择导出目录（未来 %1 周）").arg(weeks)
        folderDialog.open()
    }

    // 全部成员姓名去重（供排班速查下拉）
    function allMemberNames() {
        var out = []
        var seen = {}
        for (var i = 0; i < root.groupsData.length; i++) {
            var ms = root.groupsData[i].members || []
            for (var j = 0; j < ms.length; j++) {
                var nm = String(ms[j].name || "").trim()
                if (nm && !seen[nm]) { seen[nm] = true; out.push(nm) }
            }
        }
        return out
    }

    function loadMemberSchedule() {
        if (!root.backend) return
        var names = root.allMemberNames()
        if (names.indexOf(root.calMember) < 0)
            root.calMember = names.length > 0 ? names[0] : ""
        root.memberSchedule = root.backend.get_member_schedule(root.calMember, root.calWeeks)
    }

    function applyCalMember(name) {
        root.calMember = name || ""
        root.loadMemberSchedule()
    }

    function applyCalWeeks(w) {
        root.calWeeks = w
        root.calLimit = 30
        root.loadMemberSchedule()
    }

    function visibleCalDays() {
        return (root.memberSchedule.days || []).slice(0, root.calLimit)
    }

    function requestCalendarFolder() {
        if (!root.memberSchedule.ok) {
            root.setResult(calendarResultText, qsTr("当前成员没有可导出的值日安排"), false)
            return
        }
        root.requestScheduleFolder(root.calWeeks, "calendar")
    }

    // ===== 显示设置 =====
    function loadDisplayData() {
        if (!root.backend) return
        var d = root.backend.get_display_settings()
        if (!d) return
        root.fontGroup = d.fontGroup
        root.fontMeta = d.fontMeta
        root.fontName = d.fontName
        root.fontTask = d.fontTask
        root.showGroup = d.showGroup !== false
        root.showName = d.showName !== false
        root.showTask = d.showTask !== false
        root.showMeta = d.showMeta !== false
        root.memberLayout = d.memberLayout
        root.pairStyle = d.pairStyle
        root.showTomorrow = !!d.showTomorrow
    }

    function pushDisplaySettings() {
        if (!root.backend) return
        root.backend.save_display_settings(
            root.showGroup, root.showName, root.showTask, root.showMeta,
            root.fontGroup, root.fontMeta, root.fontName, root.fontTask,
            root.memberLayout, root.pairStyle, root.showTomorrow
        )
    }

    // ===== 值日提醒 =====
    function loadReminderData() {
        if (!root.backend) return
        var d = root.backend.get_reminder_settings()
        if (!d) return
        root.reminderEnabled = !!d.enabled
        root.reminderTime = d.time || "07:30"
        root.reminderSkipHoliday = d.skipHoliday !== false
        root.reminderSupported = d.supported !== false
    }

    function pushReminderSettings() {
        if (!root.backend) return
        var ok = root.backend.save_reminder_settings(
            root.reminderEnabled, root.reminderTime, root.reminderSkipHoliday
        )
        if (ok) {
            root.setResult(reminderResultText, qsTr("保存成功 ") + root.saveStamp(), true)
        } else {
            var d = root.backend.get_reminder_settings()
            if (d) {
                root.reminderEnabled = !!d.enabled
                root.reminderTime = d.time || "07:30"
                root.reminderSkipHoliday = d.skipHoliday !== false
            }
            root.setResult(reminderResultText, qsTr("保存失败：时间格式需为 HH:MM（24 小时制），如 07:30"), false)
        }
    }

    function testReminder() {
        if (!root.backend) return
        var r = root.backend.test_reminder()
        root.setResult(reminderResultText, r.msg, r.ok)
    }

    // ===== 数据加载 =====
    function loadData() {
        if (!root.backend) return
        root.groupsData = root.clone(root.backend.get_groups())
        root.startDateText = root.backend.get_start_date()
        root.rotationMode = root.backend.get_rotation_mode()
        root.weekendMode = root.backend.get_weekend_mode()
        root.slotDays = root.backend.get_slot_days()
        root.mergePairs = root.backend.get_merge_pairs()
        root.holidaysData = root.clone(root.backend.get_holidays())
        root.loadDisplayData()
        root.loadReminderData()
        var now = new Date()
        root.loadMonth(now.getFullYear(), now.getMonth() + 1)
        root.refreshTodayStats()
        root.loadProfiles()
        root.loadHistoryData()
        root.bumpEdit()   // 同时刷新排班速查
    }

    function refreshTodayStats() {
        if (!root.backend) return
        root.todayData = root.backend.get_today_duty()
        root.statsData = root.backend.get_stats()
        root.weekSchedule = root.backend.get_week_schedule()
    }

    function bumpEdit() {
        root.editRev++
        root.loadMemberSchedule()
    }

    // 分组数据整体替换后（加载 / 导入 / 删组），保证当前组索引仍在范围内
    onGroupsDataChanged: root.clampGroupIndex()

    // ===== 临时任务调整（当轮有效：轮换到下一组 / 下一轮自动失效）=====
    function taskRows() {
        root.editRev
        var out = []
        var d = root.todayData
        if (!d || !d.members) return out
        for (var i = 0; i < d.members.length; i++) {
            var m = d.members[i]
            out.push({
                index: i,
                name: m.name || "",
                origTask: m.origTask || "",
                task: m.task || "",
                changed: !!m.swapped
            })
        }
        return out
    }

    function taskMemberNames() {
        root.editRev
        var out = []
        var rows = root.taskRowData
        for (var i = 0; i < rows.length; i++) {
            var who = rows[i].name || qsTr("成员%1").arg(rows[i].index + 1)
            out.push(who + (rows[i].task ? "（" + rows[i].task + "）" : ""))
        }
        return out
    }

    function taskSwapDesc() {
        var d = root.todayData
        if (!d || !d.members || !d.members.length)
            return qsTr("当前没有值日成员")
        return d.date + " · " + d.groupName + " · " + qsTr("第 %1 次").arg(d.periodNumber)
               + (d.taskSwapActive ? " · " + qsTr("本轮已调整") : "")
    }

    function reloadTaskSwaps() {
        root.refreshTodayStats()
        root.bumpEdit()
    }

    function doSwapTasks(a, b) {
        if (!root.backend || a === b) return
        var ok = false
        try {
            ok = root.backend.swap_member_tasks(a, b)
        } catch (e) {
            console.error("[值日生] 临时任务对调失败: " + e)
        }
        root.setResult(taskSwapResultText, ok ? qsTr("已对调任务 ") + root.saveStamp() : qsTr("对调失败"), ok)
        if (ok) root.reloadTaskSwaps()
    }

    function setTaskNow(i, text) {
        if (!root.backend) return
        var ok = false
        try {
            ok = root.backend.set_member_task(i, text)
        } catch (e) {
            console.error("[值日生] 临时改任务失败: " + e)
        }
        var msg = text.trim()
                  ? qsTr("本轮任务已更新 ") + root.saveStamp()
                  : qsTr("已恢复原任务 ") + root.saveStamp()
        root.setResult(taskSwapResultText, ok ? msg : qsTr("保存失败"), ok)
        if (ok) root.reloadTaskSwaps()
    }

    function resetTaskAt(i) {
        if (!root.backend) return
        var ok = root.backend.reset_member_task(i)
        root.setResult(taskSwapResultText, ok ? qsTr("已恢复原任务 ") + root.saveStamp() : qsTr("恢复失败"), ok)
        if (ok) root.reloadTaskSwaps()
    }

    function clearAllTaskSwaps() {
        if (!root.backend) return
        var ok = root.backend.clear_task_swaps()
        root.setResult(taskSwapResultText, ok ? qsTr("已全部恢复 ") + root.saveStamp() : qsTr("恢复失败"), ok)
        if (ok) root.reloadTaskSwaps()
    }

    // ===== 分组/成员编辑 =====
    // 组索引越界时收回（删组 / 导入配置后自动生效）
    function clampGroupIndex() {
        var n = root.groupsData.length
        var i = root.currentGroupIndex
        if (i >= n) i = n - 1
        if (i < 0) i = 0
        if (i !== root.currentGroupIndex) root.currentGroupIndex = i
    }

    function groupNamesList() {
        root.editRev
        var out = []
        for (var i = 0; i < root.groupsData.length; i++)
            out.push(root.groupsData[i].name || qsTr("第%1组").arg(i + 1))
        return out
    }

    function groupAt(gi) { return root.groupsData[gi] || null }

    function memberField(gi, mi, field) {
        root.editRev
        var g = root.groupsData[gi]
        return (g && g.members && g.members[mi]) ? (g.members[mi][field] || "") : ""
    }

    function setMemberField(gi, mi, field, value) {
        var g = root.groupsData[gi]
        if (g && g.members && g.members[mi]) g.members[mi][field] = value
    }

    function membersOfCurrent() {
        root.editRev
        var g = root.groupsData[root.currentGroupIndex]
        return (g && g.members) ? g.members : []
    }

    // ===== 派生数据：多处绑定共用同一份结果，只算一次 =====
    // 原先每个绑定各调一遍函数（taskRows 一页内被算了 6 次、previewRows 2 次），
    // 数据刷新时重复构建数组；收敛成 property 后由 QML 自动缓存并随依赖更新。
    property var groupNames: root.groupNamesList()             // 组名下拉
    property var currentMembers: root.membersOfCurrent()       // 当前组的成员
    property var previewRowData: root.previewRows()            // 预览：非两列模式
    property var previewColRowData: root.previewColumnRows()   // 预览：两列对齐
    property var taskRowData: root.taskRows()                  // 临时调整：本轮成员

    // 结构性变更（增删成员）必须给 g.members 换一个**新的数组对象**。
    // 原地 push 不会改变对象身份，currentMembers 这个派生属性重新求值后得到的
    // 还是同一个 QVariant，Qt 判定「值没变」就不发变更通知，Repeater 不重建
    // —— 表现就是「点了 + 新增成员没反应」（已用真 Qt 最小实验复现验证）。
    // 反过来，字段编辑 setMemberField 必须保持原地改：那会触发重建、输入框失焦。
    function replaceMembers(groupIndex, members) {
        var g = root.groupsData[groupIndex]
        if (!g) return false
        g.members = members
        root.groupsData = root.groupsData.slice()
        root.bumpEdit()
        return true
    }

    function addMember() {
        var g = root.groupAt(root.currentGroupIndex)
        if (!g) return
        var list = (g.members || []).slice()
        list.push({ name: "", task: "" })
        root.replaceMembers(root.currentGroupIndex, list)
    }

    function removeMember(memberIndex) {
        var g = root.groupAt(root.currentGroupIndex)
        var list = (g && g.members) || []
        if (!g || memberIndex < 0 || memberIndex >= list.length) return
        root.replaceMembers(root.currentGroupIndex,
                            list.slice(0, memberIndex).concat(list.slice(memberIndex + 1)))
    }

    function removeGroup(groupIndex) {
        var arr = root.groupsData.slice()
        arr.splice(groupIndex, 1)
        root.groupsData = arr          // onGroupsDataChanged 会收回越界索引
        root.bumpEdit()
    }

    function addGroup() {
        var arr = root.groupsData.slice()
        arr.push({ name: qsTr("第%1组").arg(arr.length + 1), members: [] })
        root.groupsData = arr
        root.currentGroupIndex = arr.length - 1
        root.bumpEdit()
    }

    function importMembers(groupIndex, text) {
        var g = root.groupsData[groupIndex]
        if (!g) return 0
        var list = (g.members || []).slice()
        var added = 0
        var lines = text.split(/\r?\n/)
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i].trim()
            if (!line) continue
            var parts = /[，,]/.test(line) ? line.split(/[，,]/) : line.split(/[\s　]+/)
            var name = (parts[0] || "").trim()
            if (!name) continue
            var task = parts.length > 1 ? parts.slice(1).join(" ").trim() : ""
            list.push({ name: name, task: task })
            added++
        }
        if (added > 0) root.replaceMembers(groupIndex, list)
        return added
    }

    function doSave() {
        if (!root.backend) return
        try {
            root.backend.save_all(
                root.startDateText,
                root.rotationMode,
                JSON.stringify(root.groupsData)
            )
        } catch (e) {
            console.error("[值日生] 保存失败: " + e)
        }
    }

    // 周末处理方式（仅工作日轮换生效）
    // 三个轮换模式单选按钮走同一条「存 → 刷新 → 提示」路径
    function applyRotationMode(mode, label) {
        if (root.rotationMode === mode) return
        root.rotationMode = mode
        root.doSave()
        root.refreshTodayStats()
        root.setResult(rotationResultText, qsTr("已切换为%1 ").arg(label) + root.saveStamp(), true)
    }

    function applyWeekendMode(mode) {
        if (!root.backend || root.weekendMode === mode) return
        var ok = false
        try {
            ok = root.backend.save_weekend_mode(mode)
        } catch (e) {
            console.error("[值日生] 周末处理方式保存失败: " + e)
        }
        if (!ok) {
            root.setResult(rotationResultText, qsTr("保存失败：周末处理方式无效"), false)
            return
        }
        root.weekendMode = mode
        root.setResult(rotationResultText, qsTr("周末处理已保存 ") + root.saveStamp(), true)
        root.refreshTodayStats()
        root.loadMonth(root.calYear, root.calMonth)
    }

    // ===== 轮换步长（每 N 个轮换单位算一次值日）=====
    function slotUnit() {
        if (root.rotationMode === "weekly") return qsTr("周")
        if (root.rotationMode === "workday") return qsTr("个工作日")
        return qsTr("天")
    }

    function slotDaysLabels() {
        var unit = root.slotUnit()
        var out = []
        for (var i = 1; i <= 6; i++) out.push(qsTr("每 %1 %2").arg(i).arg(unit))
        return out
    }

    function slotDaysHint() {
        var step = root.slotDays
        if (step <= 1) return qsTr("默认：每个轮换单位换一次")
        return qsTr("同一组连续值日 %1 %2后，再换下一组").arg(step).arg(root.slotUnit())
    }

    // ===== 临时合并（月历点选：该日与任意另一天合并计 1 档）=====
    function nextDayOf(iso) {
        if (!iso) return ""
        var p = iso.split("-")
        var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]))
        d.setDate(d.getDate() + 1)
        return d.getFullYear() + "-" + root.pad2(d.getMonth() + 1) + "-" + root.pad2(d.getDate())
    }

    // 某日已与之合并的日期；未合并返回空串（只查一次，两个入口共用）
    function mergePartnerOf(iso) {
        for (var i = 0; i < root.mergePairs.length; i++) {
            var p = root.mergePairs[i]
            if (p.a === iso) return p.b
            if (p.b === iso) return p.a
        }
        return ""
    }

    // 已合并则返回对方日期，否则给出默认的次日
    function selectedMergeDefault() {
        return root.mergePartnerOf(root.selectedDate) || root.nextDayOf(root.selectedDate)
    }

    function selectedIsMerged() {
        return root.mergePartnerOf(root.selectedDate) !== ""
    }

    function reloadMergePairs() {
        if (!root.backend) return
        root.mergePairs = root.backend.get_merge_pairs()
        root.refreshTodayStats()
        root.loadMonth(root.calYear, root.calMonth)
    }

    function applyMergePair(partner) {
        if (!root.backend || !root.selectedDate) return false
        var ok = false
        try {
            ok = root.backend.add_merge_pair(root.selectedDate, partner)
        } catch (e) {
            console.error("[值日生] 临时合并保存失败: " + e)
        }
        if (!ok) return false
        root.reloadMergePairs()
        return true
    }

    function clearMergeAt(day) {
        if (!root.backend || !day) return false
        var ok = false
        try {
            ok = root.backend.remove_merge_pair(day)
        } catch (e) {
            console.error("[值日生] 临时合并取消失败: " + e)
        }
        if (!ok) return false
        root.reloadMergePairs()
        return true
    }

    // 切换「点选配对日」模式
    function startMergePick() {
        if (!root.selectedDate) return
        root.mergePicking = !root.mergePicking
        if (root.mergePicking) {
            root.setResult(calResultText, qsTr("请再点选月历上的另一天，与其合并计 1 档"), true)
        }
    }

    // 把当前选中日与 partner 绑定为一对（月历点选 / 手输日期两条入口共用）
    function mergeSelectedWith(partner) {
        if (!root.selectedDate || !partner) return false
        if (partner === root.selectedDate) {
            root.setResult(calResultText, qsTr("不能与同一天合并"), false)
            return false
        }
        if (!root.applyMergePair(partner)) {
            root.setResult(calResultText, qsTr("合并失败：该日期已在其他配对中，或已达上限"), false)
            return false
        }
        root.setResult(calResultText, qsTr("已合并：%1 与 %2 合计 1 档 ").arg(root.selectedDate).arg(partner) + root.saveStamp(), true)
        root.mergePicking = false
        return true
    }

    // 配对模式下点月历某天：直接与选中日配对，不再切换选中日
    function pickMergeTarget(target) {
        if (!root.mergePicking) return false
        return root.mergeSelectedWith(target)
    }

    // 月历格子点击：配对模式下走配对，否则切换选中日
    function onCellTapped(iso) {
        if (root.mergePicking) {
            root.pickMergeTarget(iso)
            return
        }
        root.selectedDate = iso
    }

    function applySlotDays(step) {
        if (!root.backend || root.slotDays === step) return
        var ok = false
        try {
            ok = root.backend.save_slot_days(step)
        } catch (e) {
            console.error("[值日生] 轮换步长保存失败: " + e)
        }
        if (!ok) {
            root.setResult(rotationResultText, qsTr("保存失败：轮换步长无效"), false)
            return
        }
        root.slotDays = step
        root.setResult(rotationResultText, qsTr("轮换步长已保存：每 %1 %2换一次 ").arg(step).arg(root.slotUnit()) + root.saveStamp(), true)
        root.refreshTodayStats()
        root.loadMonth(root.calYear, root.calMonth)
    }

    // ===== 假期 / 月历 =====
    function validDate(s) {
        return /^\d{4}-\d{2}-\d{2}$/.test(s) && !isNaN(new Date(s).getTime())
    }

    function reloadHolidays() {
        root.holidaysData = root.clone(root.backend.get_holidays())
        root.refreshTodayStats()
    }

    function addHoliday(start, end, name) {
        if (!root.validDate(start)) return false
        if (!end || !root.validDate(end)) end = start
        var arr = root.holidaysData.concat([{ start: start, end: end, name: name }])
        if (root.backend.save_holidays(JSON.stringify(arr))) {
            root.reloadHolidays()
            root.loadMonth(root.calYear, root.calMonth)
            return true
        }
        return false
    }

    function removeHoliday(index) {
        var arr = root.holidaysData.filter(function(_, i) { return i !== index })
        if (root.backend.save_holidays(JSON.stringify(arr))) {
            root.reloadHolidays()
            root.loadMonth(root.calYear, root.calMonth)
        }
    }

    function loadMonth(y, mth) {
        if (!root.backend) return
        root.monthInfo = root.clone(root.backend.get_month_info(y, mth))
        root.calYear = root.monthInfo.year
        root.calMonth = root.monthInfo.month
    }

    function calShift(delta) {
        var y = root.calYear, m = root.calMonth + delta
        if (m < 1) { m = 12; y-- } else if (m > 12) { m = 1; y++ }
        root.loadMonth(y, m)
    }

    function selectedInfo() {
        if (!root.selectedDate) return null
        var days = root.monthInfo.days || []
        for (var i = 0; i < days.length; i++)
            if (days[i].date === root.selectedDate) return days[i]
        return null
    }

    function selectedHasSingleHoliday() {
        for (var i = 0; i < root.holidaysData.length; i++) {
            var h = root.holidaysData[i]
            if (h.start === root.selectedDate && h.end === root.selectedDate)
                return true
        }
        return false
    }

    function selectedCoveredByRange() {
        for (var i = 0; i < root.holidaysData.length; i++) {
            var h = root.holidaysData[i]
            if (h.start <= root.selectedDate && root.selectedDate <= h.end)
                return true
        }
        return false
    }

    function toggleSelectedHoliday() {
        if (!root.selectedDate || !root.backend) return false
        var arr = [], removed = false
        for (var i = 0; i < root.holidaysData.length; i++) {
            var h = root.holidaysData[i]
            if (!removed && h.start === root.selectedDate && h.end === root.selectedDate) {
                removed = true
                continue
            }
            arr.push(h)
        }
        if (!removed) {
            if (root.selectedCoveredByRange()) return false  // 多日假期覆盖，请在区间列表调整
            arr.push({ start: root.selectedDate, end: root.selectedDate, name: "" })
        }
        if (!root.backend.save_holidays(JSON.stringify(arr))) return false
        root.reloadHolidays()
        root.loadMonth(root.calYear, root.calMonth)
        return true
    }

    function applyTempSwap(day, groupIndex) {
        if (!root.backend) return false
        var ok = root.backend.set_temp_swap(day, groupIndex)
        if (ok) {
            root.refreshTodayStats()
            root.loadMonth(root.calYear, root.calMonth)
        }
        return ok
    }

    // ===== 考勤 =====
    function toggleMemberStatus(memberIndex) {
        if (!root.todayData) return
        var m = root.todayData.members[memberIndex]
        var next = (m && m.status === "absent") ? "normal" : "absent"
        if (root.backend.set_member_status(root.todayData.date, memberIndex, next))
            root.refreshTodayStats()
    }

    function formatRecordMembers(members) {
        var names = []
        for (var i = 0; i < members.length; i++) {
            var n = members[i].name || qsTr("未命名")
            if (members[i].status === "absent") n += qsTr("（假）")
            names.push(n)
        }
        return names.join("、")
    }

    // ===== 多套值日方案 =====
    function loadProfiles() {
        if (!root.backend) return
        root.profilesData = root.clone(root.backend.get_profiles())
        var cur = root.activeProfile()
        root.renameText = cur ? (cur.name || "") : ""
    }

    function activeProfile() {
        var items = root.profilesData.items || []
        for (var i = 0; i < items.length; i++) {
            if (items[i].id === root.profilesData.active) return items[i]
        }
        return items.length > 0 ? items[0] : null
    }

    function profileIndex() {
        var items = root.profilesData.items || []
        for (var i = 0; i < items.length; i++) {
            if (items[i].id === root.profilesData.active) return i
        }
        return 0
    }

    function profileNames() {
        var names = []
        var items = root.profilesData.items || []
        for (var i = 0; i < items.length; i++) names.push(items[i].name)
        return names
    }

    function otherProfileNames() {
        var names = []
        var items = root.profilesData.items || []
        for (var i = 0; i < items.length; i++) {
            if (items[i].id !== root.profilesData.active) names.push(items[i].name)
        }
        return names
    }

    function otherProfileId(i) {
        var items = root.profilesData.items || []
        var arr = []
        for (var k = 0; k < items.length; k++) {
            if (items[k].id !== root.profilesData.active) arr.push(items[k].id)
        }
        return arr[i] || ""
    }

    function switchProfile(pid) {
        if (!root.backend || !pid || pid === root.profilesData.active) return
        if (root.backend.switch_profile(pid)) root.loadData()
    }

    function addProfile() {
        if (!root.backend) return
        var id = root.backend.add_profile(root.newProfileName, root.copyCurrentProfile)
        if (id) {
            root.newProfileName = ""
            newProfileField.text = ""
            root.loadData()
        }
    }

    function renameCurrentProfile() {
        if (!root.backend) return
        if (root.backend.rename_profile(root.profilesData.active, root.renameText))
            root.loadData()
    }

    function deleteOtherProfile(i) {
        if (!root.backend) return
        if (root.backend.delete_profile(root.otherProfileId(i))) root.loadData()
    }

    // ===== 历史记录浏览 =====
    function loadHistoryData() {
        if (!root.backend) return
        root.historyOverview = root.clone(root.backend.get_history_overview())
        var months = root.historyOverview.months || []
        if (months.indexOf(root.historyMonth) < 0)
            root.historyMonth = months.length > 0 ? months[months.length - 1] : ""
        root.historyRecords = root.historyMonth
            ? root.clone(root.backend.get_history_month(root.historyMonth)).records
            : []
        // 成员筛选目标可能已不存在（清记录/换方案），回退全部成员
        if ((root.historyMember || "") !== ""
                && (root.historyOverview.members || []).indexOf(root.historyMember) < 0)
            root.historyMember = ""
    }

    function jumpHistoryMonth(index) {
        var months = root.historyOverview.months || []
        root.historyMonth = months[index] || ""
        root.historyRecords = root.historyMonth
            ? root.clone(root.backend.get_history_month(root.historyMonth)).records
            : []
    }

    function shiftHistoryMonth(delta) {
        var months = root.historyOverview.months || []
        if (months.length === 0) return
        var i = months.indexOf(root.historyMonth)
        i = Math.max(0, Math.min(months.length - 1, (i < 0 ? 0 : i) + delta))
        root.jumpHistoryMonth(i)
    }

    function setHistoryMember(index) {
        var members = root.historyOverview.members || []
        root.historyMember = index > 0 ? (members[index - 1] || "") : ""
    }

    function historyMonthTitle() {
        if (root.historyMonth === "") return qsTr("暂无记录")
        var p = root.historyMonth.split("-")
        return qsTr("%1 年 %2 月").arg(parseInt(p[0], 10) || 0).arg(parseInt(p[1], 10) || 0)
    }

    function weekdayLabel(iso) {
        var p = String(iso || "").split("-")
        if (p.length !== 3) return ""
        // 手动拆年月日构造 Date，避免 new Date(iso) 按 UTC 解析产生时区偏移
        var d = new Date(parseInt(p[0], 10), parseInt(p[1], 10) - 1, parseInt(p[2], 10))
        return qsTr("周") + "日一二三四五六".charAt(d.getDay())
    }

    function filterHistoryRecords() {
        var member = root.historyMember || ""
        if (member === "") return root.historyRecords
        var out = []
        for (var i = 0; i < root.historyRecords.length; i++) {
            var ms = root.historyRecords[i].members || []
            for (var j = 0; j < ms.length; j++) {
                if (ms[j].name === member) { out.push(root.historyRecords[i]); break }
            }
        }
        return out
    }

    // 注意：本属性必须声明在 filterHistoryRecords() 之后（QML 按声明顺序求值绑定）
    property var visibleHistory: root.filterHistoryRecords()
    property string visibleHistoryTitle: root.historyMonthTitle()

    // ===== 界面预览（模拟部件普通模式）=====
    function previewPeriod() {
        if (!root.todayData) return qsTr("第 1 周")
        var n = root.todayData.periodNumber || 1
        var step = root.todayData.slotDays || 1
        // 步长 > 1：periodNumber 表示第几次值日，括号内为本档进度
        if (step > 1)
            return qsTr("第 %1 次（%2/%3）").arg(n).arg(root.todayData.slotPosition || 1).arg(step)
        if (root.todayData.rotationMode === "daily") return qsTr("第 %1 天").arg(n)
        if (root.todayData.rotationMode === "workday") return qsTr("第 %1 轮").arg(n)
        return qsTr("第 %1 周").arg(n)
    }

    function previewName(m) {
        if (!root.showName) return ""
        var nm = (m.name && m.name.length > 0) ? m.name : qsTr("（未命名）")
        if (m.status === "absent") nm += qsTr("（假）")
        return nm
    }

    function previewTask(m) {
        return root.showTask ? (m.task || "") : ""
    }

    function previewPair(m) {
        var nm = root.previewName(m), t = root.previewTask(m)
        if (nm && t) {
            if (root.pairStyle === "dot") return nm + "·" + t
            if (root.pairStyle === "taskfirst") return t + "：" + nm
            return nm + qsTr("（%1）").arg(t)
        }
        return nm || t || "—"
    }

    function previewRows() {
        var ms = (root.todayData && root.todayData.members) ? root.todayData.members : []
        if (root.pairStyle === "columns") return []
        var out = []
        if (root.memberLayout === "inline") {
            var labels = []
            for (var i = 0; i < ms.length; i++) labels.push(root.previewPair(ms[i]))
            out.push({ task: "", names: [labels.join("、")] })
            return out
        }
        var taskIndex = ({})
        for (var j = 0; j < ms.length; j++) {
            var m = ms[j]
            if (root.memberLayout === "person") {
                out.push({ task: "", names: [root.previewPair(m)] })
                continue
            }
            // previewTask / previewName 各只取一次（原来 else-if 里取了两次）
            var t = root.previewTask(m)
            if (t) {
                var nm = root.previewName(m)
                if (taskIndex[t] === undefined) {
                    taskIndex[t] = out.length
                    out.push({ task: t, names: nm ? [nm] : [] })
                } else if (nm) {
                    out[taskIndex[t]].names.push(nm)
                }
            } else {
                var nm2 = root.previewName(m)
                if (nm2) out.push({ task: "", names: [nm2] })
            }
        }
        return out.filter(function(r) { return r.task !== "" || r.names.length > 0 })
    }

    function previewColumnRows() {
        if (root.pairStyle !== "columns") return []
        var ms = (root.todayData && root.todayData.members) ? root.todayData.members : []
        var out = []
        var taskIndex = ({})
        for (var i = 0; i < ms.length; i++) {
            var m = ms[i], nm = root.previewName(m), tk = root.previewTask(m)
            if (root.memberLayout === "task" && tk) {
                if (taskIndex[tk] === undefined) {
                    taskIndex[tk] = out.length
                    out.push({ left: tk, right: nm, isTask: true })
                } else if (nm) {
                    var prev = out[taskIndex[tk]].right
                    out[taskIndex[tk]].right = prev ? (prev + "、" + nm) : nm
                }
            } else {
                if (!nm && !tk) continue
                out.push({ left: nm || "—", right: tk, isTask: false })
            }
        }
        return out
    }

    onBackendChanged: loadData()
    Component.onCompleted: {
        root.reloadUpdateState()
        Qt.callLater(loadData)
    }

    // ===== 主布局：左侧导航 + 右侧可滚动内容 =====
    RowLayout {
        Layout.fillWidth: true
        spacing: 0

        // ---------- 左侧导航栏 ----------
        Rectangle {
            id: sidebar
            Layout.preferredWidth: 150
            Layout.fillHeight: true
            color: Theme.isDark() ? Qt.alpha("#FFFFFF", 0.04) : Qt.alpha("#000000", 0.03)

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 8
                spacing: 4

                Repeater {
                    model: root.navItems

                    delegate: Rectangle {
                        required property var modelData
                        required property int index

                        Layout.fillWidth: true
                        Layout.preferredHeight: 40
                        radius: 8
                        color: root.currentPage === index
                               ? (Theme.isDark() ? Qt.alpha("#FFFFFF", 0.12) : Qt.alpha("#000000", 0.08))
                               : "transparent"

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 10

                            Icon {
                                name: modelData.icon
                                width: 18
                                height: 18
                                color: root.currentPage === index
                                       ? Colors.proxy.primaryColor
                                       : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                            }

                            Text {
                                Layout.fillWidth: true
                                text: modelData.title
                                font.pixelSize: 13
                                font.weight: root.currentPage === index ? Font.DemiBold : Font.Normal
                                color: root.currentPage === index
                                       ? Colors.proxy.primaryColor
                                       : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                                elide: Text.ElideRight
                            }
                        }

                        TapHandler {
                            onTapped: root.currentPage = index
                        }
                    }
                }

                Item { Layout.fillHeight: true }
            }
        }

        // 分隔线
        Rectangle {
            Layout.preferredWidth: 1
            Layout.fillHeight: true
            color: Theme.isDark() ? Qt.alpha("#FFFFFF", 0.1) : Qt.alpha("#000000", 0.08)
        }

        // ---------- 右侧内容区 ----------
        ColumnLayout {
            id: contentColumn
            Layout.fillWidth: true
            Layout.leftMargin: 12
            spacing: 12

            // =====================================================
            // 页面 0：界面设置（组件显隐 + 大小 + 显示方式 + 预览）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 0
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_text_font_size_20_regular"
                    title: qsTr("组件管理")
                    description: qsTr("分别控制组名、姓名、职责、次数在部件中的显示与字号（9~28px）")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        ComponentVisRow {
                            labelText: qsTr("组名")
                            visibleFlag: root.showGroup
                            sizeValue: root.fontGroup
                            onVisToggled: { root.showGroup = checked; root.pushDisplaySettings() }
                            onSizeMoved: { root.fontGroup = value; root.pushDisplaySettings() }
                        }
                        ComponentVisRow {
                            labelText: qsTr("姓名")
                            visibleFlag: root.showName
                            sizeValue: root.fontName
                            onVisToggled: { root.showName = checked; root.pushDisplaySettings() }
                            onSizeMoved: { root.fontName = value; root.pushDisplaySettings() }
                        }
                        ComponentVisRow {
                            labelText: qsTr("职责")
                            visibleFlag: root.showTask
                            sizeValue: root.fontTask
                            onVisToggled: { root.showTask = checked; root.pushDisplaySettings() }
                            onSizeMoved: { root.fontTask = value; root.pushDisplaySettings() }
                        }
                        ComponentVisRow {
                            labelText: qsTr("次数")
                            visibleFlag: root.showMeta
                            sizeValue: root.fontMeta
                            onVisToggled: { root.showMeta = checked; root.pushDisplaySettings() }
                            onSizeMoved: { root.fontMeta = value; root.pushDisplaySettings() }
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_options_20_regular"
                    title: qsTr("显示方式")
                    description: qsTr("成员排列控制普通模式密度；姓名对应控制姓名与任务的配对样式（紧凑/普通均生效）")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12

                            Label { text: qsTr("成员排列"); opacity: 0.7; font.pixelSize: 12; Layout.preferredWidth: 72 }
                            RadioButton {
                                text: qsTr("合并一行")
                                checked: root.memberLayout === "inline"
                                onClicked: { root.memberLayout = "inline"; root.pushDisplaySettings() }
                            }
                            RadioButton {
                                text: qsTr("按岗位分行")
                                checked: root.memberLayout === "task"
                                onClicked: { root.memberLayout = "task"; root.pushDisplaySettings() }
                            }
                            RadioButton {
                                text: qsTr("每人一行")
                                checked: root.memberLayout === "person"
                                onClicked: { root.memberLayout = "person"; root.pushDisplaySettings() }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12

                            Label { text: qsTr("姓名对应"); opacity: 0.7; font.pixelSize: 12; Layout.preferredWidth: 72 }
                            ComboBox {
                                id: pairCombo
                                Layout.fillWidth: true
                                model: root.pairStyleLabels
                                currentIndex: root.pairStyleIndex()
                                onActivated: {
                                    root.pairStyle = root.pairStyleValues[index]
                                    root.pushDisplaySettings()
                                }
                            }
                        }

                        Switch {
                            text: qsTr("在部件中显示明日值日预告（紧凑 / 普通模式均生效）")
                            checked: root.showTomorrow
                            enabled: !!root.backend
                            onToggled: { root.showTomorrow = checked; root.pushDisplaySettings() }
                        }
                    }
                }

                // ---------- 实时预览 ----------
                Frame {
                    Layout.fillWidth: true
                    leftPadding: 18
                    rightPadding: 18
                    topPadding: 16
                    bottomPadding: 16

                    ColumnLayout {
                        anchors.fill: parent
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Icon { name: "ic_fluent_eye_20_regular"; size: 20 }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 0
                                Text {
                                    text: qsTr("预览")
                                    font.pixelSize: 14
                                    color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: qsTr("按当前显示设置模拟部件普通模式的效果")
                                    font.pixelSize: 12
                                    color: Theme.currentTheme.colors.textSecondaryColor
                                    wrapMode: Text.Wrap
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: previewInner.implicitHeight + 24
                            radius: 8
                            color: Theme.isDark() ? Qt.alpha("#FFFFFF", 0.05) : Qt.alpha("#000000", 0.03)

                            ColumnLayout {
                                id: previewInner
                                anchors.centerIn: parent
                                width: parent.width - 24
                                spacing: 6

                                // 头部：组名胶囊 + 次数 + 假期徽标
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    visible: root.showGroup || root.showMeta
                                             || (root.todayData && root.todayData.isHoliday)

                                    Rectangle {
                                        visible: root.showGroup
                                        Layout.preferredHeight: Math.max(22, previewGroupText.implicitHeight + 10)
                                        Layout.preferredWidth: previewGroupText.implicitWidth + 22
                                        radius: height / 2
                                        color: Colors.proxy.primaryColor

                                        Text {
                                            id: previewGroupText
                                            anchors.centerIn: parent
                                            text: root.todayData ? root.todayData.groupName : qsTr("第1组")
                                            color: "#FFFFFF"
                                            font.pixelSize: root.fontGroup
                                            font.weight: Font.DemiBold
                                        }
                                    }

                                    Text {
                                        visible: root.showMeta
                                        text: root.previewPeriod()
                                        font.pixelSize: root.fontMeta
                                        opacity: 0.6
                                    }

                                    Rectangle {
                                        visible: root.todayData && root.todayData.isHoliday
                                        Layout.preferredHeight: Math.max(18, previewHolidayText.implicitHeight + 8)
                                        Layout.preferredWidth: previewHolidayText.implicitWidth + 14
                                        radius: height / 2
                                        color: "#E5A100"

                                        Text {
                                            id: previewHolidayText
                                            anchors.centerIn: parent
                                            text: (root.todayData && root.todayData.holidayName)
                                                  ? root.todayData.holidayName : qsTr("假期中")
                                            color: "#FFFFFF"
                                            font.pixelSize: root.fontMeta
                                        }
                                    }

                                    Item { Layout.fillWidth: true }
                                }

                                // 成员区：非两列模式
                                Repeater {
                                    model: root.previewRowData

                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            visible: modelData.task !== ""
                                            text: modelData.task ? modelData.task + "：" : ""
                                            font.pixelSize: root.fontTask
                                            font.weight: Font.DemiBold
                                            color: Colors.proxy.primaryColor
                                        }

                                        Text {
                                            text: modelData.names.join("、")
                                            font.pixelSize: root.fontName
                                            font.weight: modelData.task !== "" ? Font.Normal : Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                            color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                                        }

                                        Item { Layout.fillWidth: true }
                                    }
                                }

                                // 成员区：两列对齐
                                Repeater {
                                    model: root.previewColRowData

                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            text: modelData.left
                                            font.pixelSize: modelData.isTask ? root.fontTask : root.fontName
                                            font.weight: Font.DemiBold
                                            color: modelData.isTask
                                                   ? Colors.proxy.primaryColor
                                                   : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                                            elide: Text.ElideRight
                                            Layout.preferredWidth: 110
                                        }

                                        Text {
                                            visible: modelData.right !== ""
                                            text: modelData.right
                                            font.pixelSize: root.fontTask
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                            color: Theme.isDark()
                                                   ? Qt.alpha("#FFFFFF", 0.6)
                                                   : Qt.alpha("#000000", 0.55)
                                        }

                                        Item { Layout.fillWidth: true }
                                    }
                                }

                                Text {
                                    visible: root.previewRowData.length === 0
                                             && root.previewColRowData.length === 0
                                    text: qsTr("（今日暂无值日成员，预览为空）")
                                    font.pixelSize: 12
                                    opacity: 0.5
                                }
                            }
                        }
                    }
                }
            }

            // =====================================================
            // 页面 1：人员设置（组别管理）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 1
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_people_20_regular"
                    title: qsTr("组别管理")
                    description: qsTr("选择要编辑的值日小组；修改组名与成员后点击保存")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            ComboBox {
                                id: groupCombo
                                Layout.preferredWidth: 180
                                model: root.groupNames
                                currentIndex: root.currentGroupIndex
                                onActivated: {
                                    root.currentGroupIndex = groupCombo.currentIndex
                                    root.bumpEdit()
                                }
                            }

                            Item { Layout.fillWidth: true }

                            Button {
                                text: qsTr("保存人员设置")
                                highlighted: true
                                onClicked: {
                                    root.doSave()
                                    root.refreshTodayStats()
                                    root.setResult(peopleResultText, qsTr("保存成功 ") + root.saveStamp(), true)
                                }
                            }
                        }

                        ResultText { id: peopleResultText }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_edit_20_regular"
                    title: qsTr("组名与成员")
                    description: qsTr("组名修改后点击确认；成员支持批量快速导入")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Label { text: qsTr("组名"); opacity: 0.7; font.pixelSize: 12 }
                            TextField {
                                id: groupNameField
                                Layout.preferredWidth: 180
                                placeholderText: qsTr("组名")
                                text: {
                                    root.editRev
                                    var g = root.groupAt(root.currentGroupIndex)
                                    return g ? g.name : ""
                                }
                                onTextEdited: {
                                    var g = root.groupAt(root.currentGroupIndex)
                                    if (g) g.name = text
                                }
                            }

                            Button {
                                text: qsTr("确认")
                                onClicked: {
                                    root.doSave()
                                    root.refreshTodayStats()
                                    root.bumpEdit()
                                    root.setResult(groupResultText, qsTr("组名已更新 ") + root.saveStamp(), true)
                                }
                            }

                            Button {
                                text: qsTr("删除该组")
                                enabled: root.groupsData.length > 0
                                onClicked: root.removeGroup(root.currentGroupIndex)
                            }

                            Button {
                                text: qsTr("快速导入")
                                onClicked: importPopup.open()
                            }

                            Button {
                                text: qsTr("新建组")
                                highlighted: true
                                onClicked: root.addGroup()
                            }

                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: groupResultText }

                        // 成员列表：序号 | 姓名 | 职责 | 移除
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.currentMembers.length > 0

                            Text { text: qsTr("#"); Layout.preferredWidth: 24; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("姓名"); Layout.fillWidth: true; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("职责"); Layout.fillWidth: true; opacity: 0.5; font.pixelSize: 12 }
                            Item { Layout.preferredWidth: 64 }
                        }

                        Repeater {
                            model: root.currentMembers

                            delegate: RowLayout {
                                required property int index

                                Layout.fillWidth: true
                                spacing: 8

                                Text {
                                    text: index + 1
                                    Layout.preferredWidth: 24
                                    opacity: 0.5
                                    font.pixelSize: 12
                                    horizontalAlignment: Text.AlignHCenter
                                }

                                TextField {
                                    Layout.fillWidth: true
                                    placeholderText: qsTr("姓名")
                                    text: root.memberField(root.currentGroupIndex, index, "name")
                                    onTextEdited: root.setMemberField(root.currentGroupIndex, index, "name", text)
                                }

                                TextField {
                                    Layout.fillWidth: true
                                    placeholderText: qsTr("任务，如：扫地")
                                    text: root.memberField(root.currentGroupIndex, index, "task")
                                    onTextEdited: root.setMemberField(root.currentGroupIndex, index, "task", text)
                                }

                                Button {
                                    Layout.preferredWidth: 64
                                    text: qsTr("移除")
                                    onClicked: root.removeMember(index)
                                }
                            }
                        }

                        Text {
                            visible: root.currentMembers.length === 0
                            text: qsTr("当前组还没有成员，点击下方按钮新增或快速导入")
                            opacity: 0.55
                            font.pixelSize: 12
                        }

                        Button {
                            text: qsTr("+ 新增成员")
                            onClicked: root.addMember()
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_table_20_regular"
                    title: qsTr("配置表")
                    description: qsTr("以通用 JSON 导入/导出分组与轮换配置；排班表为组别+成员+职责的 CSV 格式")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Button {
                                text: qsTr("导入配置表")
                                onClicked: {
                                    openDialog.title = qsTr("选择配置表")
                                    root.requestFile("importConfig", openDialog)
                                }
                            }

                            Button {
                                text: qsTr("导出配置表")
                                onClicked: {
                                    saveDialog.title = qsTr("导出配置表到…")
                                    root.requestFile("exportConfig", saveDialog)
                                }
                            }

                            Button {
                                text: qsTr("写出值日排班表…")
                                onClicked: root.requestScheduleFolder(4, "configTable")
                            }

                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: configTableResultText }
                    }
                }
            }

            // =====================================================
            // 页面 2：轮换管理（方案 + 轮换配置 + 起始日 + 月历 + 预览 + 导出）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 2
                spacing: 12
                Layout.fillWidth: true

                // ---------- 值日方案 ----------
                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_people_sync_20_regular"
                    title: qsTr("值日方案")
                    description: qsTr("每套方案独立保存分组、轮换、假期与考勤历史；界面显示与提醒为全局共用")

                    ComboBox {
                        Layout.preferredWidth: 200
                        enabled: !!root.backend
                        model: root.profileNames()
                        currentIndex: root.profileIndex()
                        onActivated: root.switchProfile(root.profilesData.items[index].id)
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_add_20_regular"
                    title: qsTr("新建方案")
                    description: qsTr("复制当前方案的分组与轮换设置，或从内置示例分组开始")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        TextField {
                            id: newProfileField
                            Layout.fillWidth: true
                            placeholderText: qsTr("新方案名称，如：双周方案")
                            onTextEdited: root.newProfileName = text
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            CheckBox {
                                text: qsTr("复制当前方案设置")
                                checked: root.copyCurrentProfile
                                onToggled: root.copyCurrentProfile = checked
                            }
                            Item { Layout.fillWidth: true }
                            Button {
                                text: qsTr("新建")
                                highlighted: true
                                enabled: !!root.backend
                                onClicked: root.addProfile()
                            }
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_rename_20_regular"
                    title: qsTr("重命名当前方案")
                    description: qsTr("修改上方下拉框中选中方案的名称")

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        TextField {
                            Layout.fillWidth: true
                            text: root.renameText
                            placeholderText: qsTr("方案名称")
                            onTextEdited: root.renameText = text
                        }
                        Button {
                            text: qsTr("重命名")
                            enabled: !!root.backend && root.renameText.trim() !== ""
                            onClicked: root.renameCurrentProfile()
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_delete_20_regular"
                    title: qsTr("删除方案")
                    description: qsTr("最后一个方案不可删除；被删方案的考勤历史将一并删除，不可恢复")

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        ComboBox {
                            id: deleteProfileCombo
                            Layout.preferredWidth: 200
                            model: root.otherProfileNames()
                        }
                        Button {
                            text: qsTr("删除所选方案")
                            enabled: !!root.backend && root.otherProfileNames().length > 0
                            onClicked: root.deleteOtherProfile(deleteProfileCombo.currentIndex)
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_arrow_sync_20_regular"
                    title: qsTr("轮换配置")
                    description: qsTr("选择轮换周期与步长（如两天算一次值日）；工作日轮换可单独设置周末的处理方式")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        RowLayout {
                            spacing: 12

                            RadioButton {
                                text: qsTr("每日轮换")
                                checked: root.rotationMode === "daily"
                                onClicked: root.applyRotationMode("daily", qsTr("每日轮换"))
                            }
                            RadioButton {
                                text: qsTr("工作日轮换")
                                checked: root.rotationMode === "workday"
                                onClicked: root.applyRotationMode("workday", qsTr("工作日轮换"))
                            }
                            RadioButton {
                                text: qsTr("每周轮换")
                                checked: root.rotationMode === "weekly"
                                onClicked: root.applyRotationMode("weekly", qsTr("每周轮换"))
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12

                            Label { text: qsTr("值日步长"); opacity: 0.7; font.pixelSize: 12; Layout.preferredWidth: 72 }
                            ComboBox {
                                id: slotDaysCombo
                                Layout.preferredWidth: 132
                                enabled: !!root.backend
                                model: root.slotDaysLabels()
                                currentIndex: Math.max(0, Math.min(root.slotDays, 6) - 1)
                                onActivated: root.applySlotDays(slotDaysCombo.currentIndex + 1)
                            }
                            Label {
                                Layout.fillWidth: true
                                text: root.slotDaysHint()
                                opacity: 0.55
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }
                        }

                        RowLayout {
                            spacing: 12
                            visible: root.rotationMode === "workday"

                            Label { text: qsTr("周末处理"); opacity: 0.7; font.pixelSize: 12 }
                            RadioButton {
                                text: qsTr("合并计一天")
                                checked: root.weekendMode === "merge"
                                onClicked: root.applyWeekendMode("merge")
                            }
                            RadioButton {
                                text: qsTr("周末不轮换")
                                checked: root.weekendMode === "skip"
                                onClicked: root.applyWeekendMode("skip")
                            }
                            RadioButton {
                                text: qsTr("周末逐日计档")
                                checked: root.weekendMode === "each"
                                onClicked: root.applyWeekendMode("each")
                            }
                        }

                        ResultText { id: rotationResultText }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_calendar_week_start_20_regular"
                    title: qsTr("轮换起始日期")
                    description: qsTr("轮换从此日期开始计数；失焦或回车自动保存")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            spacing: 8

                            TextField {
                                id: startField
                                text: root.startDateText
                                placeholderText: "YYYY-MM-DD"
                                onTextEdited: root.startDateText = text
                                onEditingFinished: {
                                    if (root.validDate(root.startDateText)) {
                                        root.doSave()
                                        root.refreshTodayStats()
                                        root.setResult(startResultText, qsTr("保存成功 ") + root.saveStamp(), true)
                                    } else {
                                        root.setResult(startResultText, qsTr("日期格式应为 YYYY-MM-DD"), false)
                                    }
                                }
                            }

                            Button {
                                text: qsTr("设为今天")
                                onClicked: {
                                    var d = new Date()
                                    root.startDateText = d.getFullYear() + "-"
                                                         + root.pad2(d.getMonth() + 1) + "-"
                                                         + root.pad2(d.getDate())
                                    startField.text = root.startDateText
                                    root.doSave()
                                    root.refreshTodayStats()
                                    root.setResult(startResultText, qsTr("已设为今天 ") + root.saveStamp(), true)
                                }
                            }

                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: startResultText }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_calendar_cancel_20_regular"
                    title: qsTr("假期安排")
                    description: qsTr("假期内不自动轮换；结束日期留空则按单日计算")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            TextField {
                                id: holidayStartField
                                Layout.preferredWidth: 120
                                Layout.minimumWidth: 80
                                placeholderText: qsTr("开始日期")
                            }
                            Text { text: "~"; opacity: 0.6 }
                            TextField {
                                id: holidayEndField
                                Layout.preferredWidth: 120
                                Layout.minimumWidth: 80
                                placeholderText: qsTr("结束可空")
                            }
                            TextField {
                                id: holidayNameField
                                Layout.fillWidth: true
                                Layout.minimumWidth: 90
                                placeholderText: qsTr("假期名称（可选）")
                                onAccepted: addHolidayBtn.clicked()
                            }
                            Button {
                                id: addHolidayBtn
                                text: qsTr("添加假期")
                                highlighted: true
                                onClicked: {
                                    var ok = root.addHoliday(
                                        holidayStartField.text.trim(),
                                        holidayEndField.text.trim(),
                                        holidayNameField.text.trim()
                                    )
                                    root.setResult(holidayResultText, ok ? qsTr("已添加假期") : qsTr("添加失败：日期格式应为 YYYY-MM-DD"), ok)
                                    if (ok) {
                                        holidayStartField.text = ""
                                        holidayEndField.text = ""
                                        holidayNameField.text = ""
                                    }
                                }
                            }
                        }

                        Repeater {
                            model: root.holidaysData

                            delegate: RowLayout {
                                required property var modelData
                                required property int index

                                Layout.fillWidth: true
                                spacing: 8

                                Rectangle {
                                    Layout.preferredHeight: 22
                                    Layout.preferredWidth: holidayTagText.implicitWidth + 16
                                    radius: 11
                                    color: Theme.isDark() ? Qt.alpha("#FFFFFF", 0.1) : Qt.alpha("#000000", 0.06)

                                    Text {
                                        id: holidayTagText
                                        anchors.centerIn: parent
                                        text: qsTr("假期")
                                        font.pixelSize: 11
                                        color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                                    }
                                }

                                Text {
                                    text: modelData.start === modelData.end
                                          ? modelData.start
                                          : modelData.start + " ~ " + modelData.end
                                    font.pixelSize: 13
                                }
                                Text {
                                    text: modelData.name ? "· " + modelData.name : ""
                                    font.pixelSize: 12
                                    opacity: 0.6
                                }

                                Item { Layout.fillWidth: true }

                                Button {
                                    text: qsTr("删除")
                                    onClicked: root.removeHoliday(index)
                                }
                            }
                        }

                        ResultText { id: holidayResultText }
                    }
                }

                // ---------- 月历：点选日期 → 放假 / 临时调班 ----------
                Frame {
                    Layout.fillWidth: true
                    leftPadding: 18
                    rightPadding: 18
                    topPadding: 16
                    bottomPadding: 16

                    ColumnLayout {
                        anchors.fill: parent
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            Icon { name: "ic_fluent_calendar_ltr_20_regular"; size: 20 }
                            Text {
                                text: root.calYear > 0 ? root.calYear + qsTr("年") + root.calMonth + qsTr("月") : qsTr("加载中…")
                                font.pixelSize: 14
                                color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                            }
                            Button {
                                text: qsTr("←")
                                onClicked: root.calShift(-1)
                            }
                            Button {
                                text: qsTr("→")
                                onClicked: root.calShift(1)
                            }
                            Button {
                                text: qsTr("本月")
                                onClicked: {
                                    var d = new Date()
                                    root.loadMonth(d.getFullYear(), d.getMonth() + 1)
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }

                        Label {
                            Layout.fillWidth: true
                            text: root.mergePicking
                                  ? qsTr("配对中：点选任意一天，即与 %1 合并计 1 档").arg(root.selectedDate)
                                  : qsTr("点选日期可标记放假 / 临时调班，或用下方按钮把两天配对计 1 档")
                            opacity: 0.55
                            font.pixelSize: 12
                            wrapMode: Text.WordWrap
                        }

                        GridLayout {
                            Layout.fillWidth: true
                            columns: 7
                            rowSpacing: 4
                            columnSpacing: 4

                            Repeater {
                                model: [qsTr("一"), qsTr("二"), qsTr("三"), qsTr("四"), qsTr("五"), qsTr("六"), qsTr("日")]

                                delegate: Text {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    horizontalAlignment: Text.AlignHCenter
                                    text: modelData
                                    font.pixelSize: 11
                                    opacity: 0.5
                                }
                            }

                            Repeater {
                                model: root.monthInfo.days

                                delegate: Rectangle {
                                    id: calCell
                                    required property var modelData

                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Layout.preferredHeight: 34
                                    radius: 6
                                    property bool selected: root.selectedDate === modelData.date

                                    color: selected
                                           ? (Theme.isDark() ? Qt.alpha(Colors.proxy.primaryColor, 0.35) : Qt.alpha(Colors.proxy.primaryColor, 0.25))
                                           : modelData.holidayName
                                             ? (Theme.isDark() ? Qt.alpha("#E5A100", 0.25) : "#FFF5DC")
                                             : modelData.isToday
                                               ? (Theme.isDark() ? Qt.alpha("#FFFFFF", 0.12) : Qt.alpha("#000000", 0.08))
                                               : (Theme.isDark() ? Qt.alpha("#FFFFFF", 0.04) : "transparent")
                                    border.width: selected ? 1 : (modelData.isSwap ? 1 : 0)
                                    border.color: selected ? Colors.proxy.primaryColor : "#E5A100"
                                    opacity: modelData.inMonth ? 1.0 : 0.35

                                    Text {
                                        anchors.centerIn: parent
                                        text: calCell.modelData.day
                                        font.pixelSize: 12
                                        font.bold: calCell.modelData.isToday
                                        color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                                    }

                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        anchors.bottomMargin: 3
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        width: 5; height: 5; radius: 2.5
                                        visible: calCell.modelData.isSwap
                                        color: "#E5A100"
                                    }

                                    // 临时合并：右侧竖条=已与另一天合并计 1 档
                                    Rectangle {
                                        anchors.right: parent.right
                                        anchors.rightMargin: 1
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 3
                                        height: Math.max(10, parent.height - 14)
                                        radius: 1.5
                                        visible: !!calCell.modelData.isMerge
                                        color: Colors.proxy.primaryColor
                                    }

                                    // 只调用一次外层函数：delegate 内每多一次 root 访问，
                                    // 静态检查就多一条作用域告警
                                    TapHandler {
                                        onTapped: root.onCellTapped(calCell.modelData.date)
                                    }
                                }
                            }
                        }

                        // 选中日期的操作区
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.selectedDate !== ""

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                Text {
                                    text: root.selectedDate
                                    font.pixelSize: 13
                                    font.bold: true
                                }
                                Text {
                                    text: {
                                        var info = root.selectedInfo()
                                        if (!info) return ""
                                        var s = info.groupName ? qsTr("值日：") + info.groupName : ""
                                        if (info.holidayName) s += (s ? " · " : "") + info.holidayName
                                        if (info.isSwap && info.autoGroupName)
                                            s += (s ? " · " : "") + qsTr("原：") + info.autoGroupName
                                        if (info.mergeWith)
                                            s += (s ? " · " : "") + qsTr("与 %1 合并计 1 档").arg(info.mergeWith)
                                        return s
                                    }
                                    font.pixelSize: 12
                                    opacity: 0.7
                                }
                                Item { Layout.fillWidth: true }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                CheckBox {
                                    id: calHolidayCheck
                                    text: qsTr("该日放假")
                                    checked: root.selectedHasSingleHoliday()
                                    onToggled: {
                                        var ok = root.toggleSelectedHoliday()
                                        if (!ok) {
                                            calHolidayCheck.checked = root.selectedHasSingleHoliday()
                                            root.setResult(calResultText, root.selectedCoveredByRange() ? qsTr("该日在多日假期内，请在上方假期列表中调整") : qsTr("操作失败"), false)
                                            return
                                        }
                                        root.setResult(calResultText, qsTr("已更新 ") + root.saveStamp(), true)
                                    }
                                }

                                Label { text: qsTr("临时调为"); opacity: 0.7; font.pixelSize: 12 }
                                ComboBox {
                                    id: calSwapCombo
                                    Layout.preferredWidth: 140
                                    model: root.groupNames
                                }
                                Button {
                                    text: qsTr("应用调班")
                                    onClicked: {
                                        var ok = root.applyTempSwap(root.selectedDate, calSwapCombo.currentIndex)
                                        root.setResult(calResultText, ok ? qsTr("已设置调班 ") + root.saveStamp() : qsTr("设置失败：请先新建分组"), ok)
                                    }
                                }
                                Button {
                                    text: qsTr("清除调班")
                                    onClicked: {
                                        var ok = root.applyTempSwap(root.selectedDate, -1)
                                        root.setResult(calResultText, ok ? qsTr("已清除调班") : qsTr("清除失败"), ok)
                                    }
                                }
                                Item { Layout.fillWidth: true }
                            }

                            // 临时合并入口：点按钮 → 再点月历上另一天，两天合计 1 档
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                visible: root.rotationMode !== "weekly"

                                Button {
                                    text: root.mergePicking ? qsTr("取消配对") : qsTr("任意两天配对计 1 档")
                                    highlighted: root.mergePicking
                                    enabled: root.selectedDate !== ""
                                    onClicked: root.startMergePick()
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: {
                                        if (root.mergePicking)
                                            return qsTr("请在上方月历点选另一天，或填写下方日期")
                                        if (root.selectedIsMerged())
                                            return qsTr("该日已与 %1 合并计 1 档").arg(root.selectedMergeDefault())
                                        return qsTr("把该日与任意另一天绑定，两天合计 1 档；临时生效，取消即恢复")
                                    }
                                    opacity: 0.6
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                }
                                Button {
                                    text: qsTr("取消合并")
                                    visible: root.selectedIsMerged()
                                    onClicked: {
                                        var ok = root.clearMergeAt(root.selectedDate)
                                        root.setResult(calResultText, ok ? qsTr("已取消合并 ") + root.saveStamp() : qsTr("取消失败"), ok)
                                    }
                                }
                            }

                            // 手输另一天（跨月配对时用得上）
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                visible: root.mergePicking && root.rotationMode !== "weekly"

                                Label { text: qsTr("该日与"); opacity: 0.7; font.pixelSize: 12 }
                                TextField {
                                    id: mergePartnerField
                                    Layout.preferredWidth: 120
                                    placeholderText: "YYYY-MM-DD"
                                    text: root.selectedMergeDefault()
                                }
                                Label { text: qsTr("合并计 1 档"); opacity: 0.7; font.pixelSize: 12 }
                                Button {
                                    text: qsTr("合并")
                                    onClicked: {
                                        var partner = mergePartnerField.text.trim()
                                        if (!root.validDate(partner)) {
                                            root.setResult(calResultText, qsTr("日期格式应为 YYYY-MM-DD"), false)
                                            return
                                        }
                                        root.mergeSelectedWith(partner)
                                    }
                                }
                                Item { Layout.fillWidth: true }
                            }

                            Label {
                                Layout.fillWidth: true
                                visible: root.rotationMode === "weekly"
                                text: qsTr("每周轮换以周为计档单位，不支持单日合并；如需两周一轮，请用上方的「值日步长」")
                                opacity: 0.6
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }

                            ResultText { id: calResultText }
                        }
                    }
                }

                // ---------- 本周值日预览 ----------
                Frame {
                    Layout.fillWidth: true
                    leftPadding: 18
                    rightPadding: 18
                    topPadding: 16
                    bottomPadding: 16

                    ColumnLayout {
                        anchors.fill: parent
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 18

                            Icon {
                                name: "ic_fluent_calendar_week_numbers_20_regular"
                                size: 22
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 0

                                Text {
                                    Layout.fillWidth: true
                                    text: qsTr("本周值日预览")
                                    font.pixelSize: 14
                                    color: Theme.isDark() ? "#FFFFFF" : "#1B1B1F"
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: root.weekSchedule && root.weekSchedule.monday
                                          ? root.weekSchedule.monday + " ~ " + root.weekSchedule.sunday
                                          : qsTr("周一至周日排班一览；临时调班的日期会高亮标记")
                                    font.pixelSize: 12
                                    color: Theme.currentTheme.colors.textSecondaryColor
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                }
                            }
                        }

                        GridLayout {
                            Layout.fillWidth: true
                            columns: 7
                            rowSpacing: 6
                            columnSpacing: 6

                            Repeater {
                                model: root.weekSchedule ? root.weekSchedule.days : []

                                delegate: Rectangle {
                                    required property var modelData

                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Layout.preferredHeight: 96
                                    radius: 8
                                    color: modelData.isToday
                                           ? (Theme.isDark() ? Qt.alpha(Colors.proxy.primaryColor, 0.25) : Qt.alpha(Colors.proxy.primaryColor, 0.12))
                                           : modelData.isHoliday
                                             ? (Theme.isDark() ? Qt.alpha("#FFFFFF", 0.04) : "#FFF5DC")
                                             : (Theme.isDark() ? Qt.alpha("#FFFFFF", 0.06) : Qt.alpha("#000000", 0.03))
                                    border.width: modelData.isSwap ? 1 : 0
                                    border.color: "#E5A100"

                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 6
                                        spacing: 2

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 4

                                            Text {
                                                text: modelData.weekday
                                                font.pixelSize: 11
                                                font.bold: true
                                                color: modelData.isToday ? Colors.proxy.primaryColor : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                                            }
                                            Text {
                                                text: modelData.date.slice(5)
                                                font.pixelSize: 10
                                                opacity: 0.6
                                            }
                                            Item { Layout.fillWidth: true }
                                            Rectangle {
                                                visible: modelData.isSwap
                                                implicitWidth: 18
                                                implicitHeight: 16
                                                Layout.preferredWidth: 18
                                                Layout.preferredHeight: 16
                                                radius: 8
                                                color: "#E5A100"

                                                Text {
                                                    anchors.centerIn: parent
                                                    text: qsTr("调")
                                                    font.pixelSize: 10
                                                    font.bold: true
                                                    color: "#FFFFFF"
                                                }
                                            }
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.isHoliday
                                                  ? (modelData.holidayName || qsTr("假期"))
                                                  : modelData.groupName
                                            font.pixelSize: 12
                                            font.bold: !modelData.isHoliday
                                            color: modelData.isHoliday ? "#B8860B" : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                                            elide: Text.ElideRight
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            Layout.fillHeight: true
                                            text: {
                                                if (modelData.isHoliday) return ""
                                                var names = []
                                                for (var i = 0; i < modelData.members.length; i++)
                                                    names.push(modelData.members[i].name)
                                                return names.join("、")
                                            }
                                            font.pixelSize: 10
                                            opacity: 0.7
                                            wrapMode: Text.WordWrap
                                            elide: Text.ElideRight
                                            maximumLineCount: 2
                                        }

                                        Text {
                                            visible: modelData.isSwap && modelData.autoGroupName
                                            Layout.fillWidth: true
                                            text: qsTr("原:") + modelData.autoGroupName
                                            font.pixelSize: 9
                                            color: "#E5A100"
                                            elide: Text.ElideRight
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ---------- 值日表导出 ----------
                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_table_20_regular"
                    title: qsTr("值日表导出")
                    description: qsTr("按当前轮换规则生成未来排班，逐日一行（含周末与假期标记）；选择目录后同时导出 Excel、CSV 和 HTML")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            WeekButton {
                                weeks: 2
                                onPicked: root.requestScheduleFolder(w)
                            }
                            WeekButton {
                                weeks: 4
                                accent: true
                                onPicked: root.requestScheduleFolder(w)
                            }
                            WeekButton {
                                weeks: 8
                                onPicked: root.requestScheduleFolder(w)
                            }

                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: scheduleResultText }
                    }
                }
            }

            // =====================================================
            // 页面 3：临时调整（本轮成员任务互换 / 临时改任务）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 3
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_people_swap_20_regular"
                    title: qsTr("本轮成员任务")
                    description: root.taskSwapDesc()

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        // 两人互换：各自选一名成员，点击即对调任务
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.taskRowData.length > 1

                            Label { text: qsTr("互换"); opacity: 0.7; font.pixelSize: 12 }
                            ComboBox {
                                id: swapACombo
                                Layout.preferredWidth: 150
                                model: root.taskMemberNames()
                            }
                            Label { text: qsTr("与"); opacity: 0.7; font.pixelSize: 12 }
                            ComboBox {
                                id: swapBCombo
                                Layout.preferredWidth: 150
                                model: root.taskMemberNames()
                                // 默认选中第 2 人，避免两个下拉同项导致「对调」按钮禁用
                                // （成员不足 2 人时整行隐藏，ComboBox 会自动收回为 0）
                                currentIndex: 1
                            }
                            Button {
                                text: qsTr("对调任务")
                                highlighted: true
                                enabled: swapACombo.currentIndex !== swapBCombo.currentIndex
                                onClicked: root.doSwapTasks(swapACombo.currentIndex,
                                                            swapBCombo.currentIndex)
                            }
                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: taskSwapResultText }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.taskRowData.length > 0

                            Text { text: qsTr("#"); Layout.preferredWidth: 24; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("姓名"); Layout.preferredWidth: 84; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("原任务"); Layout.fillWidth: true; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("本轮任务"); Layout.fillWidth: true; opacity: 0.5; font.pixelSize: 12 }
                            Item { Layout.preferredWidth: 64 }
                        }

                        Repeater {
                            model: root.taskRowData

                            delegate: RowLayout {
                                id: taskRow
                                required property var modelData

                                Layout.fillWidth: true
                                spacing: 8

                                Text {
                                    text: taskRow.modelData.index + 1
                                    Layout.preferredWidth: 24
                                    opacity: 0.5
                                    font.pixelSize: 12
                                    horizontalAlignment: Text.AlignHCenter
                                }
                                Text {
                                    text: taskRow.modelData.name || qsTr("（未命名）")
                                    Layout.preferredWidth: 84
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                                Text {
                                    text: taskRow.modelData.origTask || "—"
                                    Layout.fillWidth: true
                                    opacity: 0.55
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                                TextField {
                                    Layout.fillWidth: true
                                    placeholderText: qsTr("任务")
                                    text: taskRow.modelData.task
                                    // 只在回车 / 失焦时写后端：边打字边保存会刷新
                                    // todayData 并重建 delegate，输入框会失焦、光标跳位
                                    onEditingFinished: root.setTaskNow(taskRow.modelData.index, text)
                                }
                                Button {
                                    Layout.preferredWidth: 64
                                    text: qsTr("恢复")
                                    enabled: taskRow.modelData.changed
                                    onClicked: root.resetTaskAt(taskRow.modelData.index)
                                }
                            }
                        }

                        Text {
                            visible: root.taskRowData.length === 0
                            text: qsTr("当前没有值日成员，请先在「人员设置」中配置分组与成员")
                            opacity: 0.55
                            font.pixelSize: 12
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Button {
                                text: qsTr("全部恢复")
                                enabled: !!(root.todayData && root.todayData.taskSwapActive)
                                onClicked: root.clearAllTaskSwaps()
                            }
                            Label {
                                text: qsTr("只在当前这一轮生效，轮换到下一组 / 下一轮自动恢复")
                                opacity: 0.55
                                font.pixelSize: 12
                            }
                            Item { Layout.fillWidth: true }
                        }
                    }
                }
            }

            // =====================================================
            // 页面 4：请假管理（今日请假 + 手动换组 + 统计）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 4
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_person_prohibited_20_regular"
                    title: qsTr("今日请假")
                    description: {
                        var d = root.todayData
                        if (!d) return qsTr("暂无数据")
                        var s = d.date + " · " + d.groupName
                        if (d.isHoliday)
                            s += " · " + (d.holidayName || qsTr("假期中"))
                        if (d.switched)
                            s += " · " + qsTr("已手动调换")
                        return s
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Repeater {
                            model: root.todayData ? root.todayData.members : []

                            delegate: RowLayout {
                                required property var modelData
                                required property int index

                                Layout.fillWidth: true
                                spacing: 8

                                Text {
                                    text: (modelData.name && modelData.name.length > 0)
                                          ? modelData.name : qsTr("（未命名）")
                                    font.pixelSize: 14
                                    font.strikeout: modelData.status === "absent"
                                    opacity: modelData.status === "absent" ? 0.5 : 1.0
                                }
                                Text {
                                    text: modelData.task ? "· " + modelData.task : ""
                                    font.pixelSize: 12
                                    opacity: 0.55
                                }

                                Item { Layout.fillWidth: true }

                                Button {
                                    text: modelData.status === "absent"
                                          ? qsTr("恢复正常") : qsTr("标记请假")
                                    highlighted: modelData.status !== "absent"
                                    onClicked: root.toggleMemberStatus(index)
                                }
                            }
                        }

                        Text {
                            visible: !root.todayData || !root.todayData.members || root.todayData.members.length === 0
                            text: qsTr("今日没有值日成员")
                            opacity: 0.55
                            font.pixelSize: 12
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_arrow_sync_20_regular"
                    title: qsTr("手动换组")
                    description: qsTr("临时切换今日值日小组，不影响自动轮换规则；点击重置恢复自动计算结果")

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Button {
                            text: qsTr("上一组")
                            onClicked: { if (root.backend) root.backend.prev_group() }
                        }
                        Button {
                            text: qsTr("重置")
                            enabled: root.todayData ? root.todayData.offset !== 0 : false
                            onClicked: { if (root.backend) root.backend.reset_group() }
                        }
                        Button {
                            text: qsTr("下一组")
                            highlighted: true
                            onClicked: { if (root.backend) root.backend.next_group() }
                        }

                        Item { Layout.fillWidth: true }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_data_histogram_20_regular"
                    title: qsTr("值日统计")
                    description: qsTr("自动记录每日值日与请假，手动换组会标记为“调换”")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Text {
                                text: qsTr("已记录 %1 天值日").arg(root.statsData.days)
                                font.pixelSize: 13
                                opacity: 0.7
                            }

                            Item { Layout.fillWidth: true }

                            Button {
                                text: qsTr("清空记录")
                                enabled: root.statsData.days > 0
                                onClicked: clearHistoryPopup.open()
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.statsData.rows.length > 0

                            Text { text: qsTr("姓名"); Layout.preferredWidth: 120; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("值日次数"); Layout.preferredWidth: 80; opacity: 0.5; font.pixelSize: 12 }
                            Text { text: qsTr("请假次数"); Layout.preferredWidth: 80; opacity: 0.5; font.pixelSize: 12 }
                        }

                        Repeater {
                            model: root.statsData.rows

                            delegate: RowLayout {
                                required property var modelData

                                Layout.fillWidth: true
                                spacing: 8

                                Text { text: modelData.name; Layout.preferredWidth: 120; font.pixelSize: 13 }
                                Text { text: modelData.count; Layout.preferredWidth: 80; font.pixelSize: 13 }
                                Text {
                                    text: modelData.absent
                                    Layout.preferredWidth: 80
                                    font.pixelSize: 13
                                    color: modelData.absent > 0 ? "#E5594F" : (Theme.isDark() ? "#FFFFFF" : "#1B1B1F")
                                }
                            }
                        }

                        // ---------- 图表：最近 12 周值日天数 ----------
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.topMargin: 12
                            Layout.preferredHeight: 124
                            spacing: 4
                            visible: root.statsWeekBars.length > 0

                            Text {
                                text: qsTr("最近 12 周值日天数（下方橙色数字为该周请假人次）")
                                font.pixelSize: 13
                                font.bold: true
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                spacing: 4

                                Repeater {
                                    model: root.statsWeekBars

                                    delegate: ColumnLayout {
                                        required property var modelData
                                            id: weekCol

                                        Layout.fillWidth: true
                                        spacing: 3

                                        //柱子锚在底部对齐，高度按比例尺换算
                                        Item {
                                            Layout.fillWidth: true
                                            Layout.fillHeight: true

                                            Rectangle {
                                                anchors.bottom: parent.bottom
                                                anchors.horizontalCenter: parent.horizontalCenter
                                                width: 22
                                                height: weekCol.modelData.barHeight
                                                radius: 4
                                                color: Colors.proxy.primaryColor
                                            }
                                        }

                                        Text {
                                            Layout.alignment: Qt.AlignHCenter
                                            text: weekCol.modelData.label
                                            font.pixelSize: 10
                                            opacity: 0.6
                                        }

                                        Text {
                                            Layout.alignment: Qt.AlignHCenter
                                            text: weekCol.modelData.absent > 0 ? weekCol.modelData.absent + "假" : ""
                                            font.pixelSize: 9
                                            color: "#E5A100"
                                        }
                                    }
                                }
                            }
                        }

                        // ---------- 图表：各组值日天数 ----------
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.topMargin: 12
                            spacing: 6
                            visible: root.statsGroupBars.length > 0

                            Text {
                                text: qsTr("各组值日天数")
                                font.pixelSize: 13
                                font.bold: true
                            }

                            Repeater {
                                model: root.statsGroupBars

                                delegate: RowLayout {
                                    required property var modelData
                                        id: groupRow

                                    Layout.fillWidth: true
                                    spacing: 8

                                    Text {
                                        text: groupRow.modelData.name
                                        Layout.preferredWidth: 96
                                        font.pixelSize: 12
                                        elide: Text.ElideRight
                                    }

                                    // 进度条：底层轨道 + 按比例的前段
                                    Item {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 14

                                        Rectangle {
                                            anchors.fill: parent
                                            radius: 7
                                            color: Theme.isDark()
                                                   ? Qt.alpha("#FFFFFF", 0.08)
                                                   : Qt.alpha("#000000", 0.06)
                                        }

                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.verticalCenter: parent.verticalCenter
                                            height: parent.height
                                            width: Math.max(6, parent.width * groupRow.modelData.ratio)
                                            radius: 7
                                            color: Colors.proxy.primaryColor
                                        }
                                    }

                                    Text {
                                        text: groupRow.modelData.count
                                        Layout.preferredWidth: 34
                                        horizontalAlignment: Text.AlignRight
                                        font.pixelSize: 12
                                    }

                                    Text {
                                        text: groupRow.modelData.absent > 0 ? groupRow.modelData.absent + " 假" : ""
                                        Layout.preferredWidth: 40
                                        font.pixelSize: 11
                                        color: "#E5594F"
                                    }
                                }
                            }
                        }

                        Text {
                            Layout.topMargin: 6
                            text: qsTr("最近记录")
                            font.pixelSize: 13
                            font.bold: true
                            visible: root.statsData.recent.length > 0
                        }

                        Repeater {
                            model: root.statsData.recent

                            delegate: ColumnLayout {
                                required property var modelData

                                Layout.fillWidth: true
                                spacing: 2

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    Text {
                                        text: modelData.date
                                        font.pixelSize: 12
                                        opacity: 0.6
                                        Layout.preferredWidth: 86
                                    }
                                    Text {
                                        text: modelData.groupName
                                        font.pixelSize: 12
                                        font.bold: true
                                    }
                                    Text {
                                        visible: modelData.switched
                                        text: qsTr("调换")
                                        font.pixelSize: 10
                                        color: "#FFFFFF"
                                        Rectangle {
                                            anchors.fill: parent
                                            anchors.margins: -3
                                            radius: 6
                                            color: "#E5A100"
                                            z: -1
                                        }
                                    }

                                    Item { Layout.fillWidth: true }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: root.formatRecordMembers(modelData.members)
                                    font.pixelSize: 12
                                    opacity: 0.75
                                    wrapMode: Text.WordWrap
                                }
                            }
                        }
                    }
                }
            }

            // =====================================================
            // 页面 5：历史记录（按月翻查 + 成员筛选）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 5
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_history_20_regular"
                    title: qsTr("浏览范围")
                    description: qsTr("查看当前方案的过往值日与请假明细；考勤在正常使用后自动生成")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Button {
                                text: qsTr("‹")
                                enabled: root.historyMonth !== ""
                                onClicked: root.shiftHistoryMonth(-1)
                            }
                            ComboBox {
                                Layout.preferredWidth: 150
                                enabled: (root.historyOverview.months || []).length > 0
                                model: root.historyOverview.months || []
                                onActivated: root.jumpHistoryMonth(index)
                            }
                            Button {
                                text: qsTr("›")
                                enabled: root.historyMonth !== ""
                                onClicked: root.shiftHistoryMonth(1)
                            }
                            Item { Layout.fillWidth: true }
                            ComboBox {
                                Layout.preferredWidth: 150
                                model: [qsTr("全部成员")].concat(root.historyOverview.members || [])
                                onActivated: root.setHistoryMember(index)
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.visibleHistoryTitle
                                  + qsTr("　·　当前方案共 %1 天考勤").arg(root.historyOverview.total || 0)
                            font.pixelSize: 12
                            opacity: 0.65
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: qsTr("值日明细")
                    font.pixelSize: 13
                    font.bold: true
                    visible: root.visibleHistory.length > 0
                }

                Repeater {
                    model: root.visibleHistory

                    delegate: ColumnLayout {
                        id: historyRow
                        required property var modelData

                        Layout.fillWidth: true
                        spacing: 2

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Text {
                                Layout.preferredWidth: 128
                                text: historyRow.modelData.date + " "
                                      + root.weekdayLabel(historyRow.modelData.date)
                                font.pixelSize: 12
                                opacity: 0.6
                            }
                            Text {
                                text: historyRow.modelData.groupName
                                font.pixelSize: 12
                                font.bold: true
                            }
                            Text {
                                visible: historyRow.modelData.switched
                                text: qsTr("调换")
                                font.pixelSize: 10
                                color: "#FFFFFF"

                                Rectangle {
                                    anchors.fill: parent
                                    anchors.margins: -3
                                    radius: 6
                                    color: "#E5A100"
                                    z: -1
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.formatRecordMembers(historyRow.modelData.members)
                            font.pixelSize: 12
                            opacity: 0.75
                            wrapMode: Text.WordWrap
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    visible: root.visibleHistory.length === 0 && root.historyMonth !== ""
                    text: qsTr("该月没有当前方案的值日记录")
                    opacity: 0.55
                    font.pixelSize: 12
                }

                Text {
                    Layout.fillWidth: true
                    visible: root.historyMonth === ""
                    text: qsTr("暂无历史记录。考勤在使用部件/设置页后按天自动生成，请假可在「请假管理」中标记")
                    opacity: 0.55
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            // =====================================================
            // 页面 6：实验性功能
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 6
                spacing: 12
                Layout.fillWidth: true

                Text {
                    Layout.fillWidth: true
                    text: qsTr("此页功能较新，后续版本可能调整或移除")
                    opacity: 0.55
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_alert_20_regular"
                    title: qsTr("值日提醒")
                    description: qsTr("每天指定时间弹出系统通知，提醒今日值日生；需保持 Class Widgets 2 处于运行状态")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Switch {
                            text: qsTr("启用每日提醒")
                            checked: root.reminderEnabled
                            enabled: root.reminderSupported
                            onToggled: { root.reminderEnabled = checked; root.pushReminderSettings() }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            enabled: root.reminderSupported

                            Label { text: qsTr("提醒时间"); opacity: 0.7; font.pixelSize: 12 }
                            TextField {
                                id: reminderTimeField
                                Layout.preferredWidth: 92
                                text: root.reminderTime
                                placeholderText: "07:30"
                                horizontalAlignment: Text.AlignHCenter
                                onEditingFinished: {
                                    root.reminderTime = text.trim()
                                    root.pushReminderSettings()
                                }
                            }
                            CheckBox {
                                text: qsTr("假期不提醒")
                                checked: root.reminderSkipHoliday
                                onToggled: { root.reminderSkipHoliday = checked; root.pushReminderSettings() }
                            }
                            Item { Layout.fillWidth: true }
                            Button {
                                text: qsTr("立即测试提醒")
                                onClicked: root.testReminder()
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            visible: !root.reminderSupported
                            text: qsTr("当前 Class Widgets 版本不支持系统通知，更新到新版后即可使用值日提醒")
                            color: "#E5594F"
                            font.pixelSize: 12
                            wrapMode: Text.WordWrap
                        }

                        ResultText { id: reminderResultText }
                    }
                }
            }

            // =====================================================
            // 页面 7：备份 / 迁移
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 7
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_arrow_import_20_regular"
                    title: qsTr("备份内容")
                    description: qsTr("勾选需要导出或导入的内容；备份为通用 JSON 文件")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        CheckBox {
                            text: qsTr("界面设置（组件显隐、字号、显示方式）")
                            checked: root.backupDisplay
                            onToggled: root.backupDisplay = checked
                        }
                        CheckBox {
                            text: qsTr("值日方案与成员（整套备份）")
                            checked: root.backupPeople
                            onToggled: root.backupPeople = checked
                        }
                        CheckBox {
                            text: qsTr("轮换配置及方式（起始日、周期、假期、临时调班）")
                            checked: root.backupRotation
                            onToggled: root.backupRotation = checked
                        }
                        CheckBox {
                            text: qsTr("请假记录（每日考勤与统计）")
                            checked: root.backupHistory
                            onToggled: root.backupHistory = checked
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_save_20_regular"
                    title: qsTr("导出 / 导入")
                    description: qsTr("导出勾选内容到备份文件；导入时仅恢复勾选的分节")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Button {
                                text: qsTr("导出备份到…")
                                onClicked: {
                                    saveDialog.title = qsTr("导出备份到…")
                                    root.requestFile("exportBackup", saveDialog)
                                }
                            }

                            Button {
                                text: qsTr("从文件导入备份")
                                highlighted: true
                                onClicked: {
                                    openDialog.title = qsTr("选择备份文件")
                                    root.requestFile("importBackup", openDialog)
                                }
                            }

                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: backupResultText }
                    }
                }

                // ---------- 备用更新服务（官方广场不可用时的兜底）----------
                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_arrow_sync_20_regular"
                    title: qsTr("备用更新服务")
                    description: qsTr("官方插件广场不可用时的备用通道。填多个地址（每行一个）会按顺序自动依次尝试，前一个不通就用下一个；留空则只查内置的 GitHub Release")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Text {
                                text: qsTr("当前版本 %1").arg(root.updateState.current || "—")
                                font.pixelSize: 12
                                opacity: 0.7
                            }

                            Item { Layout.fillWidth: true }

                            Button {
                                text: root.updateState.status === "checking"
                                      ? qsTr("检查中…") : qsTr("检查更新")
                                enabled: root.updateState.status !== "checking"
                                onClicked: root.checkUpdateNow()
                            }

                            Button {
                                text: qsTr("前往下载")
                                highlighted: true
                                visible: root.updateState.status === "available"
                                        || root.updateState.status === "latest"
                                onClicked: root.openUpdateLink()
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.updateStatusText()
                            font.pixelSize: 12
                            wrapMode: Text.Wrap
                            color: root.updateState.status === "available" ? "#2E7D32" : "#888888"
                        }

                        CheckBox {
                            text: qsTr("每次启动时自动检查一次")
                            checked: root.updateAuto
                            onToggled: root.saveUpdateAuto(checked)
                        }

                        TextArea {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 62
                            placeholderText: qsTr("备用更新地址，一行一个（可留空；多个源会自动依次尝试）")
                            wrapMode: TextArea.NoWrap
                            text: root.updateSource
                            onActiveFocusChanged: {
                                if (!activeFocus) root.saveUpdateSource(text)
                            }
                        }

                        ResultText { id: updateResultText }
                    }
                }

            }

            // =====================================================
            // 页面 8：排班速查（按成员查未来值日 + .ics 日历导出）
            // =====================================================
            ColumnLayout {
                visible: root.currentPage === 8
                spacing: 12
                Layout.fillWidth: true

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_calendar_ltr_20_regular"
                    title: qsTr("谁哪天值日")
                    description: qsTr("按成员查未来值日日期，结果与值日表导出完全一致（含假期、周末与临时合并标记）")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Label { text: qsTr("成员"); opacity: 0.7; font.pixelSize: 12 }
                            ComboBox {
                                Layout.preferredWidth: 160
                                model: root.allMemberNames()
                                currentIndex: Math.max(0, root.allMemberNames().indexOf(root.calMember))
                                onActivated: root.applyCalMember(root.allMemberNames()[index])
                            }
                            Item { Layout.fillWidth: true }
                            WeekButton { weeks: 2; accent: root.calWeeks === 2; onPicked: root.applyCalWeeks(w) }
                            WeekButton { weeks: 4; accent: root.calWeeks === 4; onPicked: root.applyCalWeeks(w) }
                            WeekButton { weeks: 12; accent: root.calWeeks === 12; onPicked: root.applyCalWeeks(w) }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.memberSchedule.ok
                                  ? qsTr("未来 %1 周共 %2 天值日　·　最近一次：%3")
                                        .arg(root.calWeeks).arg(root.memberSchedule.total)
                                        .arg(root.memberSchedule.next)
                                  : root.memberSchedule.msg
                            font.pixelSize: 12
                            opacity: root.memberSchedule.ok ? 0.8 : 0.55
                            wrapMode: Text.WordWrap
                        }

                        Repeater {
                            model: root.visibleCalDays()

                            delegate: RowLayout {
                                id: calRow
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 8

                                Text {
                                    Layout.preferredWidth: 142
                                    text: calRow.modelData.date + "  " + calRow.modelData.weekday
                                    font.pixelSize: 12
                                    opacity: calRow.modelData.inDays === 0 ? 0.95 : 0.6
                                }
                                Text {
                                    text: calRow.modelData.group
                                    font.pixelSize: 12
                                    font.bold: true
                                }
                                Text {
                                    text: calRow.modelData.task
                                    font.pixelSize: 12
                                    opacity: 0.75
                                }
                                Text {
                                    visible: calRow.modelData.note.length > 0
                                    text: calRow.modelData.note
                                    font.pixelSize: 11
                                    color: "#E5A100"
                                    elide: Text.ElideRight
                                }
                                Item { Layout.fillWidth: true }
                                Text {
                                    text: calRow.modelData.inDays === 0
                                          ? qsTr("今天") : qsTr("%1 天后").arg(calRow.modelData.inDays)
                                    font.pixelSize: 11
                                    opacity: 0.55
                                }
                            }
                        }

                        Button {
                            visible: (root.memberSchedule.days || []).length > root.calLimit
                            text: qsTr("显示更多（共 %1 天）").arg(root.memberSchedule.total)
                            onClicked: root.calLimit += 30
                        }
                    }
                }

                SettingCard {
                    Layout.fillWidth: true
                    icon.name: "ic_fluent_calendar_week_numbers_20_regular"
                    title: qsTr("导出日历 (.ics)")
                    description: qsTr("把该成员未来的值日生成全天日历事件，可导入手机日历 / Outlook；重复导出会更新已有事件，不会叠出重复项")

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Button {
                                text: qsTr("导出 %1 的日历到…").arg(root.calMember || qsTr("（未选成员）"))
                                enabled: root.memberSchedule.ok
                                onClicked: root.requestCalendarFolder()
                            }
                            Item { Layout.fillWidth: true }
                        }

                        ResultText { id: calendarResultText }
                    }
                }
            }
        }
    }

    // ============================================================
    // 公共组件
    // ============================================================

    // 组件显隐 + 字号一行（界面设置页）
    component ComponentVisRow: RowLayout {
        id: visRow
        property string labelText: ""
        property bool visibleFlag: true
        property int sizeValue: 12
        signal visToggled(bool checked)
        signal sizeMoved(int value)

        Layout.fillWidth: true
        spacing: 10

        Text {
            text: visRow.labelText
            opacity: 0.7
            font.pixelSize: 12
            Layout.preferredWidth: 48
        }
        Switch {
            text: visRow.visibleFlag ? qsTr("显示") : qsTr("隐藏")
            checked: visRow.visibleFlag
            onToggled: visRow.visToggled(checked)
        }
        Slider {
            Layout.fillWidth: true
            from: 9
            to: 28
            stepSize: 1
            value: visRow.sizeValue
            enabled: visRow.visibleFlag
            onMoved: visRow.sizeMoved(Math.round(value))
        }
        Text {
            text: visRow.sizeValue + " px"
            font.pixelSize: 12
            Layout.preferredWidth: 44
            horizontalAlignment: Text.AlignRight
            opacity: visRow.visibleFlag ? 1 : 0.4
        }
    }

    // “未来 N 周”导出按钮
    // 只负责把周数抛出去；目录对话框由外层处理，避免在嵌套组件里引用外部 id
    component WeekButton: Button {
        id: weekBtn
        property int weeks: 1
        property bool accent: false
        signal picked(int w)

        highlighted: weekBtn.accent
        text: qsTr("未来 %1 周").arg(weekBtn.weeks)
        onClicked: weekBtn.picked(weekBtn.weeks)
    }

    // 通用保存结果文本
    component ResultText: Text {
        Layout.fillWidth: true
        font.pixelSize: 12
        wrapMode: Text.WordWrap
        visible: text.length > 0
    }

    // ============================================================
    // 弹窗
    // ============================================================

    // 快速导入成员（作用于当前组）
    Popup {
        id: importPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        focus: true
        width: 420
        padding: 20
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        ColumnLayout {
            anchors.fill: parent
            spacing: 10

            Text {
                Layout.fillWidth: true
                text: qsTr("批量导入成员")
                font.bold: true
                font.pixelSize: 16
            }

            Text {
                Layout.fillWidth: true
                text: qsTr("每行一个成员，导入到当前选中的组。格式：\n  姓名 任务\n  姓名,任务\n  姓名（仅姓名）")
                color: "#888"
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            TextArea {
                id: importArea
                Layout.fillWidth: true
                Layout.preferredHeight: 160
                placeholderText: qsTr("张三 扫地\n李四,擦黑板\n王五")
                wrapMode: TextArea.Wrap
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Item { Layout.fillWidth: true }

                Button {
                    text: qsTr("取消")
                    onClicked: importPopup.close()
                }

                Button {
                    text: qsTr("导入")
                    highlighted: true
                    onClicked: {
                        root.importMembers(root.currentGroupIndex, importArea.text)
                        importArea.text = ""
                        importPopup.close()
                    }
                }
            }
        }
    }

    // 清空历史确认弹窗（全局唯一）
    Popup {
        id: clearHistoryPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: 320
        padding: 20
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            Text {
                Layout.fillWidth: true
                text: qsTr("确定清空全部值日记录吗？")
                font.pixelSize: 15
                font.bold: true
                wrapMode: Text.WordWrap
            }
            Text {
                Layout.fillWidth: true
                text: qsTr("清空后无法恢复，不影响分组与轮换设置。")
                font.pixelSize: 12
                opacity: 0.6
                wrapMode: Text.WordWrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Item { Layout.fillWidth: true }
                Button {
                    text: qsTr("取消")
                    onClicked: clearHistoryPopup.close()
                }
                Button {
                    text: qsTr("清空")
                    highlighted: true
                    onClicked: {
                        root.backend.clear_history()
                        root.refreshTodayStats()
                        clearHistoryPopup.close()
                    }
                }
            }
        }
    }

    // ============================================================
    // 系统文件对话框（QtQuick.Dialogs，Windows 下为原生对话框）
    // ============================================================

    FileDialog {
        id: saveDialog
        fileMode: FileDialog.SaveFile
        title: qsTr("导出到…")
        defaultSuffix: "json"
        nameFilters: [qsTr("JSON 文件 (*.json)"), qsTr("所有文件 (*)")]

        onAccepted: {
            var p = root.dialogPath(saveDialog)
            if (!p) return

            if (root.fileDialogAction === "exportConfig") {
                var r = root.backend.export_config(p)
                root.setResult(configTableResultText, r.ok ? qsTr("已导出到：") + r.msg : qsTr("导出失败：") + r.msg, r.ok)
            } else if (root.fileDialogAction === "exportBackup") {
                var rb = root.backend.export_backup(
                    p, root.backupDisplay, root.backupPeople,
                    root.backupRotation, root.backupHistory
                )
                root.setResult(backupResultText, rb.ok ? qsTr("已导出到：") + rb.msg : qsTr("导出失败：") + rb.msg, rb.ok)
            }
            root.fileDialogAction = ""
        }

        onRejected: root.fileDialogAction = ""
    }

    FileDialog {
        id: openDialog
        fileMode: FileDialog.OpenFile
        title: qsTr("选择文件")
        nameFilters: [qsTr("JSON 文件 (*.json)"), qsTr("所有文件 (*)")]

        onAccepted: {
            var p = root.dialogPath(openDialog)
            if (!p) return

            if (root.fileDialogAction === "importConfig") {
                // 先弹出确认，避免误覆盖现有分组与轮换
                root.pendingImportPath = p
                importConfigPopup.open()
            } else if (root.fileDialogAction === "importBackup") {
                var r = root.backend.import_backup(
                    p, root.backupDisplay, root.backupPeople,
                    root.backupRotation, root.backupHistory
                )
                root.setResult(backupResultText, r.ok ? r.msg : qsTr("导入失败：") + r.msg, r.ok)
                if (r.ok) root.loadData()
            }
            root.fileDialogAction = ""
        }

        onRejected: root.fileDialogAction = ""
    }

    // 值日表导出目录（CSV + HTML 两个文件，故用目录对话框）
    FolderDialog {
        id: folderDialog
        title: qsTr("选择导出目录")

        onAccepted: {
            var p = root.dialogPath(folderDialog)
            if (!p) return

            if (root.scheduleSink === "calendar") {
                var rc = root.backend.export_member_calendar(root.calMember, root.pendingWeeks, p)
                root.setResult(calendarResultText, rc.ok ? rc.msg : qsTr("导出失败：") + rc.msg, rc.ok)
            } else {
                var r = root.backend.export_schedule(root.pendingWeeks, p)
                var sink = root.scheduleSink === "configTable" ? configTableResultText
                                                               : scheduleResultText
                root.setResult(sink, r.ok ? r.msg : qsTr("导出失败：") + r.msg, r.ok)
            }
        }
    }

    // 导入配置表确认弹窗
    Popup {
        id: importConfigPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        focus: true
        width: 420
        padding: 20
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        ColumnLayout {
            anchors.fill: parent
            spacing: 10

            Text {
                Layout.fillWidth: true
                text: qsTr("导入配置表")
                font.bold: true
                font.pixelSize: 16
            }

            Text {
                Layout.fillWidth: true
                text: qsTr("导入后分组、轮换与假期将被覆盖")
                color: "#888"
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            Frame {
                Layout.fillWidth: true

                Text {
                    anchors.fill: parent
                    text: root.pendingImportPath || qsTr("（未选择文件）")
                    font.pixelSize: 12
                    wrapMode: Text.WrapAnywhere
                    color: root.pendingImportPath ? "#333" : "#888"
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Item { Layout.fillWidth: true }

                Button {
                    text: qsTr("取消")
                    onClicked: importConfigPopup.close()
                }

                Button {
                    text: qsTr("导入")
                    highlighted: true
                    onClicked: {
                        var r = root.backend.import_config(root.pendingImportPath)
                        root.setResult(configTableResultText, r.ok ? r.msg : qsTr("导入失败：") + r.msg, r.ok)
                        if (r.ok) root.loadData()
                        importConfigPopup.close()
                    }
                }
            }
        }
    }

    Connections {
        target: root.backend
        function onDutyChanged() { root.refreshTodayStats() }
        function onUpdateReady() { root.reloadUpdateState() }
    }
}
