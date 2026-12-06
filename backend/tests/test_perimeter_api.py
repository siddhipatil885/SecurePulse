"""Perimeter policies retain tenant boundaries and existing camera rules."""
from datetime import datetime, timezone

import jwt
import pytest
from sqlalchemy import select

from app.domain.events import DetectionEvent
from app.integrations.local_security_engine import LocalSecurityEngine
from app.models import Assignment, AuditRecord, Zone
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor
from app.services.person_tracker import PersonTracker
from tests.test_dashboard import ROOT, SECRET, login, site


PATH = ROOT + '/properties/1/cameras/1/perimeter-zones'


def policy(external_id='entrance', **values):
    return {'external_id': external_id, 'name': 'Entrance',
            'polygon': [{'x': x, 'y': y} for x, y in [(0.5, 0.4), (0.9, 0.4), (0.9, 0.95), (0.5, 0.95)]],
            **values}


async def test_cookie_policy_round_trip_does_not_modify_other_camera_rules(site):
    client, factory, _ = site
    async with factory() as session:
        session.add(Zone(camera_id=1, external_id='legacy', name='Legacy zone', kind='restricted', coordinates=[]))
        await session.commit()
    await login(client)
    saved = await client.put(PATH, json={'zones': [policy()]})
    assert saved.status_code == 200, saved.text
    first_id = saved.json()['zones'][0]['id']
    changed = await client.put(PATH, json={'zones': [policy(sensitivity=5)]})
    assert changed.json()['zones'][0]['id'] == first_id
    assert (await client.get(PATH)).json()['zones'][0]['sensitivity'] == 5
    assert (await client.get(ROOT + '/properties/2/cameras/2/perimeter-zones')).json()['zones'] == []
    assert (await client.put(PATH, json={'zones': []})).json()['zones'] == []
    async with factory() as session:
        rows = (await session.scalars(select(Zone))).all()
        assert [row.external_id for row in rows] == ['legacy']
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.action == 'PERIMETER_POLICY_REPLACED'))).all()
        assert len(audits) == 3 and all(row.property_id == 1 for row in audits)


async def test_policy_editor_requires_membership_write_access_and_browser_header(site):
    client, _, _ = site
    assert (await client.get(PATH)).status_code == 401
    await login(client, 'reader@example.test')
    assert (await client.get(PATH)).status_code == 403
    assert (await client.put(PATH, json={'zones': [policy()]})).status_code == 403
    await login(client)
    assert (await client.get(ROOT + '/properties/3/cameras/3/perimeter-zones')).status_code == 403
    assert (await client.get(ROOT + '/properties/1/cameras/2/perimeter-zones')).status_code == 404
    assert (await client.put(PATH, json={'zones': []}, headers={'Origin': 'https://foreign.example'})).status_code == 403
    del client.headers['X-Dashboard-Request']
    assert (await client.put(PATH, json={'zones': []})).status_code == 403


async def test_bearer_policy_api_retains_scope_and_camera_isolation(site):
    client, _, _ = site
    path = '/api/v1/cameras/1/perimeter-zones'
    def headers(scope):
        token = jwt.encode({'sub': 'test:perimeter', 'property_ids': [1], 'scope': scope,
                            'exp': datetime(2030, 1, 1, tzinfo=timezone.utc)}, SECRET, algorithm='HS256')
        return {'Authorization': 'Bearer ' + token}
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=headers('read'))).status_code == 200
    assert (await client.put(path, json={'zones': [policy()]}, headers=headers('read'))).status_code == 403
    assert (await client.put(path, json={'zones': [policy()]}, headers=headers('write'))).status_code == 200
    assert (await client.get('/api/v1/cameras/2/perimeter-zones', headers=headers('read'))).status_code == 404


@pytest.mark.parametrize('zones', [
    [policy(), policy()],
    [policy(polygon=[{'x': 0, 'y': 0}, {'x': 1, 'y': 1}, {'x': 0, 'y': 1}, {'x': 1, 'y': 0}])],
    [policy(timezone='Not/A_Zone')],
    [policy(minimum_confidence=1.1)],
])
async def test_invalid_policy_cannot_replace_the_saved_policy(site, zones):
    client, _, _ = site
    await login(client)
    assert (await client.put(PATH, json={'zones': [policy()]})).status_code == 200
    assert (await client.put(PATH, json={'zones': zones})).status_code == 422
    assert len((await client.get(PATH)).json()['zones']) == 1


async def test_conflicting_legacy_zone_id_returns_conflict_without_deleting_data(site):
    client, factory, _ = site
    async with factory() as session:
        session.add(Zone(camera_id=1, external_id='entrance', name='Existing rule', kind='restricted', coordinates=[]))
        await session.commit()
    await login(client)
    response = await client.put(PATH, json={'zones': [policy()]})
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'ZONE_ID_CONFLICT'
    async with factory() as session:
        assert (await session.scalar(select(Zone))).name == 'Existing rule'


async def test_saved_policy_classifies_real_ingestion_without_automatic_dispatch(site):
    client, factory, _ = site
    await login(client)
    assert (await client.put(PATH, json={'zones': [policy()]})).status_code == 200
    detection = DetectionEvent(source='frigate', source_event_id='perimeter-person-1', camera='camera1',
        object_type='person', confidence=0.8, timestamp=datetime.now(timezone.utc),
        metadata={'lifecycle': 'new', 'bounding_box': [620, 275, 720, 375], 'frame_width': 1000, 'frame_height': 500})
    async with factory() as session:
        processor = EventProcessor(session, CameraRepository(session), EventRepository(session),
            security_engine=LocalSecurityEngine(), person_tracker=PersonTracker(), security_engine_supports_tracking=True)
        result = await processor.process(detection)
        assert result.event.event_type == 'ZONE_ENTRY'
        assert result.event.severity == 'HIGH'
        assert (await session.scalars(select(Assignment))).all() == []
