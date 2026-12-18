"""Widget tests with synthetic data, without desktop or clipboard access."""

import time
from dataclasses import replace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

from codex_manager import main, sms_panel, tasks
from codex_manager.account_dialog import AccountDialog, WrappedValue
from codex_manager.account_menu import AccountMenu
from codex_manager.api import CPAMP, BlockingProblem, Problem, cpamp_address
from codex_manager.credentials import CredentialError
from codex_manager.details import Details, local_time, parse_quota
from codex_manager.dialogs import ImportDialog
from codex_manager.directory import Credential, Directory
from codex_manager.oauth import Cancelled
from codex_manager.sms import MAX_RESPONSE, Channel
from codex_manager.style import DARK, LIGHT, colors, typeface, wrapped_height
from codex_manager.updates import Release, Source


@pytest.fixture(scope="module")
def app():
    qt = QApplication.instance() or QApplication([])
    qt.setStyle("Fusion")
    return qt


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "read_key", lambda _: "")
    monkeypatch.setattr(main, "store_key", lambda *_: None)
    d = Directory(tmp_path / "ui.db")
    w = main.Window(d)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    yield w
    if w.job:
        w.job.cancelled.set()
        w.job.wait(11000)
        app.processEvents()
    w.close()
    w.deleteLater()
    app.sendPostedEvents(w, QEvent.DeferredDelete)
    d.close()


def wait_done(app, w):
    deadline = time.monotonic() + 3
    while w.job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert w.job is None


def test_ui_selection_and_filter(window, app):
    w = window
    w.db.add(["one@test.example", "two@test.example"], "team")
    w.db.add(["extra@another.example"])
    w.refresh()
    w.navigate(1)
    a = w.accounts
    assert len(a.visible) == 3 and not a.start.isEnabled()
    a.table.selectRow(0)
    assert a.start.isEnabled()
    a.table.selectAll()
    assert a.remove.isEnabled() and a.start.isEnabled() and a.start.text() == "批量授权"
    a.search.setText("another")
    assert a.visible[0].email == "extra@another.example" and len(a.visible) == 1
    a.reset_filter()
    a.groups.setCurrentIndex(a.groups.findText("team"))
    assert len(a.visible) == 2
    a.reset_filter()
    a.table.selectRow(0)
    selected = a.selected()[0].id
    w.set_theme(1)
    app.processEvents()
    assert a.selected()[0].id == selected
    a.filter.setCurrentIndex(a.filter.findText("已授权"))
    assert not a.visible


def test_select_unauthorized_replaces_checks_with_visible_pending_accounts(window, app):
    w = window
    states = ["linked", "expired", "disabled", "error", "unknown", "saved"]
    records = [Credential(f"{state}@team.test", state, state, "", state) for state in states]
    records += [
        Credential(f"ambiguous{i}@team.test", key, key, "", "linked")
        for i in (1, 2)
        for key in ("x", "y")
    ]
    w.db.add(["one@team.test", *(r.email for r in records), "two@team.test", "other@site.test"], "A")
    w.db.add(["hidden@team.test"], "B")
    w.db.sync(w.server, records)
    w.refresh()
    w.resize(910, 610)
    w.view_accounts(group="A")
    page = w.accounts
    page.search.setText("@team.test")
    page.table.selectAll()
    app.processEvents()
    assert page.select_pending.isVisible() and page.select_pending.isEnabled()
    assert page.count.parent().minimumSizeHint().width() <= page.count.parent().width()
    changed = MagicMock()
    page.table.itemSelectionChanged.connect(changed)
    page.select_pending.click()
    changed.assert_called_once()
    assert [a.email for a in page.selected()] == ["two@team.test", "one@team.test"]
    assert page.start.isVisible() and page.start.isEnabled() and page.start.text() == "批量授权"
    assert page.count.text() == "已选 2 个账号" and len(page.visible) == 10
    assert page.groups.currentData() == "A" and page.search.text() == "@team.test"
    w.refresh()
    assert len(page.selected()) == 2
    page.filter.setCurrentIndex(page.filter.findData("choose"))
    assert not page.select_pending.isEnabled() and not page.selected()
    page.table.selectAll()
    assert not page.start.isEnabled() and "跳过 2 个" in page.hint.text()
    page.show_filter(group="B")
    page.select_pending.click()
    app.processEvents()
    assert page.selected() == page.visible and page.start.text() == "浏览器授权"
    assert page.minimumSizeHint().width() <= page.width()


def test_preview_widget(window, monkeypatch):
    d = ImportDialog(window, [])
    fake = MagicMock()
    fake.text.return_value = "A@example.test----private-pass----JBSWY3DPEHPK3PXP\nbadline"
    monkeypatch.setattr(QApplication, "clipboard", lambda: fake)
    d.paste()
    assert d.listing.item(0).text() == "A@example.test"
    assert d.result_set.invalid == [2]
    assert "private-pass" not in d.summary.text()
    assert "JBSWY3DPEHPK3PXP" not in d.summary.text()
    assert d.result_set.logins["a@example.test"].password == "private-pass"
    assert d.result_set.logins["a@example.test"].totp == "JBSWY3DPEHPK3PXP"
    d.manual.setText("b@example.test")
    d.manual_add()
    assert d.listing.count() == 2
    d.close()


