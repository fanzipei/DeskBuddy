from __future__ import annotations

from dataclasses import asdict, replace
from datetime import timedelta
import json
import logging

from PySide6.QtCore import QObject, QPoint, QThread, QTimer, Signal
from PySide6.QtGui import QCursor, QImage
from deskbuddy.backend import native
from PySide6.QtWidgets import QApplication, QMenu

from .ble import BleWorker
from .core import DATA, Clarification, Settings, Store, now
from .display import pack_frame, render_display
from .device_data import snapshot
from .llm import Ollama
from .inputs import read_attachment, MAX_CHARS
from .drafts import format_draft
from . import credentials
from .wechat import LoginWorker, WechatWorker, WechatQueue
from .remote import understand as understand_remote, describe, event_label
from .forms import create_composer, create_editor
from .native import Hotkey, SnipOverlay, image_base64
from .panel import create_panel
from .ui import apply_theme
from .pet import create_pet


class Task(QThread):
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.result.emit(self.fn())
        except Exception as error:
            logging.exception('Background task failed')
            self.error.emit(str(error))


class Controller(QObject):
    def __init__(self, application, server, *, offline=False):
        super().__init__()
        self.app = application
        self.server = server
        self.offline = offline
        self.desktop = None
        self.settings = Settings.load()
        apply_theme(application, self.settings.theme)
        self.store = Store()
        self.jobs = set()
        self.overlays = []
        self.editor_dialog = None
        self.ble_status = '正在连接日历屏…'
        self.device_ready = False
        self.wechat_status = '尚未登录微信'
        self.wechat_worker = self.wechat_login_worker = None
        self.wechat_login = {}
        self.wechat_qr_content = ''
        self.wechat_verify_needed = False
        self.remote_active = False
        self.wechat_queue = WechatQueue(self.store.path)
        self.pet = create_pet()
        screen = application.primaryScreen().availableGeometry()
        desired = QPoint(self.settings.pet_x, self.settings.pet_y)
        if self.settings.pet_x == -1 or not any(s.availableGeometry().contains(desired) for s in application.screens()):
            desired = QPoint(screen.right() - 150, screen.bottom() - 155)
        self.pet.move(desired)
        self.panel = create_panel(self)
        self.composer = create_composer(self)
        self.pet.clicked.connect(self.show_composer)
        self.pet.hovered.connect(lambda: self.hover_timer.start(280))
        self.pet.context.connect(self.context_menu)
        self.pet.moved.connect(self.save_position)
        self.hover_timer = QTimer(self)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.timeout.connect(self.show_calendar)
        self.leave_timer = QTimer(self)
        self.leave_timer.timeout.connect(self.check_hover)
        self.leave_timer.start(300)
        self.leave_count = 0
        self.hotkey = None if offline else Hotkey(
            self.show_composer, fallback=True,
            override=(DATA / 'override-ctrl-alt-p').is_file())
        self.calendar_shortcut = self.hotkey.shortcut if self.hotkey else ''
        self.update_shortcut_labels()
        self.shortcut_retry = QTimer(self)
        self.shortcut_retry.timeout.connect(self.retry_shortcut)
        if self.hotkey and self.hotkey.registration_error == 1409:
            self.shortcut_retry.start(15000)
        self.ble = BleWorker(self.settings)
        self.ble.status.connect(self.on_ble_status)
        self.ble.found.connect(self.remember_device)
        self.ble.deletion.connect(self.device_delete)
        self.ble.linked.connect(self.on_device_link)
        self.ble.synced.connect(self.on_device_synced)
        self.ble.battery.connect(self.panel.device_status.set_battery)
        if not offline:
            self.ble.start()
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self.sync)
        self.sync_timer.start(60_000)
        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self.reminders)
        self.reminder_timer.start(10_000)
        self.wechat_timer = QTimer(self)
        self.wechat_timer.timeout.connect(self.process_wechat)
        self.wechat_timer.start(500)
        if not offline:
            self.configure_wechat()
        self.refresh(True)
        self.pet.show()
        # A hidden launcher can suppress the first native ShowWindow call.
        QTimer.singleShot(200, self.reveal_pet)
        if self.hotkey:
            logging.info('Calendar shortcut: %s; mode=%s; primary registration error: %s',
                         self.calendar_shortcut or 'unavailable',
                         'override' if self.hotkey.helper else 'native', self.hotkey.registration_error)
            if not self.hotkey.ok:
                QTimer.singleShot(1000, lambda: self.notify('日历快捷键未注册', '可点击桌面日历小人或托盘中的“记日程”。'))
        self.app.aboutToQuit.connect(self.shutdown)

    def task(self, fn, result, error=None):
        job = Task(fn)
        self.jobs.add(job)
        job.result.connect(result)
        job.error.connect(error or (lambda message: self.notify('操作暂时没有完成', message)))
        def done():
            self.jobs.discard(job)
            job.deleteLater()
        job.finished.connect(done)
        job.start()

    def reveal_pet(self):
        if not self.overlays:
            self.pet.hide()
            self.pet.show()

    def update_shortcut_labels(self):
        tip = 'DeskBuddy · 拖动移动\n悬停看日历 · 点击记日程'
        self.pet.setToolTip(tip + (f' · {self.calendar_shortcut}' if self.calendar_shortcut else ''))

    def compose_label(self):
        return '记日程' + (f'  {self.calendar_shortcut}' if self.calendar_shortcut else '')

    def retry_shortcut(self):
        if not self.hotkey.retry():
            return
        self.calendar_shortcut = self.hotkey.shortcut
        self.update_shortcut_labels()
        if self.desktop:
            self.desktop.calendar_shortcut = self.calendar_shortcut
        logging.info('Calendar shortcut acquired: %s', self.calendar_shortcut)
        if self.hotkey.active_id == Hotkey.PRIMARY:
            self.shortcut_retry.stop()

    def make_menu(self):
        menu = QMenu()
        compose = self.compose_label()
        if self.desktop:
            menu.addAction('写便签', self.show_note_panel)
        for text, fn in [(compose, self.show_composer), ('查看日历', self.show_calendar),
                         ('截图记日程', self.capture), ('立即同步日历屏', lambda: self.sync(True)),
                         ('撤销上次操作', self.undo), ('设置', self.show_settings)]:
            menu.addAction(text, fn)
        menu.addSeparator()
        menu.addAction('退出 DeskBuddy', self.quit)
        return menu

    def context_menu(self, point):
        self.panel.hide()
        self.hover_timer.stop()
        self.make_menu().exec(point)

    def save_position(self):
        self.settings.pet_x, self.settings.pet_y = self.pet.x(), self.pet.y()
        self.settings.save()

    def show_calendar(self):
        if QApplication.activeModalWidget() is not None:
            return
        if self.editor_dialog and self.editor_dialog.isVisible(): return
        if self.overlays or self.composer.isVisible() or self.pet.drag_start is not None:
            return
        if not self.panel.isVisible():
            self.panel.prepare()
        self.panel.refresh_marks()
        self.panel.refresh_touch()
        area = self.pet.screen().availableGeometry()
        x = self.pet.x() - self.panel.width() - 8
        if x < area.left():
            x = self.pet.x() + self.pet.width() + 8
        x = max(area.left(), min(x, area.right() - self.panel.width()))
        y = max(area.top() + 8, min(self.pet.y() + self.pet.height() - self.panel.height(), area.bottom() - self.panel.height() - 8))
        self.panel.show_panel(x, y, self.pet.screen())
        self.leave_count = 0

    def check_hover(self):
        if (not self.panel.isVisible() or self.panel.editing_note() or
                QApplication.activePopupWidget() or QApplication.activeModalWidget()):
            return
        point = QCursor.pos()
        in_pet = self.pet.frameGeometry().adjusted(-15, -15, 15, 15).contains(point)
        in_panel = self.panel.frameGeometry().adjusted(-15, -15, 15, 15).contains(point)
        self.leave_count = 0 if in_pet or in_panel else self.leave_count + 1
        if self.leave_count >= 3:
            self.panel.hide()

    def show_note_panel(self):
        self.show_calendar()
        if self.panel.isVisible():
            self.panel.write_note()

    def show_composer(self, text=''):
        if self.editor_dialog and self.editor_dialog.isVisible():
            self.editor_dialog.focus_editor()
            return
        logging.info('Composer requested')
        self.panel.hide()
        self.hover_timer.stop()
        if self.overlays:
            return
        if isinstance(text, str) and text and not self.composer.busy:
            self.composer.reset()
            self.composer.set_text(text)
        self.composer.present(self.app.screenAt(QCursor.pos()) or self.app.primaryScreen())

    def apply_panel_action(self, action):
        changed, _ = self.store.apply([action])
        self.refresh(True)
        verb = '已删除' if action['kind'] == 'delete' else '已修改'
        message = verb + '：' + event_label(changed[0])
        self.composer.set_feedback(message + ' · 可点“撤销上次”恢复。')
        self.notify('日历已更新', message)

    def delete_event(self, occurrence):
        original = next((event for event in self.store.all() if event.id == occurrence.id), None)
        if original is None:
            self.refresh()
            return
        scope = '整个重复日程系列' if original.recurrence != 'none' else '日程'
        if self.panel.confirm_delete(scope, original.title):
            try:
                self.apply_panel_action({'kind': 'delete', 'event_id': original.id,
                                         '_expected_event': asdict(original)})
            except (Clarification, ValueError, OSError) as error:
                self.notify('删除日程失败', str(error))

    def show_editor(self, occurrence):
        if self.editor_dialog and self.editor_dialog.isVisible():
            self.editor_dialog.focus_editor()
            return
        original = next((event for event in self.store.all() if event.id == occurrence.id), None)
        if original is None:
            self.notify('日程已变化', '这条日程已删除，请刷新后选择。'); self.refresh(); return
        self.panel.hide(); self.hover_timer.stop()
        dialog = create_editor(self, original, occurrence)
        self.editor_dialog = dialog
        def finished(code):
            self.editor_dialog = None; dialog.deleteLater()
        dialog.finished.connect(finished)
        dialog.present(self.app.screenAt(QCursor.pos()) or self.app.primaryScreen())

    def capture(self):
        if self.composer.busy or self.overlays:
            return
        self.composer.hide()
        self.panel.hide()
        self.pet.hide()
        self.hover_timer.stop()
        QTimer.singleShot(250, self.start_capture)

    def start_capture(self):
        if hasattr(native, "RegionSelector"):
            from pc.capture import NativeCapture
            try:
                self.overlays.append(NativeCapture(
                    QTimer.singleShot, self.native_capture_done,
                    rgb_image=lambda size, data: QImage(
                        data, *size, size[0] * 3, QImage.Format.Format_RGB888).copy()))
                return
            except (ValueError, OSError):
                logging.exception("Native region selection unavailable, using Qt")
        screenshots = [(screen, screen.grabWindow(0)) for screen in self.app.screens()]
        for screen, pixmap in screenshots:
            if pixmap.isNull():
                continue
            overlay = SnipOverlay(screen, pixmap)
            overlay.captured.connect(self.capture_done)
            overlay.cancelled.connect(self.capture_cancelled)
            self.overlays.append(overlay)
        for overlay in self.overlays:
            overlay.show()
            overlay.raise_()
            overlay.activateWindow()
        if not self.overlays:
            self.capture_cancelled()
            self.composer.set_feedback('无法截取屏幕，请试试粘贴图片或选择图片文件。')

    def native_capture_done(self, image):
        if image is None:
            self.capture_cancelled()
        else:
            self.capture_done(image)

    def close_overlays(self):
        overlays, self.overlays = self.overlays, []
        for overlay in overlays:
            overlay.close()
            if isinstance(overlay, QObject):
                overlay.deleteLater()
        self.pet.show()

    def capture_done(self, image):
        self.close_overlays()
        self.composer.add_image(image)
        self.show_composer()

    def capture_cancelled(self):
        self.close_overlays()
        self.show_composer()

    def submit(self):
        c = self.composer
        text = c.get_text().strip()
        if c.busy or not text and not c.images and not c.files:
            return
        if c.reviewing and c.draft_actions is not None and text == c.draft_text and not c.images and not c.files:
            try:
                self.commit_actions(c.draft_actions)
            except (Clarification, ValueError) as error:
                c.draft_actions = None
                c.set_feedback(str(error) + ' 请在下方文字中修改后重试。')
            return
        c.set_busy(True)
        c.set_feedback('正在理解日程… 首次加载模型可能需要稍等片刻。')
        conversation = list(c.conversation)
        images = [image_base64(image) for image in c.images]
        files = list(c.files)
        reviewed = c.reviewing
        force_draft = bool(images or files)
        events = self.store.all()
        # The worker receives a settings snapshot and never accesses SQLite or widgets.
        llm = Ollama(replace(self.settings))
        def result(response):
            self.handle_plan(response, force_draft=force_draft, reviewed=reviewed)
        def error(message):
            c.set_busy(False)
            c.set_feedback('暂时没有录入：' + message + '\n可在设置中检查模型接口。')
            self.show_composer()
        def understand():
            user = {'role': 'user', 'content': text or '请提取附件中的全部日程，加入日历。'}
            attached_images = list(images)
            for path in files:
                attachment = read_attachment(path)
                user['content'] += '\n\n' + attachment.text
                attached_images.extend(attachment.images)
            if len(user['content']) > MAX_CHARS:
                raise ValueError('本次文字超过 24000 字，请只保留日程有关的部分；尚未写入任何日程。')
            if attached_images:
                user['images'] = attached_images
            response = llm.parse([*conversation, user], events, reviewed=reviewed, from_files=bool(files))
            response['_user'] = user
            return response
        self.task(understand, result, error)

    def handle_plan(self, response, *, force_draft=False, reviewed=False):
        c = self.composer
        c.set_busy(False)
        if response['status'] == 'ready':
            try:
                if force_draft or response.get('needs_review', False) and not reviewed:
                    self.show_draft(response)
                else:
                    self.commit_actions(response['actions'])
                return
            except (Clarification, ValueError) as question:
                response = {**response, 'status': 'clarify', 'message': str(question), 'actions': []}
        if force_draft and response['status'] == 'clarify':
            self.show_draft(response)
            return
        c.set_feedback(response['message'])
        if response['status'] == 'clarify':
            if response.get('_user'):
                c.conversation.append(response['_user'])
            c.conversation.append({'role': 'assistant', 'content': json.dumps(
                {k: response[k] for k in ('status', 'message', 'actions')}, ensure_ascii=False)})
            c.draft_actions = None
            self.show_composer()
        else:
            c.conversation.clear()

    def show_draft(self, response):
        c = self.composer
        ready = response.get('status', 'ready') == 'ready'
        text = format_draft(response['actions'], self.store.all()) if ready else response.get('_recognized_text', '')
        if not text:
            text = c.get_text() or response.get('_user', {}).get('content', '')
        c.conversation.clear()
        c.images.clear(); c.files.clear(); c.refresh_images()
        c.reviewing = True
        c.draft_text = text.strip()
        c.draft_actions = response['actions'] if ready else None
        c.set_text(c.draft_text)
        c.set_feedback(f'已整理 {len(response["actions"])} 项日程，尚未写入。请直接修改下方文字，再次点击“理解并加入”。'
                           if ready else response['message'] + ' 请直接在下方文字中补充后再次点击“理解并加入”。')
        self.show_composer()

    def commit_actions(self, actions):
        changed, duplicates = self.store.apply(actions)
        c = self.composer
        c.conversation.clear(); c.set_text(''); c.images.clear(); c.files.clear(); c.refresh_images()
        c.reviewing = False; c.draft_text = ''; c.draft_actions = None
        labels = [e.title + ' ' + e.dt.strftime('%Y-%m-%d') + (e.dt.strftime(' %H:%M') if e.has_time else '') for e in changed]
        message = '已处理日程：' + '；'.join(labels) if labels else '日程没有变化。'
        if duplicates:
            message += f' 已跳过 {duplicates} 项重复日程。'
        c.set_feedback('✓ ' + message + '  可点“撤销上次”回退。')
        self.refresh(True); self.notify('日历已更新', message)

    def undo(self):
        if self.composer.busy:
            self.notify('请稍等', '正在理解日程，完成后可以撤销。')
            return
        if self.store.undo():
            self.composer.set_feedback('已撤销上一次日历操作。')
            self.refresh(True)
            self.notify('已撤销', '日历已恢复到上一次操作之前。')
        else:
            self.notify('没有可撤销的操作', '日历还没有发生更改。')

    def refresh(self, persist=False):
        self.panel.refresh_marks()
        self.sync(persist)

    def sync(self, persist=False):
        today = now().date()
        first = today.replace(day=1)
        events = self.store.between(first, today + timedelta(days=62))
        image = render_display(events, rotation=self.settings.rotation, theme=self.settings.theme)
        self.ble.submit(pack_frame(image), persist, self.settings.rotation, self.settings.theme)
        try:
            self.ble.submit_snapshot(snapshot(self.store.all(), self.settings.rotation, self.settings.theme))
        except ValueError as error:
            self.notify('提醒列表尚未同步', str(error))
        image.save(DATA / 'display-preview.png')

    def device_delete(self, action, event_id):
        try:
            removed = self.store.delete_from_device(action, event_id)
        except Exception:
            logging.exception('Device deletion could not be committed')
            self.notify('删除尚未同步', '设备已保留删除记录，重新连接后会重试。')
            self.ble.retry_deletion(action)
            return
        self.ble.ack_deletion(action)
        if removed:
            self.refresh(True)
            self.notify('已从日历屏删除', removed.title + ' · 可在桌面助手撤销')

    def on_ble_status(self, status):
        self.ble_status = status
        (DATA / 'connection.json').write_text(json.dumps({'status': status, 'time': now().isoformat()}, ensure_ascii=False), 'utf-8')

    def remember_device(self, address):
        if self.settings.ble_address != address:
            self.settings.ble_address = address
            self.settings.save()

    def reminders(self):
        if self.device_ready:
            self.all_day_reminders()
        for event in self.store.due_reminders(now()):
            self.notify('日程提醒 · ' + event.dt.strftime('%H:%M'), event.title + (' · ' + event.location if event.location else ''))

    def on_device_link(self, linked):
        self.panel.device_status.set_link(linked)
        if not linked:
            self.device_ready = False

    def on_device_synced(self):
        self.device_ready = True
        self.all_day_reminders()

    def all_day_reminders(self):
        events = self.store.connection_day_reminders(now())
        if events:
            self.notify('今日全天事项', '\n'.join(event.title + (' · ' + event.location if event.location else '') for event in events))

    def notify(self, title, message):
        if self.desktop:
            self.desktop.notify(title, message)

    def on_wechat_status(self, text):
        self.wechat_status = text
        (DATA / 'wechat-status.json').write_text(json.dumps({'status': text, 'time': now().isoformat()}, ensure_ascii=False), 'utf-8')

    def configure_wechat(self):
        if self.offline:
            return
        if self.wechat_worker and self.wechat_worker.isRunning():
            self.wechat_worker.requestInterruption()
            self.wechat_worker.wait(14000)
        try:
            self.wechat_login = credentials.load('wechat')
            if not self.settings.wechat_enabled or not self.wechat_login.get('bot_token'):
                self.on_wechat_status('微信接收已暂停' if self.wechat_login else '尚未登录微信')
                return
            self.wechat_worker = WechatWorker(self.wechat_login, self.wechat_queue)
            self.wechat_worker.status.connect(self.on_wechat_status)
            self.wechat_worker.start()
        except Exception:
            self.on_wechat_status('无法读取本机微信登录，请重新扫码。')
        finally:
            if self.desktop:
                self.desktop.events.put(("wechat_relay",
                                        self.settings.wechat_enabled and bool(self.wechat_login.get("bot_token"))))

    def start_wechat_login(self):
        if self.wechat_login_worker and self.wechat_login_worker.isRunning():
            return
        self.wechat_qr_content = ''
        self.wechat_verify_needed = False
        self.on_wechat_status('正在获取微信登录二维码…')
        worker = LoginWorker(); self.wechat_login_worker = worker
        worker.status.connect(self.on_wechat_status)
        def show_qr(content):
            self.wechat_qr_content = content
        def verified(login):
            if worker.isInterruptionRequested():
                return
            credentials.save('wechat', login)
            self.settings.wechat_enabled = True; self.settings.save()
            self.on_wechat_status('已登录，仅接受扫码账号本人的私聊。')
            self.configure_wechat()
        def verify_needed():
            self.wechat_verify_needed = True
        def finished():
            self.wechat_qr_content = ''
            self.wechat_verify_needed = False
        worker.qr.connect(show_qr)
        worker.verified.connect(verified)
        worker.verify_needed.connect(verify_needed)
        worker.finished.connect(finished)
        worker.start()

    def submit_wechat_code(self, code):
        if self.wechat_login_worker:
            self.wechat_login_worker.code = code.strip()

    def logout_wechat(self):
        if self.wechat_login_worker and self.wechat_login_worker.isRunning():
            self.wechat_login_worker.requestInterruption()
        self.settings.wechat_enabled = False; self.settings.save()
        credentials.save('wechat', {})
        self.configure_wechat()

    def process_wechat(self):
        if (self.remote_active or self.jobs or self.composer.busy or not self.settings.wechat_enabled
                or not self.wechat_login.get('ilink_bot_id')):
            return
        account = self.wechat_login['ilink_bot_id']
        job = self.wechat_queue.pending(account)
        if not job:
            return
        prior = self.store.receipt(job['key'])
        if prior is not None:
            changed, duplicates = prior
            reply = '这条指令已经处理：\n' + '\n'.join(event_label(event) for event in changed)
            self.wechat_queue.finish(job['key'], reply, account, {})
            return
        self.remote_active = True
        events = self.store.all()
        settings = replace(self.settings)
        session = self.wechat_queue.session(account)
        login = dict(self.wechat_login)
        def finished(response):
            try:
                if not self.settings.wechat_enabled or self.wechat_login.get('ilink_bot_id') != account:
                    self.wechat_queue.finish(job['key'], '微信连接已断开，这条指令尚未写入日历。', account, session)
                    return
                next_session = response.get('session', {})
                if response['mode'] == 'commit':
                    try:
                        actions = response['actions']
                        changed, duplicates = self.store.apply(actions, receipt=job['key'])
                        reply = describe(actions, changed, duplicates)
                    except (Clarification, ValueError) as error:
                        reply = '未写入日历：' + str(error)
                    else:
                        self.refresh(True)
                        self.notify('微信日程已更新', reply)
                else:
                    reply = response['reply']
                self.wechat_queue.finish(job['key'], reply, account, next_session)
            except Exception:
                # A committed change has a durable receipt; the next pass recovers
                # its reply without applying a relative shift a second time.
                logging.warning('WeChat queue result will be retried')
            finally:
                self.remote_active = False
        def failed(message):
            self.remote_active = False
            self.wechat_queue.finish(job['key'], '这条指令尚未写入：' + message + '\n可修改后重新发送。', account, session)
        self.task(lambda: understand_remote(settings, job['message'], session, events, login), finished, failed)

    def show_settings(self):
        self.panel.hide()
        if self.desktop:
            self.desktop.show_settings()

    def quit(self):
        if self.jobs:
            self.notify('正在处理日程', '请等当前任务结束后再退出。')
            return
        self.app.quit()

    def shutdown(self):
        self.shortcut_retry.stop()
        self.server.close()
        self.save_position()
        if self.hotkey:
            self.hotkey.close()
        self.ble.requestInterruption()
        self.ble.wait(12_000)
        for worker in (self.wechat_worker, self.wechat_login_worker):
            if worker and worker.isRunning():
                worker.requestInterruption(); worker.wait(14000)
        if self.editor_dialog:
            self.editor_dialog.close()
        self.composer.close()
        if self.overlays:
            self.close_overlays()
        self.panel.close()
        self.pet.close()
        self.store.db.close()
