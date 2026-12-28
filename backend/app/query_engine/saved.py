"""Questions kept for one database. They are asked again each time, never stored as answers."""
import json
import os
import tempfile
from pathlib import Path
from threading import Lock
import uuid

from app.query_engine.context import ContextError, ContextStore

_lock = Lock()
MAX_SAVED = 50


class SavedQuestions:
    def __init__(self, default_path, database):
        file, self.name = ContextStore(default_path)._file(database)
        if file is None:
            raise ContextError('Questions can only be saved for databases inside the workspace folder.')
        self.file = file.with_suffix('.saved.json')

    def list(self):
        if not self.file.is_file():
            return []
        try:
            items = json.loads(self.file.read_text(encoding='utf-8'))
            return [{'id': str(i['id']), 'title': str(i['title']), 'question': str(i['question'])} for i in items]
        except (ValueError, KeyError, TypeError):
            raise ContextError(f'The saved questions for {self.name} cannot be read. Repair or remove {self.file.name} in the .veyra-context folder.') from None

    def add(self, question, title=None):
        with _lock:
            items = self.list()
            if len(items) >= MAX_SAVED:
                raise ContextError(f'You can save {MAX_SAVED} questions for each database. Remove one first.')
            if any(i['question'].casefold() == question.casefold() for i in items):
                raise ContextError('This question is already saved.')
            self._write([*items, {'id': uuid.uuid4().hex, 'title': title or question, 'question': question}])
        return self.list()

    def remove(self, key):
        with _lock:
            self._write([i for i in self.list() if i['id'] != key])
        return self.list()

    def _write(self, items):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.saving-', dir=self.file.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(items, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.file)
        finally:
            Path(temporary).unlink(missing_ok=True)
