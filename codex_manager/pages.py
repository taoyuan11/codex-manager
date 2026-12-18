from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QLineEdit,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .account_menu import AccountMenu, authorization_label
from .api import CPAMP
from .directory import STATUS, WARNING, Account
from .overview import empty_box
from .sms_panel import SmsPanel
from .style import (
    CheckBox,
    Combo,
    GroupCombo,
    Search,
    button,
    card,
    label,
    refresh_glyph,
    row,
    rule,
)
from .tables import AccountTable, event_table, expiry_item, fill_events, item, quota_item
from .update_panel import UpdatePanel


def page_layout(parent):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(16)
    return layout


def search_for(parent, placeholder):
    search = Search(placeholder)
    hotkey = QShortcut(QKeySequence.Find, parent)
    hotkey.activated.connect(search.setFocus)
    hotkey.activated.connect(search.selectAll)
    return search


class Accounts(QWidget):
    action = Signal(str)
    row_action = Signal(str, object)
    group_changed = Signal()

    def __init__(self):
        super().__init__()
        self.data: list[Account] = []
        self.visible: list[Account] = []
        self.busy = False
        body = page_layout(self)
        self.search = search_for(self, "搜索邮箱、分组、标签或备注")
        self.filter = Combo()
        self.filter.setAccessibleName("账号状态")
        self.filter.addItem("全部状态", "")
        self.filter.addItem("需要关注", "warning")
        for key, name in STATUS.items():
            self.filter.addItem(name, key)
        self.groups = GroupCombo()
        self.groups.setAccessibleName("分组")
        self.filter.setFixedWidth(124)
        for combo in (self.groups, self.filter):
            combo.currentIndexChanged.connect(self.apply_filter)
        self.groups.currentIndexChanged.connect(self.group_changed)
        self.search.textChanged.connect(self.apply_filter)
        self.reset = button("清除筛选", self.reset_filter, kind="flat")
        self.quota = button("刷新列表额度", lambda: self.action.emit("quota"), "sync")
        body.addLayout(row(self.search, self.groups, self.filter, self.reset, self.quota))
        self.listing = QStackedWidget()
        self.empty_import = button("导入账号", lambda: self.action.emit("import"), "plus", "primary")
        self.listing.addWidget(
            empty_box(
                "users",
                "还没有账号",
                "导入账号清单后，就能在这里管理账号与授权状态。",
                self.empty_import,
            )
        )
        self.listing.addWidget(
            empty_box(
                "search",
                "未找到匹配的账号",
                "试试其他关键词或分组。",
                button("清除筛选", self.reset_filter),
            )
        )
        panel, layout = card(0, 0)
        self.table = AccountTable()
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.table.viewport().update)
        self.clock.start(60000)
        self.table.setAccessibleName("账号列表")
        self.table.setObjectName("accounts")
        self.table.horizontalHeaderItem(0).setToolTip("全选或清除当前筛选结果")
        self.table.horizontalHeaderItem(1).setToolTip("邮箱、标签与备注")
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.table.cellDoubleClicked.connect(self.on_double_click)
        self.table.menu_requested.connect(self.show_menu)
        layout.setContentsMargins(1, 9, 1, 1)
        layout.addWidget(self.table, 1)
        layout.addWidget(rule())
        self.count = label("", "muted")
        self.hint = label("", "muted")
        self.select_pending = button("选中未授权", self.select_unauthorized, kind="flat")
        self.select_pending.setToolTip("替换当前勾选，只选中筛选结果中状态为「待授权」的账号")
        self.clear = button("取消选择", self.table.clearSelection, kind="flat")
        self.start = button("浏览器授权", lambda: self.action.emit("authorize"), "open", "primary")
        self.bind = button("关联记录", lambda: self.action.emit("link"), "link", "subtle")
        self.details = button("详情", lambda: self.action.emit("details"), "panel", "subtle")
        self.edit = button("编辑", lambda: self.action.emit("edit"), "edit", "subtle")
        self.remove = button("移除", lambda: self.action.emit("remove"), "trash", "delete")
        self.remove.setToolTip("仅移除本地记录")
        footer = QFrame()
        footer.setFixedHeight(62)
        actions = row(
            self.count,
            self.select_pending,
            self.clear,
            None,
            self.hint,
            self.remove,
            self.details,
            self.edit,
            self.bind,
            self.start,
            gap=8,
        )
        actions.setContentsMargins(17, 0, 17, 0)
        footer.setLayout(actions)
        layout.addWidget(footer)
        self.listing.addWidget(panel)
        body.addWidget(self.listing, 1)
        shortcut = QShortcut(QKeySequence(Qt.Key_Escape), self)
        shortcut.activated.connect(self.table.clearSelection)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_filters()
        self.table.fit_columns(self.width())

    def fit_filters(self):
        # Leave room for the search field, state selector, reset and refresh actions.
        available = self.width() - 240 - self.filter.width() - self.quota.sizeHint().width()
        if not self.reset.isHidden():
            available -= self.reset.sizeHint().width()
        self.groups.fit(available)
        self.search.setPlaceholderText(
            "搜索账号" if available - self.groups.width() < 40 else "搜索邮箱、分组、标签或备注"
        )

    def on_double_click(self, row, col):
        role = self.table.roles[col]
        if role in {"quota", "expiry"}:
            self.row_action.emit("details", self.visible[row])
        elif role not in {"pick", "more"}:
            self.row_action.emit("edit", self.visible[row])

    def show_menu(self, row, anchor):
        if self.busy:
            return
        account = self.visible[row]
        menu = AccountMenu(self, account)
        self.table.menu_row = row
        self.table.viewport().update()
        try:
            selected = menu.exec(menu.position_for(anchor))
        finally:
            self.table.menu_row = -1
            self.table.viewport().update()
            menu.deleteLater()
        if selected:
            self.row_action.emit(selected.data(), account)

    def selected(self):
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        return [self.visible[i] for i in rows if i < len(self.visible)]

    def select_rows(self, rows):
        model = self.table.model()
        selection = QItemSelection()
        for i in rows:
            selection.select(model.index(i, 0), model.index(i, self.table.columnCount() - 1))
        self.table.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)

    def select_unauthorized(self):
        self.select_rows(i for i, account in enumerate(self.visible) if account.state == "new")

    def selection_changed(self):
        selected = self.selected()
        count = len(selected)
        self.count.setText(f"已选 {count} 个账号" if count else f"共 {len(self.visible)} 个账号")
        self.select_pending.setEnabled(not self.busy and any(a.state == "new" for a in self.visible))
        if count == 1:
            self.hint.hide()
        self.clear.setVisible(count > 0)
        self.remove.setVisible(count > 0)
        self.remove.setEnabled(count > 0 and not self.busy)
        self.empty_import.setEnabled(not self.busy)
        self.quota.setText("刷新所选额度" if count else "刷新列表额度")
        self.quota.setEnabled(bool(self.visible) and not self.busy)
        scope = f"选中的 {count}" if count else f"当前列表的 {len(self.visible)}"
        self.quota.setToolTip(f"通过服务器查询{scope} 个账号的额度，跳过无法确认关联的账号")
        for b in (self.bind, self.edit, self.details):
            b.setVisible(count == 1)
            b.setEnabled(count == 1 and not self.busy)
        eligible = [a for a in selected if a.can_authorize]
        self.start.setVisible(count > 0)
        self.start.setEnabled(bool(eligible) and not self.busy)
        if count == 1:
            a = selected[0]
            self.start.setText(authorization_label(a))
            self.bind.setObjectName("primary" if a.state == "choose" else "subtle")
            self.bind.style().unpolish(self.bind)
            self.bind.style().polish(self.bind)
            refresh_glyph(self.bind)
        elif count > 1:
            self.start.setText("批量授权")
            notes = []
            if linked := sum(bool(a.remote_id) for a in eligible):
                notes.append(f"重新授权 {linked} 个")
            if skipped := count - len(eligible):
                notes.append(f"跳过 {skipped} 个待选择账号")
            self.hint.setText("，".join(notes) or "按列表顺序逐个授权")
        else:
            self.hint.setText("双击额度或到期日查看详情，双击账号编辑")
        if count != 1:
            self.hint.show()

    def reset_filter(self):
        self.show_filter()

    def show_filter(self, state="", group=None):
        controls = (self.search, self.groups, self.filter)
        for w in controls:
            w.blockSignals(True)
        self.search.clear()
        self.groups.setCurrentIndex(max(0, self.groups.findData(group)))
        self.filter.setCurrentIndex(max(0, self.filter.findData(state)))
        for w in controls:
            w.blockSignals(False)
        self.table.clearSelection()
        self.apply_filter()
        self.group_changed.emit()

    def refresh(self, accounts):
        self.data = accounts
        previous = self.groups.currentData()
        self.groups.blockSignals(True)
        self.groups.clear()
        self.groups.addItem("全部分组", None)
        for name in sorted({a.group_name for a in accounts}, key=lambda n: (not n, n.lower())):
            self.groups.addItem(name or "未分组", name)
        self.groups.setCurrentIndex(max(0, self.groups.findData(previous)))
        self.groups.blockSignals(False)
        self.apply_filter()

    def apply_filter(self):
        selected = {a.id for a in self.selected()}
        group, state = self.groups.currentData(), self.filter.currentData()
        needle = self.search.text().strip().lower()
        self.reset.setVisible(bool(needle or state or group is not None))
        self.fit_filters()
        self.visible = [
            a
            for a in self.data
            if (group is None or a.group_name == group)
            and (not state or a.state == state or (state == "warning" and a.state in WARNING))
            and needle in f"{a.email} {a.group_name or '未分组'} {a.tags} {a.note}".lower()
        ]
        self.listing.setCurrentIndex(2 if self.visible else int(bool(self.data)))
        for control in (self.search, self.groups, self.filter, self.quota):
            control.setVisible(bool(self.data))
        t = self.table
        t.blockSignals(True)
        t.setUpdatesEnabled(False)
        try:
            t.clearSelection()
            t.setRowCount(len(self.visible))
            for i, a in enumerate(self.visible):
                extra = "  ·  ".join(s for s in (a.tags, " ".join(a.note.splitlines())) if s)
                tooltip = "\n".join(s for s in (a.email, a.tags, a.note) if s)
                for j, v in enumerate(
                    (
                        item("", tip="选择账号"),
                        item(a.email, extra, tooltip),
                        item(STATUS[a.state]),
                        item(a.plan.title()),
                        item(a.group_name or "未分组"),
                        quota_item(a),
                        expiry_item(a),
                        item(a.authorized_at[5:16], tip=a.authorized_at),
                        item(a.synced_at[5:16], tip=a.synced_at),
                        item("", tip="更多操作"),
                    )
                ):
                    t.setItem(i, j, v)
            self.select_rows(i for i, a in enumerate(self.visible) if a.id in selected)
            t.fit_groups()
        finally:
            t.setUpdatesEnabled(True)
            t.blockSignals(False)
        t.horizontalHeader().viewport().update()
        self.selection_changed()