def test_import_dialog_updates_existing_account_credentials(window):
    window.db.add(["existing@example.test"])
    dialog = ImportDialog(window, window.db.accounts(window.server))
    dialog.manual.setText(
        "EXISTING@example.test----synthetic-update-pass----JBSWY3DPEHPK3PXP"
    )
    dialog.manual_add()
    assert dialog.result_set.emails == []
    assert dialog.result_set.updates.keys() == {"existing@example.test"}
    assert dialog.commit.isEnabled()
    assert dialog.listing.count() == 1
    assert "更新登录凭据" in dialog.listing.item(0).text()
    for text in (dialog.summary.text(), dialog.listing.item(0).text(), dialog.commit.text()):
        assert "synthetic-update-pass" not in text and "JBSWY3DPEHPK3PXP" not in text
    result = window.db.import_accounts(dialog.result_set)
    assert (result.added, result.updated, result.credentials) == (0, 1, 1)
    assert window.db.accounts(window.server)[0].has_credentials
    assert window.db.login_credentials(window.db.accounts(window.server)[0].id) == (
        "synthetic-update-pass",
        "JBSWY3DPEHPK3PXP",
    )
    dialog.close()


def test_window_import_encrypts_credentials_and_does_not_show_them(window, app, monkeypatch):
    w = window

    def fill_and_accept(dialog):
        dialog.manual.setText(
            "imported@example.test----synthetic-window-pass----JBSWY3DPEHPK3PXP"
        )
        dialog.manual_add()
        return ImportDialog.Accepted

    monkeypatch.setattr(ImportDialog, "exec", fill_and_accept)
    w.import_accounts()
    assert [a.email for a in w.accounts.visible] == ["imported@example.test"]
    account = w.accounts.visible[0]
    assert account.has_credentials
    assert w.db.login_credentials(account.id) == (
        "synthetic-window-pass",
        "JBSWY3DPEHPK3PXP",
    )
    assert "已加密保存 1 个账号" in w.message.text()
    assert "synthetic-window-pass" not in w.message.text()
    assert "JBSWY3DPEHPK3PXP" not in w.message.text()
    stored = (w.db.db.execute("SELECT password,totp FROM login_credential")).fetchone()
    assert stored and all(isinstance(value, bytes) for value in stored)
    assert b"synthetic-window-pass" not in stored[0] and b"JBSWY3DPEHPK3PXP" not in stored[1]


def test_ui_job_transitions(window, app, monkeypatch):
    w = window
    mock = MagicMock()
    client = mock.return_value.__enter__.return_value
    client.version = "v8"
    row = Credential("a@test.example", "record", "record", "plus", "linked")
    client.detect.return_value = [row]
    monkeypatch.setattr(tasks, "CPA", mock)
    monkeypatch.setattr(tasks, "authorize", lambda *args: row)
    w.db.add([row.email])
    w.start_job("sync")
    assert w.stack.currentIndex() == 3
    w.settings.server.setText("https://example.test")
    w.settings.key.setText("placeholder")
    w.save_settings()
    w.start_job("sync")
    assert not w.settings.isEnabled()
    wait_done(app, w)
    assert w.settings.isEnabled()
    assert w.accounts.visible[0].state == "linked"
    w.accounts.table.selectRow(0)
    w.on_account_action("authorize")
    wait_done(app, w)
    assert w.events.data[0][2] == "完成"
    assert w.accounts.visible[0].authorized_at
    assert "placeholder" not in str(w.db.preferences())
    monkeypatch.setattr(main, "confirm", lambda *args: True)
    w.on_account_action("remove")
    assert not w.accounts.visible
    assert not w.events.data
    assert client.detect.call_count == 1


@pytest.fixture
def batch_window(window, monkeypatch):
    window.server, window.key = "https://service.test", "test"
    api = MagicMock()
    api.return_value.__enter__.return_value.version = "v8"
    monkeypatch.setattr(tasks, "CPA", api)
    window.db.add(["last@site.test", "middle@site.test", "first@site.test"])
    window.refresh()
    window.view_accounts()
    window.accounts.select_pending.click()
    return window


def test_batch_authorization_uses_checked_rows_in_order_and_records_each_result(
    batch_window, app, monkeypatch
):
    w = batch_window
    w.db.add(["unchecked@site.test", "ambiguous@site.test", "linked@site.test", "broken@site.test"])
    w.db.sync(
        w.server,
        [
            Credential("ambiguous@site.test", "x", "x", "", "linked"),
            Credential("ambiguous@site.test", "y", "y", "", "linked"),
            Credential("linked@site.test", "known", "known", "", "linked"),
        ],
    )
    w.refresh()
    page = w.accounts
    # Add rows in reverse order, leaving one unselected in the middle of the table.
    for i in (2, 1, 0):
        point = page.table.visualItemRect(page.table.item(i, 0)).center()
        QTest.mouseClick(page.table.viewport(), Qt.LeftButton, pos=point)
    assert "重新授权 1 个" in page.hint.text() and "跳过 1 个" in page.hint.text()
    selected = page.selected()
    trace = []

    def load(account_id):
        trace.append(("load", account_id))
        if account_id == selected[0].id:
            raise CredentialError("无法读取凭据")
        return ("test-password", "test-secret") if account_id == selected[1].id else None

    def simulate(api, account, browser, cancel, progress, password, totp):
        trace.append(("authorize", account.id, password, totp))
        if account.email == "middle@site.test":
            raise Problem("该账号授权未完成")
        return Credential(account.email, account.remote_id or str(account.id), "test", "", "linked")

    monkeypatch.setattr(w.db, "login_credentials", load)
    monkeypatch.setattr(tasks, "authorize", simulate)
    page.start.click()
    assert "2 / 5" in w.message.text() and selected[1].email in w.message.text()
    assert w.cancel_button.text() == "取消批量授权" and not w.settings.isEnabled()
    assert not page.start.isEnabled() and not page.select_pending.isEnabled()
    page.search.setText("unchecked")
    page.table.selectAll()
    w.on_account_action("authorize")
    wait_done(app, w)
    expected = [("load", selected[0].id)]
    for account in [selected[1], *selected[3:]]:
        secrets = ("test-password", "test-secret") if account == selected[1] else ("", "")
        expected.extend([("load", account.id), ("authorize", account.id, *secrets)])
    assert trace == expected
    assert [(e[1], e[2]) for e in reversed(w.events.data)] == [
        ("broken@site.test", "失败"),
        ("linked@site.test", "完成"),
        ("first@site.test", "完成"),
        ("middle@site.test", "失败"),
        ("last@site.test", "完成"),
    ]
    assert "test-password" not in str(w.events.data) and "test-secret" not in w.message.text()
    assert "完成 3 个，失败 2 个，跳过 1 个" in w.message.text()
    assert page.selected() == page.visible and page.visible[0].state == "new"
    assert not w.db.history("https://other.test")
    assert [a.email for a in w.db.accounts(w.server) if a.authorized_at] == [
        "linked@site.test",
        "first@site.test",
        "last@site.test",
    ]
    assert w.settings.isEnabled() and not w.cancel_button.isVisible() and w.authorization is None


