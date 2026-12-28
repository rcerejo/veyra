"""The model may reword a question. It may not decide what was meant."""
import pytest

from app.ai.ollama import OllamaClient


@pytest.fixture
def ask(client, monkeypatch):
    async def available(self):
        return True

    async def never(self, *args):
        raise AssertionError('A declined question must not become model-written SQL')

    def run(question, *drafts):
        async def reword(self, asked, schema):
            assert 'users(' in schema
            return list(drafts)
        monkeypatch.setattr(OllamaClient, 'available', available)
        monkeypatch.setattr(OllamaClient, 'generate_sql', never)
        monkeypatch.setattr(OllamaClient, 'reword', reword)
        return client.post('/api/query', json={'question': question}).json()
    return run


def test_a_faithful_rewording_is_answered_and_shown(ask):
    body = ask('gimme a headcount of users by nation pls', 'How many users by country')
    # "country" was not in the question, so it is offered rather than assumed.
    assert body['status'] == 'clarification_required' and body['suggestions'][0] == 'How many users by country'
    body = ask('gimme a headcount of users pls', 'How many users are there')
    assert body['rows'] == [{'user_count': 2}] or list(body['rows'][0].values()) == [2]
    assert body['question'] == 'gimme a headcount of users pls'
    assert body['interpretations'][0] == {'phrase': 'gimme a headcount of users pls', 'meaning': 'How many users are there', 'source': 'model'}


@pytest.mark.parametrize('question,draft', [
    ('gimme a headcount of mobile users pls', 'How many users are there'),            # Dropped a value.
    ('gimme a headcount of users not on mobile pls', 'How many mobile users are there'),  # Dropped "not".
    ('gimme a headcount of users in 2026 pls', 'How many users are there'),
    ('gimme a headcount of users last month pls', 'How many users are there'),
    ('gimme a headcount of three users pls', 'How many users are there'),
    ('gimme a headcount of users pls', 'DROP TABLE users'),
    ('gimme a headcount of users pls', 'SELECT * FROM users'),
])
def test_a_rewording_that_loses_something_is_discarded(ask, question, draft):
    body = ask(question, draft)
    assert body['status'] == 'clarification_required' and draft not in body['suggestions']


def test_starters_all_answer(client):
    questions = client.get('/api/questions/starters').json()['questions']
    assert questions
    assert all('rows' in client.post('/api/query', json={'question': q}).json() for q in questions)
