from uuid import uuid4

from app.sandbox.groq import GroqPlanner
from app.sandbox_main import PREFIX
from tests.test_mobile_sandbox import drain, events, login, new_task, path, scope
from tests.test_sandbox_ai_admin import ADMIN, MODEL, admin_login, offered, setup_demo


def test_config_uses_backend_dotenv_and_respects_offline(tmp_path, monkeypatch):
    dotenv = tmp_path / '.env'
    dotenv.write_text('GROQ_API_KEY=synthetic-key\nAI_PROVIDER=groq\nAI_MODEL=openai/gpt-oss-20b\n')
    monkeypatch.setattr('app.sandbox.groq.CONFIG_PATH', dotenv)
    for variable in ('GROQ_API_KEY', 'AI_PROVIDER', 'AI_MODEL', 'AWAAZ_SANDBOX_OFFLINE'):
        monkeypatch.delenv(variable, raising=False)
    assert GroqPlanner.configured().model == MODEL
    monkeypatch.setenv('AI_PROVIDER', 'local')
    assert GroqPlanner.configured() is None
    monkeypatch.setenv('AI_PROVIDER', 'groq')
    monkeypatch.setenv('AWAAZ_SANDBOX_OFFLINE', '1')
    assert GroqPlanner.configured() is None


def test_master_delegates_to_owned_specialists_once(setup_demo):
    def decide(body):
        if offered(body) == ['route_goal']:
            return 'route_goal', {'agent': 'payment', 'objective': 'review', 'amount_paise': 200000,
                                  'additional_goals': [{'agent': 'travel', 'objective': 'book',
                                      'route': 'pune_mumbai', 'relative_date': 'tomorrow', 'budget_paise': 80000}]}
        return offered(body)[0], {}

    api, runner, requests = setup_demo(decide)
    auth, other = login(api), login(api, 'consumer2')
    for agent, permission in (('payment', 'transaction.read'), ('travel', 'travel.read'), ('travel', 'travel.book')):
        assert scope(api, auth, agent, permission).status_code == 200
    goal = {'text': 'Check my debit of 2000 and book a Pune to Mumbai bus tomorrow for under 800',
            'request_key': uuid4().hex}
    response = api.post(f'{PREFIX}/tasks', headers=auth, json=goal)
    assert response.status_code == 201
    master = response.json()
    assert master['agent'] == 'master'
    assert api.post(f'{PREFIX}/tasks', headers=auth, json=goal).json()['children'] == master['children']
    assert len(requests) == 1
    control = path(master['id']) + '/control'
    assert api.post(control, headers=other, json={'action': 'pause'}).status_code == 404
    paused = api.post(control, headers=auth, json={'action': 'pause'}).json()
    assert all(child['state'] == 'paused' for child in paused['children'])
    assert not runner.tick()
    resumed = api.post(control, headers=auth, json={'action': 'resume'}).json()
    assert all(child['state'] == 'queued' for child in resumed['children'])
    drain(runner)
    updated = api.get(path(master['id']), headers=auth).json()
    assert {child['agent']: child['state'] for child in updated['children']} == {
        'payment': 'verified', 'travel': 'awaiting_approval',
    }
    for child in updated['children']:
        assert api.get(path(child['id']), headers=other).status_code == 404
    assert api.get(path(master['id']), headers=other).status_code == 404
    assert all('book_travel' not in offered(body) for body in requests)
    overview = api.get(ADMIN, headers=admin_login(api)).json()
    assert next(row['state'] for row in overview['tasks'] if row['id'] == master['id']) == 'awaiting_approval'


def test_master_rejects_mixed_role_delegation_before_creating_children(setup_demo):
    def decide(_):
        return 'route_goal', {'agent': 'payment', 'objective': 'review', 'amount_paise': 200000,
                              'additional_goals': [{'agent': 'merchant', 'objective': 'resolve'}]}

    api, runner, requests = setup_demo(decide)
    auth = login(api)
    result = api.post(f'{PREFIX}/tasks', headers=auth, json={
        'text': 'Review ₹2,000 and reconcile merchant settlements', 'request_key': uuid4().hex,
    }).json()
    drain(runner)
    assert result['state'] == 'needs_input'
    assert not result.get('children')
    assert len(requests) == 1


def test_offline_review_does_not_open_case_or_request_booking(setup_demo):
    api, runner, _ = setup_demo()
    auth = login(api)
    for agent, permission in (('payment', 'transaction.read'), ('travel', 'travel.read'), ('support', 'case.write')):
        assert scope(api, auth, agent, permission).is_success
    payment = new_task(api, auth, 'Check my ₹2,000 failed payment without filing a dispute')
    travel = new_task(api, auth, 'Compare Pune to Mumbai bus fares tomorrow under ₹800')
    drain(runner)
    assert 'case' not in api.get(path(payment), headers=auth).json()['result']
    travel_view = api.get(path(travel), headers=auth).json()
    assert travel_view['state'] == 'verified' and travel_view['quote'] is None


def test_revocation_before_next_step_stops_cloud_observations(setup_demo):
    def decide(body):
        if offered(body) == ['route_goal']:
            return 'route_goal', {'agent': 'payment', 'objective': 'resolve', 'amount_paise': 200000}
        return offered(body)[0], {}

    api, runner, requests = setup_demo(decide)
    auth = login(api)
    assert scope(api, auth, 'payment', 'transaction.read').is_success
    task = new_task(api, auth, 'Resolve my ₹2,000 failed payment')
    assert runner.tick()
    assert runner.tick()
    assert runner.tick()
    assert len(requests) == 2
    assert scope(api, auth, 'payment', 'transaction.read', False).is_success
    drain(runner)
    assert api.get(path(task), headers=auth).json()['state'] == 'blocked'
    assert len(requests) == 2
    assert any(event['data'].get('decision') == 'deny' for event in events(api, auth, task))