def test_batch_finishes_when_successful_accounts_leave_the_filter(batch_window, app, monkeypatch):
    w = batch_window
    page = w.accounts
    page.show_filter("new")
    page.select_pending.click()
    calls = []

    def simulate(api, account, *args):
        calls.append(account.email)
        return Credential(account.email, str(account.id), "test", "", "linked")

    monkeypatch.setattr(tasks, "authorize", simulate)
    page.start.click()
    wait_done(app, w)
    assert calls == ["first@site.test", "middle@site.test", "last@site.test"]
    assert not page.visible and not page.selected() and not page.busy
    assert "完成 3 个，失败 0 个" in w.message.text()
    page.reset_filter()
    assert not page.select_pending.isEnabled() and all(a.authorized_at for a in page.visible)


def test_batch_with_no_readable_credentials_restores_controls(batch_window, monkeypatch):
    w = batch_window
    monkeypatch.setattr(w.db, "login_credentials", MagicMock(side_effect=CredentialError("无法解密")))
    w.accounts.start.click()
    tasks.CPA.assert_not_called()
    assert w.job is None and w.authorization is None and w.accounts.start.isEnabled()
    assert "失败 3 个" in w.message.text()
    assert [e[2:] for e in w.events.data] == [("失败", "无法解密")] * 3


@pytest.mark.parametrize("stop", ["cancel", "close", "browser_closed", "late_success", "blocked"])
def test_batch_stops_and_keeps_finished_results(batch_window, app, monkeypatch, stop):
    w = batch_window
    page = w.accounts
    calls = []

    def simulate(api, account, browser, cancel, progress, *args):
        calls.append(account.email)
        if len(calls) == 2:
            if stop == "blocked":
                raise BlockingProblem("管理密钥无效")
            if stop == "browser_closed":
                raise Cancelled("授权窗口已关闭。")
            if not cancel.wait(3):
                raise AssertionError("Expected cancellation")
            if stop != "late_success":
                raise Cancelled("已取消授权。")
        return Credential(account.email, str(account.id), "test", "", "linked")

    monkeypatch.setattr(tasks, "authorize", simulate)
    page.start.click()
    if stop not in {"blocked", "browser_closed"}:
        deadline = time.monotonic() + 2
        while len(calls) < 2 and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert "2 / 3" in w.message.text() and w.events.data[0][2] == "完成"
        if stop == "close":
            w.close()
        else:
            w.cancel_button.click()
        assert not w.cancel_button.isEnabled()
    wait_done(app, w)
    assert calls == ["first@site.test", "middle@site.test"]
    second = {"blocked": "失败", "late_success": "完成"}.get(stop, "取消")
    assert [e[2] for e in w.events.data] == [second, "完成"]
    assert page.visible[0].state == "linked" and page.visible[2].state == "new"
    assert "未开始 1 个" in w.message.text()
    assert ("取消 1 个" in w.message.text()) == (second == "取消")
    assert ("已中止" if stop == "blocked" else "已取消") in w.message.text()
    assert w.isVisible() == (stop != "close")
    assert not page.busy and w.authorization is None


def test_no_key_sent_to_different_host(window, monkeypatch):
    w = window
    addr = "http://192.168.0.200:8317"
    w.settings.server.setText(addr)
    w.settings.key.setText("test-secret")
    monkeypatch.setattr(main, "confirm", lambda *args: False)
    w.save_settings()
    assert not w.server and not w.job
    monkeypatch.setattr(main, "confirm", lambda *args: True)
    w.save_settings()
    assert w.server == addr
    w.settings.server.textEdited.emit("https://host.test")
    assert w.settings.key.text() == ""


def test_first_connection_and_version(window, app, monkeypatch):
    mock = MagicMock()
    client = mock.return_value.__enter__.return_value
    client.version = "v8"
    client.detect.return_value = []
    monkeypatch.setattr(tasks, "CPA", mock)
    s = window.settings
    s.server.setText("https://example.test/")
    s.key.setText("test-value")
    s.test.click()
    wait_done(app, window)
    s.save.click()
    assert window.server == "https://example.test"
    assert window.version == "v8" and "v8" in window.connection.text()
    s.key.setText("new-value")
    s.save.click()
    assert not window.version


