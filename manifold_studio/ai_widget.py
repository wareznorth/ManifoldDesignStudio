"""Optional, explicit-send AI assistance and reviewed circuit changes."""
from __future__ import annotations

import copy
import json
import os
import threading
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGraphicsItem, QGraphicsView, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from . import ai_connection, ai_design


MAX_QUESTION_CHARS = 12_000
MAX_HISTORY_CHARS = 24_000


def _label(text, *, muted=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if muted:
        widget.setStyleSheet('color:#64788d;')
    return widget


class _RequestSignals(QObject):
    delta = Signal(int, str)
    completed = Signal(int, str)
    failed = Signal(int, str)
    cancelled = Signal(int)


def _emit(signal, *arguments):
    # A daemon request can finish after its owning window has been destroyed.
    try:
        signal.emit(*arguments)
    except RuntimeError:
        pass


def _run_request(signals, request_id, config, key, messages, cancel, draft):
    """No QWidget references enter the background thread."""
    try:
        text = ai_connection.stream_response(
            config, key, messages, on_delta=lambda chunk: _emit(signals.delta, request_id, chunk),
            cancel=cancel, json_mode=draft,
        )
        if cancel.is_set():
            _emit(signals.cancelled, request_id)
        else:
            _emit(signals.completed, request_id, text)
    except ai_connection.RequestCancelled:
        _emit(signals.cancelled, request_id)
    except ai_connection.AIConnectionError as exc:
        _emit(signals.failed, request_id, str(exc))
    except Exception:
        # Neither raw response bodies nor credentials belong in UI diagnostics.
        _emit(signals.failed, request_id, 'The AI request could not finish. Check the connection and try again.')


class _CircuitPreview(QGraphicsView):
    """A pan/zoom view without editing tools or circuit keyboard shortcuts."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('aiCircuitPreview')
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMinimumHeight(210)

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        if .1 <= self.transform().m11() * factor <= 25:
            self.scale(factor, factor)
        event.accept()


class AIAssistantDialog(QDialog):
    """One optional AI session; only Send/Test communicate with a provider."""
    def __init__(self, get_project, library, apply_prepared, parent=None):
        super().__init__(parent)
        self.setWindowTitle('AI assistant — Manifold Design Studio')
        self.setObjectName('aiAssistantDialog')
        self.setModal(False)
        self.resize(1030, 780)
        self.setMinimumSize(790, 660)
        self.get_project = get_project
        self.library = library
        self.apply_prepared = apply_prepared
        self.store = ai_connection.AISettingsStore()
        self._session_keys = {}
        self._key_identity = None
        self._settings_loading = False
        self._request_id = None
        self._next_request_id = 0
        self._request_kind = None
        self._request_question = ''
        self._request_snapshot = None
        self._request_context = None
        self._cancel = None
        self._thread = None
        self._permanent_shutdown = False
        self._history = []
        self._delta_buffer = []
        self._response_text = ''
        self._prepared = None
        self._preview_owner = None
        self._signals = _RequestSignals(self)
        self._signals.delta.connect(self._on_delta, Qt.ConnectionType.QueuedConnection)
        self._signals.completed.connect(self._on_completed, Qt.ConnectionType.QueuedConnection)
        self._signals.failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)
        self._signals.cancelled.connect(self._on_cancelled, Qt.ConnectionType.QueuedConnection)
        self._stream_timer = QTimer(self)
        self._stream_timer.setInterval(40)
        self._stream_timer.timeout.connect(self._flush_stream)
        self._build_ui()
        self._load_connection()

    @property
    def busy(self):
        return self._request_id is not None

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        title = _label('AI assistant')
        title.setStyleSheet('font-size:21px;font-weight:700;color:#17293d;')
        layout.addWidget(title)
        layout.addWidget(_label('Ask about your design or draft circuit changes. Review a draft before applying it; Undo restores the previous circuit.', muted=True))
        self.destination = _label('Choose a connection.', muted=True)
        self.destination.setObjectName('aiDestination')
        layout.addWidget(self.destination)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('aiTabs')
        layout.addWidget(self.tabs, 1)

        assistant = QWidget()
        chat = QVBoxLayout(assistant)
        chat.setContentsMargins(12, 12, 12, 12)
        self.output = QPlainTextEdit()
        self.output.setObjectName('aiConversation')
        self.output.setReadOnly(True)
        self.output.setPlaceholderText('Your conversation appears here. Connect once, then ask in plain language.')
        self.output.document().setMaximumBlockCount(1200)
        self.output.setStyleSheet('QPlainTextEdit { background:white;border:1px solid #dbe3eb;border-radius:6px;padding:10px; }')
        chat.addWidget(self.output, 1)
        starters = QHBoxLayout()
        for text, prompt, draft in (
            ('Explain this circuit', 'Explain how the current hydraulic circuit works, using its component tags and line names.', False),
            ('Check connections', 'Review the circuit connections for missing ports, inconsistent line names, and questions I should resolve.', False),
            ('Draft a simple circuit', 'Add a simple pump, reservoir, relief valve, directional valve, and double-acting cylinder circuit. Arrange and connect the symbols clearly. Use distinct line names.', True),
        ):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, p=prompt, d=draft: self._starter(p, d))
            starters.addWidget(button)
        chat.addLayout(starters)
        controls = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.setObjectName('aiMode')
        self.mode.addItems(['Ask about design', 'Draft circuit changes'])
        self.mode.currentIndexChanged.connect(self._update_mode)
        controls.addWidget(self.mode)
        self.include_context = QCheckBox('Include current design')
        self.include_context.setObjectName('aiIncludeContext')
        self.include_context.setChecked(True)
        self.include_context.toggled.connect(self._update_mode)
        controls.addWidget(self.include_context)
        self.context_button = QPushButton('View shared summary')
        self.context_button.clicked.connect(self.show_context)
        controls.addWidget(self.context_button)
        controls.addStretch()
        chat.addLayout(controls)
        self.sharing_note = _label('When you send, your message and selected design summary go to the provider shown above. CAD files and local file paths are excluded.', muted=True)
        chat.addWidget(self.sharing_note)
        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName('aiPrompt')
        self.prompt_input.setPlaceholderText('Describe what you want help with…')
        self.prompt_input.setMinimumHeight(75)
        self.prompt_input.setMaximumHeight(115)
        self.prompt_input.setStyleSheet('QPlainTextEdit { background:white;border:1px solid #cbdbe7;border-radius:6px;padding:8px; }')
        self.prompt_input.textChanged.connect(self._update_mode)
        chat.addWidget(self.prompt_input)
        row = QHBoxLayout()
        self.clear_button = QPushButton('Clear conversation')
        self.clear_button.clicked.connect(self.clear_conversation)
        row.addWidget(self.clear_button)
        row.addStretch()
        self.stop_button = QPushButton('Stop')
        self.stop_button.setObjectName('aiStop')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_request)
        row.addWidget(self.stop_button)
        self.send_button = QPushButton('Send')
        self.send_button.setObjectName('primary')
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        chat.addLayout(row)
        self.tabs.addTab(assistant, 'Assistant')

        review = QWidget()
        review_layout = QVBoxLayout(review)
        self.review_note = _label('Drafts appear here for review. Nothing changes until you select Apply circuit changes.')
        review_layout.addWidget(self.review_note)
        split = QSplitter(Qt.Orientation.Vertical)
        self.review_text = QPlainTextEdit()
        self.review_text.setObjectName('aiDraftReview')
        self.review_text.setReadOnly(True)
        self.review_text.setPlaceholderText('Request a draft from the Assistant tab.')
        split.addWidget(self.review_text)
        self.preview = _CircuitPreview()
        split.addWidget(self.preview)
        split.setSizes([170, 330])
        review_layout.addWidget(split, 1)
        review_row = QHBoxLayout()
        fit = QPushButton('Fit preview')
        fit.clicked.connect(self._fit_preview)
        review_row.addWidget(fit)
        review_row.addStretch()
        self.apply_button = QPushButton('Apply circuit changes')
        self.apply_button.setObjectName('aiApplyDraft')
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_draft)
        review_row.addWidget(self.apply_button)
        review_layout.addLayout(review_row)
        self.tabs.addTab(review, 'Review draft')

        connection = QWidget()
        connection_layout = QVBoxLayout(connection)
        group = QGroupBox('Connection')
        form = QFormLayout(group)
        form.setContentsMargins(16, 20, 16, 16)
        form.setSpacing(12)
        self.provider = QComboBox()
        self.provider.setObjectName('aiProvider')
        self.provider.addItem('OpenAI', 'openai')
        self.provider.addItem('OpenAI-compatible / local', 'compatible')
        self.provider.currentIndexChanged.connect(self._provider_changed)
        form.addRow('Provider', self.provider)
        self.base_url = QLineEdit()
        self.base_url.setObjectName('aiBaseUrl')
        self.base_url.setPlaceholderText('https://api.openai.com/v1')
        self.base_url.editingFinished.connect(self._connection_changed)
        form.addRow('Base URL', self.base_url)
        self.model_input = QLineEdit()
        self.model_input.setObjectName('aiModel')
        self.model_input.setPlaceholderText('Model ID from your provider')
        self.model_input.editingFinished.connect(self._update_destination)
        form.addRow('Model', self.model_input)
        self.api_key_input = QLineEdit()
        self.api_key_input.setObjectName('aiApiKey')
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText('Provider API key; local servers may leave this blank')
        form.addRow('API key', self.api_key_input)
        self.remember_key = QCheckBox('Remember key for this Windows account')
        self.remember_key.setObjectName('aiRememberKey')
        self.remember_key.setEnabled(os.name == 'nt')
        self.remember_key.setToolTip('Uses Windows account encryption. Keys are never included in projects or release files.')
        form.addRow('', self.remember_key)
        connection_layout.addWidget(group)
        connection_layout.addWidget(_label('Connect with your provider API key. Requests use that provider and account. The rest of the application works without AI.', muted=True))
        connection_layout.addWidget(_label('For a local OpenAI-compatible server, enter its /v1 base URL and the model ID you have loaded. HTTP is supported only on this computer.'))
        connection_layout.addWidget(_label('Your key stays in this session unless you choose to remember it. Connection testing sends a short test message without your design.', muted=True))
        connection_row = QHBoxLayout()
        self.save_connection_button = QPushButton('Save connection')
        self.save_connection_button.clicked.connect(self.save_connection)
        connection_row.addWidget(self.save_connection_button)
        self.test_connection_button = QPushButton('Test connection')
        self.test_connection_button.setObjectName('aiTestConnection')
        self.test_connection_button.clicked.connect(self.test_connection)
        connection_row.addWidget(self.test_connection_button)
        self.forget_key_button = QPushButton('Forget saved key')
        self.forget_key_button.clicked.connect(self.forget_key)
        connection_row.addWidget(self.forget_key_button)
        connection_row.addStretch()
        connection_layout.addLayout(connection_row)
        connection_layout.addStretch()
        self.tabs.addTab(connection, 'Connection')

        self.status = _label('Connect once, then send a message.', muted=True)
        self.status.setObjectName('aiStatus')
        layout.addWidget(self.status)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self._update_mode()

    def _load_connection(self):
        try:
            config = self.store.load()
            self._set_config(config)
            if config.provider == 'openai' and not self.api_key_input.text():
                self.tabs.setCurrentIndex(2)
                self.status.setText('Add your provider API key, then Test connection or start a conversation.')
        except ai_connection.AIConnectionError as exc:
            self._set_config(ai_connection.AIConfig())
            self.tabs.setCurrentIndex(2)
            self.status.setText(str(exc))

    def _set_config(self, config):
        self._settings_loading = True
        try:
            self.provider.setCurrentIndex(max(0, self.provider.findData(config.provider)))
            self.base_url.setText(config.base_url)
            self.model_input.setText(config.model)
        finally:
            self._settings_loading = False
        self._connection_changed()

    @staticmethod
    def _identity(config):
        return (config.provider, config.base_url)

    def _config(self):
        return ai_connection.AIConfig(
            provider=self.provider.currentData(), base_url=self.base_url.text().strip(),
            model=self.model_input.text().strip(),
        ).validate()

    def _provider_changed(self, *_):
        if self._settings_loading:
            return
        if self.provider.currentData() == 'openai':
            self.base_url.setText('https://api.openai.com/v1')
            self.model_input.setText('gpt-6.1-terra')
        else:
            self.base_url.setText('http://localhost:1234/v1')
            self.model_input.clear()
        self._connection_changed()

    def _connection_changed(self):
        if self._settings_loading:
            return
        try:
            config = ai_connection.AIConfig(
                provider=self.provider.currentData(), base_url=self.base_url.text().strip(),
                model=self.model_input.text().strip() or 'model-not-yet-selected',
            ).validate()
        except ai_connection.AIConnectionError:
            # Clear credentials immediately when the destination is edited, even
            # if the new model/URL is not valid enough to form a request yet.
            identity = (self.provider.currentData(), self.base_url.text().strip().rstrip('/'))
            self._switch_key(identity, None)
            self._update_destination()
            return
        self._switch_key(self._identity(config), config)
        self._update_destination()

    def _switch_key(self, identity, config):
        if identity == self._key_identity:
            return
        if self._key_identity is not None:
            self._session_keys[self._key_identity] = self.api_key_input.text()
            # A conversation derived from one service or local design must not
            # be silently replayed to a different provider or endpoint.
            self.clear_conversation()
            self.status.setText('Connection changed. A new conversation has started.')
        self._key_identity = identity
        self.remember_key.setChecked(False)
        if identity in self._session_keys:
            key = self._session_keys[identity]
        else:
            try:
                key = self.store.get_key(config) if config is not None else ''
            except ai_connection.AIConnectionError as exc:
                key = ''
                self.status.setText(str(exc))
        self.api_key_input.setText(key)
        if config is not None and os.name == 'nt':
            try:
                self.remember_key.setChecked(self.store.has_saved_key(config))
            except ai_connection.AIConnectionError as exc:
                self.status.setText(str(exc))

    def _update_destination(self):
        try:
            parsed = urlsplit(self.base_url.text().strip())
            host = parsed.hostname or 'choose a provider'
        except ValueError:
            host = 'check the provider URL'
        model = self.model_input.text().strip() or 'choose a model'
        self.destination.setText(f'Destination: {host}  ·  Model: {model}')

    def _connection_for_request(self):
        config = self._config()
        self._switch_key(self._identity(config), config)
        key = self.api_key_input.text().strip()
        self._session_keys[self._identity(config)] = key
        return config, key

    def save_connection(self):
        if self.busy:
            return
        try:
            config, key = self._connection_for_request()
            self.store.save(config)
            if self.remember_key.isChecked() and key:
                self.store.save_key(config, key)
            else:
                self.store.forget_key(config)
            self.status.setText('Connection saved. Select Assistant to send a message.')
            self._update_destination()
        except ai_connection.AIConnectionError as exc:
            self.status.setText(str(exc))

    def forget_key(self):
        if self.busy:
            return
        try:
            config = self._config()
            self.store.forget_key(config)
            self._session_keys.pop(self._identity(config), None)
            self.api_key_input.clear()
            self.remember_key.setChecked(False)
            self.status.setText('The saved key and this session’s key have been cleared.')
        except ai_connection.AIConnectionError as exc:
            self.status.setText(str(exc))

    def _starter(self, prompt, draft):
        if self.busy:
            return
        self.mode.setCurrentIndex(1 if draft else 0)
        self.prompt_input.setPlainText(prompt)
        self.tabs.setCurrentIndex(0)
        self.prompt_input.setFocus()

    def _update_mode(self, *_):
        if not hasattr(self, 'send_button'):
            return
        drafting = self.mode.currentIndex() == 1
        has_context = self.include_context.isChecked()
        self.send_button.setText('Draft changes' if drafting else 'Send')
        self.send_button.setEnabled(not self.busy and bool(self.prompt_input.toPlainText().strip()) and (has_context or not drafting))
        self.context_button.setEnabled(has_context and not self.busy)
        self.sharing_note.setText(
            'When you send, your message, conversation, and selected design summary go to the provider shown above. CAD files and local file paths are excluded.'
            if has_context else 'No new design summary is attached. Your message and earlier conversation still go to the selected provider; Clear conversation starts fresh. Include the design to draft circuit changes.'
        )

    def show_context(self):
        try:
            context = ai_design.build_context(copy.deepcopy(self.get_project()), self.library)
            text = json.dumps(context, ensure_ascii=False, indent=2)
        except (ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Design summary shared with AI')
        dialog.resize(780, 600)
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label('This is the design summary included when you send. Your message and conversation are included separately.'))
        summary = QPlainTextEdit(text)
        summary.setReadOnly(True)
        layout.addWidget(summary, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _set_busy(self, busy):
        self.stop_button.setEnabled(busy)
        for control in (self.provider, self.base_url, self.model_input, self.api_key_input,
                        self.remember_key, self.save_connection_button,
                        self.test_connection_button, self.forget_key_button,
                        self.mode, self.include_context, self.clear_button):
            control.setEnabled(not busy)
        if os.name != 'nt':
            self.remember_key.setEnabled(False)
        self.prompt_input.setReadOnly(busy)
        self._update_mode()

    def test_connection(self):
        if self.busy or self._permanent_shutdown:
            return
        try:
            config, key = self._connection_for_request()
        except ai_connection.AIConnectionError as exc:
            self.status.setText(str(exc))
            return
        self._start_request(config, key, [{'role': 'user', 'content': 'Reply with the single word Connected.'}], 'test')
        self.status.setText('Testing the selected provider and model… No design summary is sent.')

    def send(self):
        if self.busy or self._permanent_shutdown:
            return
        question = self.prompt_input.toPlainText().strip()
        if not question:
            self.status.setText('Enter a message first.')
            return
        if len(question) > MAX_QUESTION_CHARS:
            self.status.setText(f'Keep your message within {MAX_QUESTION_CHARS:,} characters.')
            return
        draft = self.mode.currentIndex() == 1
        if draft and not self.include_context.isChecked():
            self.status.setText('Include the current design to draft reviewed circuit changes.')
            return
        try:
            config, key = self._connection_for_request()
            snapshot = copy.deepcopy(self.get_project()) if self.include_context.isChecked() else None
            context = ai_design.build_context(snapshot, self.library) if snapshot is not None else None
            messages = ai_design.build_messages(question, context, self._history, draft=draft)
        except (ai_connection.AIConnectionError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._request_question, self._request_snapshot, self._request_context = question, snapshot, context
        self._invalidate_draft()
        self._append_output(('\n\n' if self.output.toPlainText() else '') + 'You\n' + question + '\n\nAssistant\n')
        if draft:
            self._append_output('Drafting circuit changes…')
        self._start_request(config, key, messages, 'draft' if draft else 'ask')
        self.status.setText('Drafting circuit changes…' if draft else 'Waiting for the assistant…')

    def _start_request(self, config, key, messages, kind):
        self._next_request_id += 1
        self._request_id = self._next_request_id
        self._request_kind = kind
        self._cancel = threading.Event()
        self._delta_buffer.clear()
        self._response_text = ''
        self._set_busy(True)
        self.apply_button.setEnabled(False)
        self._stream_timer.start()
        self._thread = threading.Thread(
            target=_run_request,
            args=(self._signals, self._request_id, config, key, messages, self._cancel, kind == 'draft'),
            daemon=True, name='ManifoldAIRequest',
        )
        self._thread.start()

    def _append_output(self, text):
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.output.setTextCursor(cursor)
        self.output.ensureCursorVisible()

    def _on_delta(self, request_id, text):
        if request_id == self._request_id and not self._permanent_shutdown:
            self._delta_buffer.append(text)

    def _flush_stream(self):
        if not self._delta_buffer:
            return
        text = ''.join(self._delta_buffer)
        self._delta_buffer.clear()
        self._response_text += text
        if self._request_kind == 'ask':
            self._append_output(text)
            self.status.setText('Receiving response…')

    def _finish_request(self):
        self._stream_timer.stop()
        self._request_id = None
        self._thread = None
        self._cancel = None
        self._set_busy(False)
        self.apply_button.setEnabled(self._prepared is not None and bool(self._prepared.changes))

    def _on_completed(self, request_id, text):
        if request_id != self._request_id or self._permanent_shutdown:
            return
        if self._cancel is not None and self._cancel.is_set():
            self._on_cancelled(request_id)
            return
        self._flush_stream()
        kind = self._request_kind
        if kind == 'test':
            self._finish_request()
            self.status.setText('Connected. The selected provider and model returned a response.')
            return
        if kind == 'ask':
            if text.startswith(self._response_text):
                self._append_output(text[len(self._response_text):])
            elif text != self._response_text:
                self._append_output('\n' + text)
            self._remember_exchange(text)
            self._finish_request()
            self.status.setText('Response complete.')
            return
        self._finish_request()
        try:
            proposal = ai_design.parse_proposal(text)
            self._prepared = ai_design.prepare_proposal(self._request_snapshot, self.library, proposal)
            changes = '\n'.join(f'{i}. {change}' for i, change in enumerate(self._prepared.changes, 1))
            self.review_text.setPlainText(self._prepared.summary + '\n\n' + changes)
            self._show_preview(self._prepared.document)
            self.apply_button.setEnabled(bool(self._prepared.changes))
            self._append_output('\n\n' + self._prepared.summary + '\nReview the draft before applying it. The current circuit has not changed.')
            self._remember_exchange('Draft preview, not applied: ' + self._prepared.summary)
            self.tabs.setCurrentIndex(1)
            self.status.setText('Draft ready for review. Apply adds one Undo step; 3D geometry is unchanged.')
            QTimer.singleShot(0, self._fit_preview)
        except (ValueError, TypeError) as exc:
            self._invalidate_draft()
            self._append_output('\n\nThe response could not form a valid circuit draft. Try a more specific request.')
            self.status.setText('Draft not applied: ' + str(exc))

    def _remember_exchange(self, answer):
        self._history.extend([{'role': 'user', 'content': self._request_question}, {'role': 'assistant', 'content': answer[:MAX_QUESTION_CHARS]}])
        while len(self._history) > 12 or sum(len(message['content']) for message in self._history) > MAX_HISTORY_CHARS:
            del self._history[:2]

    def _on_failed(self, request_id, error):
        if request_id != self._request_id or self._permanent_shutdown:
            return
        self._flush_stream()
        self._finish_request()
        self.status.setText(error)
        if self._request_kind != 'test':
            self._append_output('\n\nRequest did not complete. No circuit changes were applied.')

    def _on_cancelled(self, request_id):
        if request_id != self._request_id or self._permanent_shutdown:
            return
        self._flush_stream()
        self._finish_request()
        self.status.setText('Request stopped. No circuit changes were applied.')

    def stop_request(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status.setText('Stopping request…')
            self.stop_button.setEnabled(False)

    def _show_preview(self, document):
        if self._preview_owner is None:
            from .circuit_widget import CircuitWidget
            self._preview_owner = CircuitWidget(self, library=self.library)
            self._preview_owner.hide()
            self.preview.setScene(self._preview_owner.scene)
        self._preview_owner.set_document(document)
        self._preview_owner.mode = 'preview'
        for item in self._preview_owner._component_items.values():
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._fit_preview()

    def _fit_preview(self):
        if self.preview.scene() is not None:
            bounds = self.preview.scene().itemsBoundingRect().adjusted(-12, -12, 12, 12)
            self.preview.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)

    def _invalidate_draft(self):
        self._prepared = None
        self.apply_button.setEnabled(False)
        self.review_text.clear()
        if self._preview_owner is not None:
            from .circuit import CircuitDocument
            self._preview_owner.set_document(CircuitDocument())
            self._preview_owner.mode = 'preview'

    def apply_draft(self):
        if self.busy or self._prepared is None:
            return
        prepared = self._prepared
        self.apply_button.setEnabled(False)
        try:
            if ai_design.project_fingerprint(self.get_project()) != prepared.base_fingerprint:
                self.status.setText('The design changed after this draft was requested. Send a fresh request before applying changes.')
                self._prepared = None
                return
            applied = self.apply_prepared(prepared)
        except (ValueError, TypeError) as exc:
            self.status.setText('Draft not applied: ' + str(exc))
            self._prepared = None
            return
        self._prepared = None
        self.status.setText('Circuit changes applied. Use Undo in the main window to restore the previous circuit.' if applied else 'The draft could not be applied. Send a fresh request to use the current design.')

    def clear_conversation(self):
        if self.busy:
            return
        self._history.clear()
        self.output.clear()
        self._invalidate_draft()
        self._request_snapshot = self._request_context = None
        self.status.setText('Conversation cleared. Your project is unchanged.')

    def _abandon_request(self):
        if self._cancel is not None:
            self._cancel.set()
        self._stream_timer.stop()
        self._delta_buffer.clear()
        self._request_id = None
        self._thread = None
        self._cancel = None
        self._set_busy(False)
        if self._prepared is not None:
            self.apply_button.setEnabled(bool(self._prepared.changes))

    def shutdown(self):
        """Cancel without blocking application shutdown or waiting for a socket."""
        self._permanent_shutdown = True
        self._abandon_request()
        if self._preview_owner is not None:
            self.preview.setScene(None)
            self._preview_owner.scene.clear()
            self._preview_owner.close()
            self._preview_owner.deleteLater()
            self._preview_owner = None

    def reject(self):
        self._abandon_request()
        super().reject()

    def closeEvent(self, event):
        self._abandon_request()
        super().closeEvent(event)
