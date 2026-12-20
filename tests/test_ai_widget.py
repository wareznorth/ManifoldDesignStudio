"""Optional AI UI: explicit sends, worker lifetime, and reviewed draft edits."""
import copy
import json
import os
import threading
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsItem

from manifold_studio import ai_connection, ai_design, ai_widget, model
from manifold_studio.symbol_library import SymbolLibrary


class MemoryStore:
    def __init__(self):
        self.config = ai_connection.AIConfig()
        self.keys = {}
        self.saved = []

    def load(self):
        return copy.deepcopy(self.config)

    def save(self, config):
        self.config = copy.deepcopy(config)
        self.saved.append(copy.deepcopy(config))

    def get_key(self, config):
        return self.keys.get((config.provider, config.base_url), '')

    def has_saved_key(self, config):
        return (config.provider, config.base_url) in self.keys

    def save_key(self, config, key):
        self.keys[(config.provider, config.base_url)] = key

    def forget_key(self, config):
        self.keys.pop((config.provider, config.base_url), None)


@pytest.fixture(scope='session')
def ai_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def assistant(ai_app, monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(ai_connection, 'AISettingsStore', lambda: store)
    calls = []
    def no_network(*args, **kwargs):
        calls.append((args, kwargs))
        return 'A test response.'
    monkeypatch.setattr(ai_connection, 'stream_response', no_network)
    project = model.new_project()
    applied = []
    def apply(prepared):
        applied.append(prepared)
        project.circuit = copy.deepcopy(prepared.document)
        return True
    dialog = ai_widget.AIAssistantDialog(lambda: project, SymbolLibrary(), apply)
    dialog.show()
    ai_app.processEvents()
    yield dialog, project, store, calls, applied
    dialog.shutdown()
    dialog.close()
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    ai_app.processEvents()


def wait_done(dialog, app, timeout=4):
    end = time.monotonic() + timeout
    while dialog.busy and time.monotonic() < end:
        QTest.qWait(10)
        app.processEvents()
    assert not dialog.busy, dialog.status.text()
    app.processEvents()


def draft_text():
    return json.dumps({'summary': 'Add a pump and tank with a named suction line.', 'operations': [
        {'op': 'add_component', 'symbol_id': 'basic:pump-fixed', 'tag': 'P1', 'x': -30, 'y': 20, 'rotation': 0},
        {'op': 'add_component', 'symbol_id': 'basic:reservoir', 'tag': 'T1', 'x': 40, 'y': -30, 'rotation': 0},
        {'op': 'connect', 'from_tag': 'P1', 'from_port': 'S', 'to_tag': 'T1', 'to_port': 'T', 'line_name': 'TANK'},
    ]})


def request_draft(dialog, monkeypatch, app, response=None):
    monkeypatch.setattr(ai_connection, 'stream_response', lambda *args, **kwargs: response if response is not None else draft_text())
    dialog.mode.setCurrentIndex(1)
    dialog.prompt_input.setPlainText('Add a pump and tank.')
    dialog.send()
    wait_done(dialog, app)


def test_opening_settings_and_quick_prompt_never_sends(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    assert not calls and not applied and not dialog.busy
    dialog._starter('Explain this circuit.', False)
    assert dialog.prompt_input.toPlainText() == 'Explain this circuit.'
    assert not calls
    dialog.api_key_input.setText('session-secret')
    dialog.save_connection()
    assert not calls and store.saved and not store.keys
    assert 'session-secret' not in dialog.output.toPlainText()


def test_connection_test_omits_design_and_runs_off_gui_thread(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    main_thread = threading.get_ident()
    captured = []
    def transport(config, key, messages, **kwargs):
        captured.append((threading.get_ident(), messages, kwargs))
        return 'Connected'
    monkeypatch.setattr(ai_connection, 'stream_response', transport)
    dialog.test_connection()
    wait_done(dialog, ai_app)
    thread_id, messages, kwargs = captured[0]
    assert thread_id != main_thread
    assert messages == [{'role': 'user', 'content': 'Reply with the single word Connected.'}]
    assert not kwargs['json_mode']
    assert not applied and project == model.new_project()
    assert 'Connected' in dialog.status.text()


def test_ask_streams_plain_text_and_keeps_followup_history(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    captured = []
    def transport(config, key, messages, **kwargs):
        captured.append(messages)
        kwargs['on_delta']('<b>Pressure</b> ')
        kwargs['on_delta']('line explanation.')
        return '<b>Pressure</b> line explanation.'
    monkeypatch.setattr(ai_connection, 'stream_response', transport)
    dialog.prompt_input.setPlainText('Explain the design.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert '<b>Pressure</b> line explanation.' in dialog.output.toPlainText()
    assert len(dialog._history) == 2 and dialog._history[0]['content'] == 'Explain the design.'
    dialog.prompt_input.setPlainText('Explain that further.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert any(message['content'] == 'Explain the design.' for message in captured[1])
    assert not applied


def test_context_exclusion_does_not_read_project(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    def must_not_read():
        raise AssertionError('Context excluded')
    dialog.get_project = must_not_read
    dialog.include_context.setChecked(False)
    dialog.prompt_input.setPlainText('What does a relief valve do?')
    dialog.send()
    wait_done(dialog, ai_app)
    assert len(calls) == 1
    assert 'No circuit changes' not in dialog.status.text()
    dialog.mode.setCurrentIndex(1)
    assert not dialog.send_button.isEnabled()
    dialog.send()
    assert len(calls) == 1


def test_valid_draft_previews_without_mutation_and_applies_once(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    before = copy.deepcopy(project)
    request_draft(dialog, monkeypatch, ai_app)
    assert project == before and not applied
    assert dialog.apply_button.isEnabled() and dialog.tabs.currentIndex() == 1
    assert 'pump' in dialog.review_text.toPlainText().lower()
    assert len(dialog._preview_owner.document.components) == 2
    assert all(not (item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
               for item in dialog._preview_owner._component_items.values())
    QTest.keyClick(dialog.preview, Qt.Key.Key_Delete)
    assert len(dialog._preview_owner.document.components) == 2
    dialog.apply_draft()
    assert len(applied) == 1 and len(project.circuit.components) == 2
    assert len(project.circuit.wires) == 1 and not dialog.apply_button.isEnabled()
    dialog.apply_draft()
    assert len(applied) == 1


def test_changed_project_rejects_stale_review(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    request_draft(dialog, monkeypatch, ai_app)
    project.name = 'Edited while waiting'
    dialog.apply_draft()
    assert not applied and project.circuit is None
    assert 'design changed' in dialog.status.text().lower()
    assert not dialog.apply_button.isEnabled()


@pytest.mark.parametrize('response', [
    'I would add a pump.',
    json.dumps({'summary': 'Unsupported', 'operations': [{'op': 'run_python', 'code': 'bad'}]}),
    json.dumps({'summary': 'Invalid symbol', 'operations': [{'op': 'add_component', 'symbol_id': 'missing', 'tag': 'BAD', 'x': 0, 'y': 0, 'rotation': 0}]}),
])
def test_invalid_draft_is_never_applied(assistant, ai_app, monkeypatch, response):
    dialog, project, store, calls, applied = assistant
    before = copy.deepcopy(project)
    request_draft(dialog, monkeypatch, ai_app, response)
    assert not applied and project == before and not dialog.apply_button.isEnabled()
    assert 'not applied' in dialog.status.text().lower()


def test_empty_draft_explains_without_enabling_apply(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    request_draft(dialog, monkeypatch, ai_app, json.dumps({'summary': 'Which cylinder size do you want?', 'operations': []}))
    assert 'Which cylinder' in dialog.review_text.toPlainText()
    assert not dialog.apply_button.isEnabled() and not applied


def test_stop_discards_completion_even_when_transport_ignores_cancel(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    entered, finish = threading.Event(), threading.Event()
    def slow(*args, **kwargs):
        entered.set()
        finish.wait(2)
        return draft_text()
    monkeypatch.setattr(ai_connection, 'stream_response', slow)
    dialog.mode.setCurrentIndex(1)
    dialog.prompt_input.setPlainText('Add a circuit.')
    dialog.send()
    assert entered.wait(1) and dialog.busy
    dialog.stop_request()
    finish.set()
    wait_done(dialog, ai_app)
    assert not applied and project.circuit is None
    assert not dialog.apply_button.isEnabled() and 'stopped' in dialog.status.text().lower()


def test_close_is_nonblocking_and_ignores_late_callback(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    entered, finish = threading.Event(), threading.Event()
    def slow(*args, **kwargs):
        entered.set()
        finish.wait(2)
        return draft_text()
    monkeypatch.setattr(ai_connection, 'stream_response', slow)
    dialog.mode.setCurrentIndex(1)
    dialog.prompt_input.setPlainText('Add a circuit.')
    dialog.send()
    assert entered.wait(1)
    start = time.monotonic()
    dialog.reject()
    assert time.monotonic() - start < .5 and not dialog.busy
    finish.set()
    QTest.qWait(50)
    ai_app.processEvents()
    assert dialog._prepared is None and not applied


def test_endpoint_change_never_reuses_another_providers_key(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    dialog.api_key_input.setText('openai-session-secret')
    dialog.provider.setCurrentIndex(1)
    assert not dialog.api_key_input.text()
    dialog.model_input.setText('local-model')
    dialog.api_key_input.setText('local-session-secret')
    dialog.base_url.setText('https://other.example/v1')
    dialog._connection_changed()
    assert not dialog.api_key_input.text()
    dialog.provider.setCurrentIndex(0)
    assert dialog.api_key_input.text() == 'openai-session-secret'
    assert not calls


def test_destination_change_does_not_replay_previous_private_conversation(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    dialog.prompt_input.setPlainText('Explain this private design.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert dialog._history
    dialog.provider.setCurrentIndex(1)
    dialog.model_input.setText('local-model')
    assert not dialog._history and not dialog.output.toPlainText()
    dialog.include_context.setChecked(False)
    dialog.prompt_input.setPlainText('What does a pump do?')
    dialog.send()
    wait_done(dialog, ai_app)
    assert all('private design' not in message['content'] for message in calls[-1][0][2])


def test_saved_key_checkbox_and_forget_reflect_persistence(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    dialog.api_key_input.setText('remembered-secret')
    dialog.remember_key.setChecked(True)
    dialog.save_connection()
    assert store.keys[('openai', 'https://api.openai.com/v1')] == 'remembered-secret'
    dialog.provider.setCurrentIndex(1)
    dialog.provider.setCurrentIndex(0)
    assert dialog.remember_key.isChecked()
    dialog.forget_key()
    assert not store.keys and not dialog.api_key_input.text() and not calls


def test_clear_conversation_discards_unapplied_review(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    request_draft(dialog, monkeypatch, ai_app)
    assert dialog._history and dialog._prepared is not None
    dialog.clear_conversation()
    assert not dialog._history and dialog._prepared is None
    assert not dialog.output.toPlainText() and not dialog.apply_button.isEnabled()
    assert not applied


def test_long_answer_does_not_break_the_next_request(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    monkeypatch.setattr(ai_connection, 'stream_response', lambda *args, **kwargs: 'a' * 15_000)
    dialog.prompt_input.setPlainText('Explain.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert len(dialog._history[-1]['content']) == ai_widget.MAX_QUESTION_CHARS
    dialog.prompt_input.setPlainText('Continue.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert 'complete' in dialog.status.text().lower()


def test_connection_failure_is_inline_and_does_not_change_project(assistant, ai_app, monkeypatch):
    dialog, project, store, calls, applied = assistant
    before = copy.deepcopy(project)
    def failure(*args, **kwargs):
        raise ai_connection.AIConnectionError('The provider rejected the model. Check the selected model ID.')
    monkeypatch.setattr(ai_connection, 'stream_response', failure)
    dialog.prompt_input.setPlainText('Explain the circuit.')
    dialog.send()
    wait_done(dialog, ai_app)
    assert 'model ID' in dialog.status.text()
    assert project == before and not applied and not dialog._history
    assert dialog.send_button.isEnabled()


def test_malformed_url_can_be_edited_without_crashing(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    dialog.base_url.setText('http://[')
    dialog._connection_changed()
    assert 'check the provider URL' in dialog.destination.text()
    dialog.test_connection()
    assert not calls and not dialog.busy


def test_shutdown_prevents_further_requests(assistant, ai_app):
    dialog, project, store, calls, applied = assistant
    dialog.shutdown()
    dialog.prompt_input.setPlainText('Explain.')
    dialog.send()
    assert not calls and not dialog.busy