def test_cpamp_switch_keeps_accounts_and_isolates_connections(window, app, monkeypatch):
    w = window
    w.db.add(["one@example.test"], "team")
    s = w.settings
    s.server.setText("https://service.test")
    s.key.setText("old-key")
    w.save_settings()
    old = w.server
    w.db.link(old, w.db.accounts(old)[0], Credential("one@example.test", "id", "id", "pro", "linked"))
    w.refresh()
    s.mode.setCurrentText(CPAMP)
    assert not s.key.text() and not s.server.text() and not s.remember.isChecked()
    assert "Admin Key" in s.key.placeholderText()
    console = "https://service.test/new-control"
    s.server.setText(console + "/api/v2")
    s.key.setText("new-admin")
    mock = MagicMock()
    api = mock.return_value.__enter__.return_value
    api.version, api.detect.return_value = CPAMP, []
    monkeypatch.setattr(tasks, "CPA", mock)
    s.test.click()
    wait_done(app, w)
    mock.assert_called_once_with(cpamp_address(console), "new-admin")
    assert w.server == old
    s.save.click()
    assert CPAMP in w.connection.text() and "CPA CPAMP" not in w.connection.text()
    assert s.server.text() == console and w.server == cpamp_address(console)
    w.start_job("sync")
    wait_done(app, w)
    user = w.db.accounts(w.server)[0]
    assert user.state == "new" and not user.remote_id and user.group_name == "team"
    assert w.db.accounts(old)[0].state == "linked"
    assert "new-admin" not in str(w.db.preferences())
    reopened = main.Window(w.db)
    try:
        assert reopened.settings.mode.currentText() == CPAMP
        assert reopened.settings.server.text() == console and not reopened.key
    finally:
        reopened.close()
        reopened.deleteLater()


def test_summary_shortcuts_and_groups(window, app):
    w = window
    assert w.overview.lower.currentIndex() == 0
    assert w.overview.import_button.isVisible()
    w.db.add(["one@example.test", "two@example.test"], "Design")
    w.db.add(["extra@example.test"])
    w.db.sync(
        w.server,
        [
            Credential("one@example.test", "a", "a", "plus", "linked"),
            Credential("two@example.test", "b", "b", "pro", "expired"),
        ],
    )
    w.refresh()
    app.processEvents()
    overview = w.overview
    assert overview.lower.currentIndex() == 1
    assert overview.plans.ring.total.text() == "2"
    assert [m.number.text() for m in overview.summary.metrics] == ["3", "1", "1", "1"]
    overview.summary.metrics[3].click()
    assert w.stack.currentWidget() is w.accounts
    assert [a.email for a in w.accounts.visible] == ["two@example.test"]
    w.sidebar.group_list["Design"].click()
    assert w.sidebar.group_list["Design"].isChecked()
    assert len(w.accounts.visible) == 2
    assert w.accounts.filter.currentData() == ""
    w.sidebar.group_list[""].click()
    assert [a.email for a in w.accounts.visible] == ["extra@example.test"]
    w.sidebar.nav[1].click()
    assert len(w.accounts.visible) == 3 and w.accounts.groups.currentData() is None


def test_table_checks_only_change_on_checkbox_clicks(window, app):
    w = window
    w.db.add(["first@example.test", "second@example.test", "third@example.test"])
    w.refresh()
    w.navigate(1)
    app.processEvents()
    page = w.accounts
    table = page.table

    def click_cell(row, col, modifier=Qt.NoModifier):
        point = table.visualItemRect(table.item(row, col)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, modifier, point)

    click_cell(1, 1)
    QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=QPoint(3, 30))
    assert not page.selected()
    click_cell(0, 0)
    assert page.selected() == [page.visible[0]]
    click_cell(1, 0)
    assert len(page.selected()) == 2 and not page.edit.isVisible()
    changed = MagicMock()
    table.itemSelectionChanged.connect(changed)
    for col in range(1, table.columnCount() - 1):
        if not table.isColumnHidden(col):
            click_cell(2, col)
    click_cell(0, 1)
    click_cell(1, 1, Qt.ControlModifier)
    click_cell(2, 1, Qt.ShiftModifier)
    QTest.mousePress(table.viewport(), Qt.LeftButton, pos=QPoint(95, 30))
    QTest.mouseMove(table.viewport(), QPoint(95, 165))
    QTest.mouseRelease(table.viewport(), Qt.LeftButton, pos=QPoint(95, 165))
    changed.assert_not_called()
    click_cell(0, 0)
    assert page.selected() == [page.visible[1]]
    header = table.horizontalHeader().viewport()
    QTest.mouseClick(header, Qt.LeftButton, pos=QPoint(3, 17))
    assert page.selected() == [page.visible[1]]
    QTest.mouseClick(header, Qt.LeftButton, pos=QPoint(15, 17))
    assert len(page.selected()) == 3 and page.remove.isVisible()
    QTest.mouseClick(header, Qt.LeftButton, pos=QPoint(15, 17))
    assert not page.selected() and page.hint.isVisible()
    click_cell(0, 0)
    click_cell(2, 0, Qt.ShiftModifier)
    QTest.keyRelease(table, Qt.Key_Shift)
    assert len(page.selected()) == 3


