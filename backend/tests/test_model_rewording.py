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
    body = ask('kindly enumerate those users by nation pls', 'How many users by country')
    # "country" was not in the question, so it is offered rather than assumed.
    assert body['status'] == 'clarification_required' and body['suggestions'][0] == 'How many users by country'
    # "kindly" may be dropped harmlessly, but only a person can tell it from "left-handed".
    assert ask('how many left-handed users', 'How many users are there')['suggestions'][0] == 'How many users are there'
    # Once reworded by the model, now read directly; the answer is the same.
    body = ask('of all our users, tell me please how many there are from US', 'How many users from US')
    assert list(body['rows'][0].values()) == [1]
    question = 'US, that is where how many users are from'
    body = ask(question, 'How many users from US')
    assert list(body['rows'][0].values()) == [1] and body['question'] == question
    assert body['interpretations'][0] == {'phrase': question, 'meaning': 'How many users from US', 'source': 'model'}


@pytest.mark.parametrize('question,draft', [
    ('kindly enumerate those mobile users pls', 'How many users are there'),            # Dropped a value.
    ('kindly enumerate those users not on mobile pls', 'How many mobile users are there'),  # Dropped "not".
    ('kindly enumerate those users in 2026 pls', 'How many users are there'),
    ('kindly enumerate those users last month pls', 'How many users are there'),
    ('kindly enumerate those three users pls', 'How many users are there'),
    ('kindly enumerate the 2 countries with the lowest users', 'Top 2 country by users'),  # A real model did this.
    ('kindly enumerate the average users', 'Total users by country'),
    ('kindly enumerate those users pls', 'How many users in March 2026'),                  # An invented date.
    ('kindly enumerate those users pls', 'DROP TABLE users'),
    ('kindly enumerate those users pls', 'SELECT * FROM users'),
])
def test_a_rewording_that_loses_something_is_discarded(ask, question, draft):
    body = ask(question, draft)
    assert body['status'] == 'clarification_required' and draft not in body['suggestions']


def test_starters_all_answer(client):
    questions = client.get('/api/questions/starters').json()['questions']
    assert questions
    assert all('rows' in client.post('/api/query', json={'question': q}).json() for q in questions)