class Events(QWidget):
    def __init__(self):
        super().__init__()
        body = page_layout(self)
        self.search = search_for(self, "搜索邮箱、结果或说明")
        self.search.setMaximumWidth(410)
        self.filter = Combo(["全部结果", "完成", "失败", "取消"])
        self.filter.setFixedWidth(140)
        self.filter.setAccessibleName("授权结果")
        self.count = label("", "muted")
        body.addLayout(row(self.search, self.filter, None, self.count))
        self.listing = QStackedWidget()
        self.table = event_table()
        panel, layout = card(0, 0)
        layout.setContentsMargins(1, 9, 1, 8)
        layout.addWidget(self.table)
        self.listing.addWidget(
            empty_box("clock", "暂无授权记录", "完成浏览器授权后，可以在这里查看结果。")
        )
        self.listing.addWidget(
            empty_box(
                "search",
                "未找到匹配的记录",
                "尝试其他关键词或结果类型。",
                button("清除筛选", self.reset),
            )
        )
        self.listing.addWidget(panel)
        body.addWidget(self.listing, 1)
        self.data = []
        self.search.textChanged.connect(self.apply_filter)
        self.filter.currentIndexChanged.connect(self.apply_filter)

    def reset(self):
        self.filter.setCurrentIndex(0)
        self.search.clear()

    def refresh(self, history):
        self.data = history
        self.apply_filter()

    def apply_filter(self):
        query = self.search.text().strip().lower()
        result = self.filter.currentText() if self.filter.currentIndex() > 0 else ""
        visible = [
            e for e in self.data if query in " ".join(e).lower() and (not result or e[2] == result)
        ]
        self.count.setText(f"共 {len(visible)} 条记录")
        self.listing.setCurrentIndex(2 if visible else int(bool(self.data)))
        fill_events(self.table, visible)