@pytest.mark.parametrize("dark", [False, True])
def test_account_menu_keyboard_and_placement(window, app, dark):
    window.db.add(["averylongaccountname" * 3 + "@example.test"])
    window.refresh()
    window.set_theme(dark)
    page = window.accounts
    window.navigate(1)
    app.processEvents()
    point = page.table.visualItemRect(page.table.item(0, 0)).center()
    QTest.mouseClick(page.table.viewport(), Qt.LeftButton, pos=point)
    account = page.visible[0]
    assert page.selected() == [account]
    menu = AccountMenu(page, account)
    menu.setAttribute(Qt.WA_DontShowOnScreen)
    screen = menu.screen().availableGeometry()
    anchor = QRect(screen.right() - 35, screen.bottom() - 35, 30, 30)
    pos = menu.position_for(anchor)
    assert screen.contains(QRect(pos, menu.sizeHint()))
    assert pos.y() + menu.sizeHint().height() - menu.SHADOW < anchor.top()
    assert account.email in menu.accessibleName()
    actions = [a.data() for a in menu.actions() if not a.isSeparator()]
    assert actions == ["details", "edit", "quota", "authorize", "link", "remove"]
    focused = []

    def dismiss():
        QTest.keyClick(menu, Qt.Key_Down)
        focused.append(menu.activeAction().data())
        QTest.keyClick(menu, Qt.Key_Escape)

    QTimer.singleShot(0, dismiss)
    QTimer.singleShot(1000, menu, menu.close)
    assert menu.exec(pos) is None
    assert focused == ["details"] and page.selected() == [account]
    menu.deleteLater()


def test_row_menu_targets_clicked_account_without_changing_checks(window, app, monkeypatch):
    w = window
    w.db.add(["first@example.test", "second@example.test", "third@example.test"])
    w.db.sync(
        w.server,
        [
            Credential("second@example.test", "a", "a", "plus", "linked"),
            Credential("third@example.test", "b", "b", "plus", "linked"),
            Credential("third@example.test", "c", "c", "team", "linked"),
        ],
    )
    w.refresh()
    w.navigate(1)
    app.processEvents()
    page = w.accounts
    table = page.table
    first, target, last = page.visible
    more = table.visualItemRect(table.item(1, table.columnCount() - 1)).center()
    context = table.visualItemRect(table.item(0, 1)).center()
    seen = []

    def choose_action(menu, point):
        actions = {a.data(): a for a in menu.actions() if not a.isSeparator()}
        seen.append(
            (
                menu.account,
                page.selected(),
                actions["authorize"].text(),
                actions["authorize"].isEnabled(),
            )
        )
        return actions.get(choice)

    monkeypatch.setattr(AccountMenu, "exec", choose_action)
    start = MagicMock()
    monkeypatch.setattr(w, "start_job", start)
    choice = None
    QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=more)
    assert seen[-1] == (target, [], "重新授权", True)
    assert not page.selected()
    for row in (0, 2):
        pos = table.visualItemRect(table.item(row, 0)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
    checked = page.selected()
    assert set(checked) == {first, last}
    choice = "link"
    QTest.mouseClick(table.viewport(), Qt.RightButton, pos=context)
    assert seen[-1] == (first, checked, "浏览器授权", False)
    start.assert_called_once_with("link", first)
    for choice in ("quota", "authorize"):
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=more)
        start.assert_called_with(choice, target)
        assert page.selected() == checked and table.menu_row == -1
    choice = "remove"
    confirm = MagicMock(return_value=True)
    monkeypatch.setattr(main, "confirm", confirm)
    QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=more)
    assert target.email in confirm.call_args.args[2]
    assert page.visible == [first, last] and set(page.selected()) == {first, last}
    page.clear.click()
    assert not page.selected()


def test_double_click_uses_clicked_row_and_preserves_checks(window, app, monkeypatch):
    w = window
    w.db.add(["first@example.test"], "one")
    w.db.add(["second@example.test"], "two")
    w.refresh()
    w.navigate(1)
    app.processEvents()
    page = w.accounts
    table = page.table
    opened = []
    monkeypatch.setattr(main.EditDialog, "exec", lambda d: opened.append(d.group.text()))
    monkeypatch.setattr(AccountDialog, "exec", lambda d: opened.append(d.account.email))

    def double_click(role):
        point = table.visualItemRect(table.item(1, table.roles.index(role))).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=point)

    double_click("email")
    assert not page.selected()
    table.selectRow(0)
    double_click("quota")
    double_click("expiry")
    assert opened == ["one", "first@example.test", "first@example.test"]
    assert page.selected() == [page.visible[0]]


def test_history_and_event_search(window):
    w = window
    w.db.add(["one@example.test", "two@example.test"])
    a, b = w.db.accounts(w.server)
    w.db.event(w.server, a, "完成", "同步成功")
    w.db.event(w.server, b, "失败", "账号不匹配")
    w.refresh()
    assert w.overview.recent.rowCount() == 2
    w.navigate(2)
    e = w.events
    e.filter.setCurrentText("失败")
    assert e.table.rowCount() == 1 and e.table.item(0, 0).text() == b.email
    e.search.setText("成功")
    assert e.listing.currentIndex() == 1
    e.reset()
    assert e.table.rowCount() == 2


def test_theme_follows_system_until_manually_overridden(window, app):
    w = window
    theme = w.settings.theme
    hints = app.styleHints()
    assert theme.mode == "system"
    assert w.dark == (hints.colorScheme() == Qt.ColorScheme.Dark)
    w.db.add(["team@example.test"], "team")
    w.refresh()
    w.view_accounts(group="team")
    w.accounts.table.selectRow(0)
    selected = w.accounts.selected()
    try:
        for scheme, palette in ((Qt.ColorScheme.Light, LIGHT), (Qt.ColorScheme.Dark, DARK)):
            hints.setColorScheme(scheme)
            app.processEvents()
            assert colors() == palette and w.dark == (palette == DARK)
            assert theme.mode == "system" and w.db.preferences().get("theme", "system") == "system"
            assert w.accounts.selected() == selected and w.accounts.groups.currentData() == "team"
        w.sidebar.theme.click()
        assert theme.mode == "light" and colors() == LIGHT
        hints.setColorScheme(Qt.ColorScheme.Light)
        hints.setColorScheme(Qt.ColorScheme.Dark)
        app.processEvents()
        assert colors() == LIGHT and w.db.preferences()["theme"] == "light"
        w.navigate(3)
        theme.choices.button(1).click()
        hints.setColorScheme(Qt.ColorScheme.Light)
        app.processEvents()
        assert colors() == DARK and w.db.preferences()["theme"] == "dark"
        theme.choices.button(2).click()
        assert colors() == LIGHT and w.db.preferences()["theme"] == "system"
        hints.setColorScheme(Qt.ColorScheme.Dark)
        app.processEvents()
        assert colors() == DARK and w.db.preferences()["theme"] == "system"
    finally:
        hints.unsetColorScheme()
        app.processEvents()


def test_compact_layout_and_theme(window, app):
    w = window
    w.settings.theme.set_mode("light")
    w.db.add(["test@example.test"], "group")
    w.refresh()
    w.resize(1230, 810)
    w.sidebar.group_list["group"].click()
    app.processEvents()
    w.accounts.table.selectRow(0)
    w.sidebar.theme.click()
    assert w.dark and w.db.preferences()["theme"] == "dark"
    w.resize(910, 610)
    app.processEvents()
    assert w.sidebar.compact and not w.sidebar.wordmark.isVisible()
    assert w.sidebar.nav[1].isChecked()
    assert w.accounts.table.horizontalScrollBar().maximum() == 0
    assert w.accounts.start.isVisible() and w.accounts.selected()
    w.navigate(3)
    w.settings.theme.choices.button(0).click()
    w.resize(1230, 810)
    app.processEvents()
    assert not w.dark and w.sidebar.wordmark.isVisible()
    assert w.db.preferences()["theme"] == "light"


class BalanceReply(QObject):
    readyRead = Signal()
    finished = Signal()
    aborted = False
    body = b""

    def setReadBufferSize(self, size):
        assert size > MAX_RESPONSE

    def bytesAvailable(self):
        return len(self.body)

    def readAll(self):
        return self.body

    def error(self):
        return QNetworkReply.NetworkError.NoError

    def attribute(self, attr):
        return 200

    def abort(self):
        self.aborted = True
        self.finished.emit()


@pytest.fixture
def channels(window, monkeypatch):
    vault = {}
    network = MagicMock()
    network.get.side_effect = lambda _: BalanceReply()
    monkeypatch.setattr(sms_panel, "read_key", lambda name, namespace: vault.get((namespace, name), ""))
    monkeypatch.setattr(
        sms_panel, "store_key", lambda name, key, namespace: vault.__setitem__((namespace, name), key)
    )
    window.navigate(3)
    sms = window.settings.sms
    sms.load()
    for entry in sms.channels.values():
        entry.network = network
    return sms.channels[Channel.HERO], sms.channels[Channel.OTPGO], vault


@pytest.mark.parametrize("dark", [False, True])
def test_channel_keys_are_saved_separately_from_management(window, channels, app, monkeypatch, dark):
    hero, otp, vault = channels
    window.resize(910, 610)
    s = window.settings
    s.theme.set_mode("dark" if dark else "light")
    app.processEvents()
    assert not window.server and not s.key.text()
    for entry in (hero, otp):
        assert entry.key.isVisible() and entry.key.echoMode() == QLineEdit.Password
        assert entry.key.width() > 150 and entry.minimumSizeHint().width() <= entry.width()
        assert not entry.check.isEnabled() and not entry.clear.isEnabled()
    hero.key.setText(" hero-draft ")
    otp.key.setText("test-card")
    hero.save.click()
    assert vault == {("SMS", "Hero-SMS"): "hero-draft"}
    assert not hero.key.text() and hero.state.text() == "已保存"
    assert not hero.key.isUndoAvailable()
    otp.save.click()
    hero.key.setText("new-test")
    hero.clear.click()
    assert vault["SMS", "Hero-SMS"] == "hero-draft" and not hero.key.text()
    hero.key.setText("replacement")
    hero.save.click()
    assert vault == {("SMS", "Hero-SMS"): "replacement", ("SMS", "OTPGo"): "test-card"}
    assert not hero.network.get.called
    s.server.setText("https://otpgo.top")
    s.key.setText("management-test")
    s.save.click()
    assert window.key == "management-test"
    assert all(secret not in str(window.db.preferences()) for secret in vault.values())
    reopened = main.Window(window.db)
    try:
        reopened.settings.sms.load()
        other = reopened.settings.sms.channels[Channel.OTPGO]
        assert not other.key.text() and other.saved and other.check.isEnabled()
        monkeypatch.setattr(sms_panel, "confirm", lambda *_: False)
        other.clear.click()
        assert vault["SMS", "OTPGo"] == "test-card"
        monkeypatch.setattr(sms_panel, "confirm", lambda *_: True)
        other.clear.click()
        assert not other.saved and not vault["SMS", "OTPGo"]
        assert vault["SMS", "Hero-SMS"] == "replacement"
    finally:
        reopened.close()
        reopened.deleteLater()