class Themes(QFrame):
    currentIndexChanged = Signal(int)
    MODES = ("light", "dark", "system")

    def __init__(self):
        super().__init__()
        self.setObjectName("tray")
        self.setAccessibleName("界面主题")
        self.choices = QButtonGroup(self)
        layout = row(gap=3)
        layout.setContentsMargins(3, 3, 3, 3)
        self.setLayout(layout)
        for mode, title, name in (
            ("system", "跟随系统", "monitor"),
            ("light", "浅色", "sun"),
            ("dark", "深色", "moon"),
        ):
            b = button(title, glyph=name, kind="segment")
            b.setCheckable(True)
            self.choices.addButton(b, self.MODES.index(mode))
            layout.addWidget(b)
        self.set_mode("system")
        self.choices.idClicked.connect(self.currentIndexChanged)

    @property
    def mode(self):
        return self.MODES[self.choices.checkedId()]

    def set_mode(self, mode):
        self.setCurrentIndex(self.MODES.index(mode if mode in self.MODES else "system"))

    def setCurrentIndex(self, index):
        if self.choices.checkedId() != index:
            self.choices.button(index).setChecked(True)
            self.currentIndexChanged.emit(index)


class Settings(QWidget):
    def __init__(self):
        super().__init__()
        body = page_layout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        scroll.setWidget(inner)
        body.addWidget(scroll, 1)
        sections = page_layout(inner)
        sections.setContentsMargins(0, 0, 6, 0)
        panel, layout = card(23, 17)
        self.test = button("测试连接", glyph="plug")
        heading = QVBoxLayout()
        heading.setSpacing(4)
        heading.addWidget(label("服务连接", "section"))
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        heading.addWidget(self.hint)
        self.mode = Combo(["CPA 直连", CPAMP])
        self.mode.setFixedWidth(136)
        self.mode.setAccessibleName("服务类型")
        connection_row = row(heading, self.mode, self.test)
        connection_row.setStretch(0, 1)
        layout.addLayout(connection_row)
        layout.addWidget(rule())
        self.server = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.server_title, self.key_title = label(""), label("")
        for title, field in ((self.server_title, self.server), (self.key_title, self.key)):
            title.setFixedWidth(98)
            title.setBuddy(field)
            layout.addLayout(row(title, field))
        self.mode.currentTextChanged.connect(self.update_mode)
        self.update_mode()
        self.remember = CheckBox("记住密钥，保存在 Windows 凭据管理器")
        self.forget = button("清除已存密钥", kind="flat")
        memory = row(self.remember, None, self.forget)
        memory.setContentsMargins(108, 0, 0, 0)
        layout.addLayout(memory)
        self.warning = label("HTTP 会明文传输管理密钥和授权回调，请仅在可信的局域网中使用。", "warning")
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        self.server.textChanged.connect(
            lambda s: self.warning.setVisible(s.lower().strip().startswith("http://"))
        )
        self.warning.hide()
        sections.addWidget(panel)
        self.sms = SmsPanel()
        sections.addWidget(self.sms)
        prefs, fields = card(23, 16)
        fields.addWidget(label("偏好设置", "section"))
        self.browser = Combo(["Edge", "Chrome"])
        self.browser.setFixedWidth(172)
        self.browser.setAccessibleName("授权浏览器")
        self.theme = Themes()
        for title, help_text, control in (
            ("授权浏览器", "自动在无痕窗口中授权，需要时请在原窗口操作。", self.browser),
            ("界面主题", "默认随 Windows 自动切换浅色和深色。", self.theme),
        ):
            fields.addWidget(rule())
            labels = QVBoxLayout()
            labels.setSpacing(3)
            labels.addWidget(label(title, "strong"))
            labels.addWidget(label(help_text, "muted"))
            fields.addLayout(row(labels, None, control))
        sections.addWidget(prefs)
        self.updates = UpdatePanel()
        sections.addWidget(self.updates)
        sections.addStretch()
        self.save = button("保存连接与偏好", glyph="tick", kind="primary")
        body.addLayout(row(None, self.save))

    def update_mode(self):
        managed = self.mode.currentText() == CPAMP
        self.hint.setText(
            "使用控制台地址和 Admin Key。请保留控制前缀。"
            if managed
            else "使用 CPA 管理密钥，自动识别 v8 或 v0 接口。"
        )
        self.server_title.setText("控制台地址" if managed else "服务地址")
        self.key_title.setText("管理员密钥" if managed else "管理密钥")
        self.server.setAccessibleName(self.server_title.text())
        self.key.setAccessibleName(self.key_title.text())
        self.server.setPlaceholderText(
            "例如 http://192.168.1.100:18317/控制前缀" if managed else "例如 http://192.168.1.100:8317"
        )
        self.key.setPlaceholderText("输入 CPAMP Admin Key" if managed else "输入 CPA 管理密钥")