def test_two_channel_queries_and_cancellation(window, channels):
    hero, otp, vault = channels
    hero.key.setText("test-hero")
    hero.save.click()
    hero.check.click()
    assert "api_key=test-hero" in hero.network.get.call_args.args[0].url().query()
    otp.key.setText("test-otp")
    otp.check.click()
    assert bytes(otp.network.get.call_args.args[0].rawHeader("X-Card-Key")) == b"test-otp"
    assert hero.network.get.call_count == 2
    assert not hero.check.isEnabled() and not otp.check.isEnabled()
    otp.reply.body = b'{"success":true,"data":{"code":"test-otp","availableCount":0.1234}}'
    otp.reply.finished.emit()
    assert "$0.1234" in otp.result.text() and "test-otp" not in otp.result.text()
    assert not otp.saved and len(vault) == 1
    hero.reply.body = b"ACCESS_BALANCE:1.00"
    hero.reply.finished.emit()
    assert "1.00" in hero.result.text() and hero.check.isEnabled()
    hero.check.click()
    pending = hero.reply
    hero.key.setText("replacement")
    assert pending.aborted and hero.reply is None and hero.result.isHidden()
    hero.check.click()
    hero.reply.body = b"?" * (MAX_RESPONSE + 1)
    hero.reply.readyRead.emit()
    assert "过大" in hero.result.text() and hero.reply is None
    otp.check.click()
    pending = otp.reply
    window.close()
    assert pending.aborted and not hero.key.text() and not otp.key.text()


def test_channel_storage_failure_does_not_claim_success(channels, monkeypatch):
    hero, otp, vault = channels
    failure = MagicMock(side_effect=Problem("凭据管理器不可用"))
    monkeypatch.setattr(sms_panel, "store_key", failure)
    hero.key.setText("test-hero")
    hero.save.click()
    assert not vault and not hero.saved and "不可用" in hero.result.text()
    assert hero.key.text() == "test-hero"
    otp.key.setText("Bearer wrong")
    otp.check.click()
    assert not otp.network.get.called and "卡密" in otp.result.text()


@pytest.mark.parametrize("dark", [False, True])
def test_update_controls(window, app, monkeypatch, dark, tmp_path):
    window.resize(910, 610)
    window.navigate(3)
    window.settings.theme.set_mode("dark" if dark else "light")
    panel = window.settings.updates
    assert panel.automatic.isChecked()
    panel.automatic.click()
    assert window.db.preferences()["check_updates"] == "0"
    panel.auto_check()
    assert panel.worker is None
    panel.current = "1.2.0"
    panel.portable = True
    new = Release("1.10.0", "<b>说明</b>", 16, "a" * 64)
    monkeypatch.setattr(Source, "check", lambda _: new)
    panel.check.click()
    assert panel.worker.wait(5000)
    app.processEvents()
    assert panel.worker is None and panel.action.isVisible()
    assert panel.notes.toPlainText() == new.notes and window.sidebar.update_dot.isVisible()
    assert "1.10.0" in panel.status.text() and panel.minimumSizeHint().width() <= panel.width()
    assert int(window.db.preferences()["update_checked"]) > 0
    panel.automatic.click()
    panel.auto_check()
    assert panel.worker is None
    monkeypatch.setattr(Source, "download", lambda *_: tmp_path / "checked.zip")
    panel.action.click()
    assert panel.worker.wait(5000)
    app.processEvents()
    assert panel.action.text() == "重启并安装"
    window.job = object()
    try:
        panel.action.click()
        assert "请先完成" in panel.status.text() and panel.worker is None
    finally:
        window.job = None
    panel.current = "1.10.0"
    panel.check.click()
    assert panel.worker.wait(5000)
    app.processEvents()
    assert "最新版本" in panel.status.text()
    assert panel.action.isHidden() and window.sidebar.update_dot.isHidden()


def test_close_during_update(window, app, monkeypatch):
    def wait_until_cancelled(source):
        assert source.cancelled.wait(5)
        source.check_cancel()

    monkeypatch.setattr(Source, "check", wait_until_cancelled)
    updates = window.settings.updates
    updates.check_now()
    assert not window.close()
    assert updates.worker.wait(5000)
    app.processEvents()
    assert updates.worker is None and not window.isVisible()


def test_txt_drop_preview(window, tmp_path):
    path = tmp_path / "demo.txt"
    path.write_text(
        "test@example.test----synthetic-pass----JBSWY3DPEHPK3PXP\n"
        "TEST@example.test\nbadline",
        encoding="utf-8",
    )
    d = ImportDialog(window, [])
    payload = QMimeData()
    payload.setUrls([QUrl.fromLocalFile(str(path))])
    enter = QDragEnterEvent(QPointF(5, 5), Qt.CopyAction, payload, Qt.LeftButton, Qt.NoModifier)
    d.drop.dragEnterEvent(enter)
    assert enter.isAccepted()
    drop = QDropEvent(QPointF(5, 5), Qt.CopyAction, payload, Qt.LeftButton, Qt.NoModifier)
    d.drop.dropEvent(drop)
    assert drop.isAccepted() and d.commit.isEnabled()
    assert d.result_set.emails == ["test@example.test"]
    assert d.result_set.invalid == [3] and d.result_set.duplicates == 1
    assert d.listing.item(0).text() == "test@example.test"
    assert "synthetic-pass" not in d.summary.text()
    assert "JBSWY3DPEHPK3PXP" not in d.summary.text()
    d.close()


def test_ungrouped_and_long_group_names(window, app):
    w = window
    w.db.add(["user@example.test"])
    w.resize(1230, 810)
    w.refresh()
    w.sidebar.group_list[""].click()
    page = w.accounts
    table = page.table
    col = table.roles.index("group")
    assert page.groups.currentData() == "" and table.item(0, col).text() == "未分组"
    group = "中文分组" * 10
    letters = "W" * 39 + "&"
    for i, name in enumerate((group, letters, *(f"group-{i}" for i in range(16)))):
        w.db.add([f"test{i}@example.test"], name)
    w.refresh()
    app.processEvents()
    app.processEvents()
    assert len(w.sidebar.group_list) == 19
    assert w.sidebar.groups.verticalScrollBar().maximum() > 0
    assert page.groups.count() == 20
    for name in (group, letters):
        b = w.sidebar.group_list[name]
        assert b.accessibleName() == name
        assert wrapped_height(b.name_font, b.name_box().width(), name) <= b.height()
        b.click()
        for width in (910, 1080, 1230, 1520):
            w.resize(width, 650)
            app.processEvents()
            assert len(page.visible) == 1 and table.item(0, col).text() == name
            assert page.groups.currentText() == name
            assert (
                wrapped_height(page.groups.font(), page.groups.width() - 44, name)
                <= page.groups.height()
            )
            required = wrapped_height(typeface(13), table.columnWidth(col) - 39, name)
            assert table.rowHeight(0) >= required
            assert table.horizontalScrollBar().maximum() == 0
        table.setColumnWidth(col, 95)
        app.processEvents()
        assert table.rowHeight(0) >= wrapped_height(typeface(13), 56, name)
    page.reset_filter()
    page.search.setText("中文分组")
    assert len(page.visible) == 1 and page.visible[0].group_name == group
    page.search.setText("user@")
    assert table.rowHeight(0) == table.verticalHeader().defaultSectionSize()


def test_details_wraps_unbroken_names(window, app):
    group = "W" * 40
    window.db.add(["W" * 50 + "@example.test"], group)
    dialog = AccountDialog(window, window.db.accounts(window.server)[0], False)
    dialog.setAttribute(Qt.WA_DontShowOnScreen)
    dialog.resize(550, 600)
    dialog.show()
    app.processEvents()
    app.processEvents()
    text = next(widget for widget in dialog.findChildren(WrappedValue) if widget.toPlainText() == group)
    assert text.document().firstBlock().layout().lineCount() >= 2
    assert text.horizontalScrollBar().maximum() == text.verticalScrollBar().maximum() == 0
    assert not dialog.query.isEnabled()
    dialog.close()


def test_quota_and_detail_actions(window, app, monkeypatch):
    w = window
    w.server, w.key = "https://cpa.example.test", "test"
    w.db.add(["a@example.test", "b@example.test"], "selected")
    w.db.add(["c@example.test"], "hidden")
    d = Details(subscription_until=2100000000, token_expires_at=2000000000, success=3, failed=0)
    rows = [
        Credential(a.email, str(a.id), "test", "plus", "linked", details=d)
        for a in w.db.accounts(w.server)
    ]
    mock = MagicMock()
    client = mock.return_value.__enter__.return_value
    client.version = "v8"
    client.detect.return_value = rows
    quota = parse_quota(
        {
            "rate_limit": {
                "primary_window": {
                    "limit_window_seconds": 18000,
                    "used_percent": 41,
                    "reset_at": 2100000010,
                },
                "secondary_window": {"limit_window_seconds": 604800, "used_percent": 20},
            }
        },
        int(time.time()),
    )
    client.fetch_quota.side_effect = lambda record: replace(record, details=replace(d, quota=quota))
    monkeypatch.setattr(tasks, "CPA", mock)
    w.start_job("sync")
    wait_done(app, w)
    client.fetch_quota.assert_not_called()
    w.view_accounts(group="selected")
    app.processEvents()
    page = w.accounts
    table = page.table
    col = table.roles.index("quota")
    expiry = table.roles.index("expiry")
    assert table.item(0, col).text() == "未获取"
    assert table.item(0, expiry).text() == local_time(d.subscription_until)[:10]
    assert local_time(d.subscription_until) in table.item(0, expiry).toolTip()
    table.selectRow(0)
    assert page.details.isVisible() and "所选" in page.quota.text()
    page.quota.click()
    wait_done(app, w)
    assert [call.args[0].email for call in client.fetch_quota.call_args_list] == ["b@example.test"]
    assert "59%" in table.item(0, col).text() and "80%" in table.item(0, col).text()
    assert local_time(2100000010) in table.item(0, col).toolTip()
    assert table.item(1, col).text() == "未获取"
    table.clearSelection()
    page.quota.click()
    wait_done(app, w)
    assert client.fetch_quota.call_count == 3 and all(r.details.quota == quota for r in page.visible)
    assert not w.db.accounts(w.server)[0].details.quota.available
    assert not w.db.history(w.server)

    opened = []

    def check_dialog(self):
        opened.append(self.account.email)
        self.setAttribute(Qt.WA_DontShowOnScreen)
        self.show()
        app.processEvents()
        text = [v.text() for v in self.findChildren(QLabel)]
        assert local_time(d.token_expires_at) in text and local_time(d.subscription_until) in text
        assert "59%" in text and "80%" in text
        self.query.click()
        wait_done(app, w)
        assert self.query.isEnabled() and "已刷新" in self.status.text()
        self.close()

    monkeypatch.setattr(AccountDialog, "exec", check_dialog)
    table.selectRow(1)
    page.details.click()
    table.cellDoubleClicked.emit(1, col)
    assert opened == ["a@example.test", "a@example.test"] and w.account_dialog is None
    assert client.fetch_quota.call_count == 5
