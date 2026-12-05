import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.marshal import router
from app.api.marshal_onboarding import router as onboarding_router
from app.api.dispatch import router as dispatch_router
from app.core.dependencies import get_session
from app.core.exceptions import register_exception_handlers
from app.core.reporter_auth import get_reporter
from app.models import Assignment, AssignmentEvent, MarshalProfile, PropertyMembership, User
from app.services.dispatch_service import DispatchService
from tests.test_dispatch import factory


async def make_client(factory, user_id):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix='/api/v1')
    app.include_router(onboarding_router, prefix='/api/v1')
    app.include_router(dispatch_router, prefix='/api/v1')
    async def session_dependency():
        async with factory() as session:
            yield session
    async def user_dependency():
        async with factory() as session:
            return await session.get(User, user_id)
    app.dependency_overrides[get_session] = session_dependency
    app.dependency_overrides[get_reporter] = user_dependency
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


async def offer(factory):
    async with factory() as session:
        item = await DispatchService(session).create_offer(incident_id=1,
            property_id=1, marshal_profile_id=1, expires_in_seconds=60,
            idempotency_key='marshal-workspace-test', actor_subject='dispatcher:1')
        await session.commit()
        return item.id


@pytest.mark.asyncio
async def test_workspace_and_assignment_isolation(factory):
    assignment_id = await offer(factory)
    async with await make_client(factory, 1) as client:
        assert (await client.get('/api/v1/marshal/workspace')).json()['on_duty'] is True
        items = (await client.get('/api/v1/marshal/assignments')).json()['items']
        assert [item['id'] for item in items] == [assignment_id]
        assert items[0]['incident_type'] == 'INTRUSION'
        assert (await client.get(f'/api/v1/marshal/assignments/{assignment_id}')).status_code == 200
    async with await make_client(factory, 2) as client:
        assert (await client.get('/api/v1/marshal/assignments')).json()['items'] == []
        assert (await client.get(f'/api/v1/marshal/assignments/{assignment_id}')).status_code == 404
        assert (await client.post(f'/api/v1/marshal/assignments/{assignment_id}/notes', json={'text': 'Other marshal', 'expected_version': 1})).status_code == 404


@pytest.mark.asyncio
async def test_revoked_or_non_marshal_membership_blocks_workspace(factory):
    async with factory() as session:
        membership = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == 1))
        membership.role = 'owner'
        await session.commit()
    async with await make_client(factory, 1) as client:
        assert (await client.get('/api/v1/marshal/workspace')).status_code == 403
        assert (await client.get('/api/v1/marshal/assignments')).status_code == 403
    async with factory() as session:
        membership = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == 1))
        membership.role = 'marshal'
        membership.active = False
        await session.commit()
    async with await make_client(factory, 1) as client:
        assert (await client.get('/api/v1/marshal/workspace')).status_code == 403


@pytest.mark.asyncio
async def test_progress_notes_conflicts_and_history(factory):
    assignment_id = await offer(factory)
    async with await make_client(factory, 1) as client:
        path = f'/api/v1/marshal/assignments/{assignment_id}'
        assert (await client.post(path + '/notes', json={'text': 'Before accepting', 'expected_version': 1})).status_code == 409
        version = 1
        for action, status in [('accept', None), ('progress', 'EN_ROUTE'), ('progress', 'ON_SCENE')]:
            response = await client.post(f'/api/v1/dispatch/offers/{assignment_id}/{action}', json={'expected_version': version, **({'status': status} if status else {})})
            assert response.status_code == 200, response.text
            version = response.json()['version']
        assert (await client.post(path + '/notes', json={'text': '  ', 'expected_version': version})).status_code == 422
        assert (await client.post(path + '/notes', json={'text': 'Stale', 'expected_version': 1})).status_code == 409
        assert (await client.post(path + '/notes', json={'text': 'Investigated entrance. No ongoing threat.', 'expected_version': version})).status_code == 201
        detail = (await client.get(path)).json()
        assert detail['timeline'][-1]['note'] == 'Investigated entrance. No ongoing threat.'
        for status in ('INVESTIGATING', 'PENDING_REVIEW'):
            response = await client.post(f'/api/v1/dispatch/offers/{assignment_id}/progress', json={
                'expected_version': version, 'status': status,
                **({'review_summary': 'Investigated entrance. No ongoing threat.'} if status == 'PENDING_REVIEW' else {})})
            assert response.status_code == 200, response.text
            version = response.json()['version']
        assert (await client.get('/api/v1/marshal/assignments')).json()['items'][0]['status'] == 'PENDING_REVIEW'
        async with factory() as session, session.begin():
            session.add(User(id=3, subject='owner:3', active=True))
            await session.flush()
            session.add(PropertyMembership(user_id=3, property_id=1, role='owner', active=True))
        async with await make_client(factory, 3) as owner:
            review = await owner.post(f'/api/v1/dispatch/offers/{assignment_id}/review?property_id=1', json={
                'expected_version': version, 'approved': True, 'reason': 'Reviewed investigation and evidence'})
            assert review.status_code == 200, review.text
        assert (await client.get('/api/v1/marshal/assignments')).json()['items'] == []
        assert (await client.get('/api/v1/marshal/assignments?history=true')).json()['items'][0]['status'] == 'COMPLETED'
        assert (await client.post(path + '/notes', json={'text': 'After completion', 'expected_version': version + 1})).status_code == 409


@pytest.mark.asyncio
async def test_note_idempotency_retry_conflict_and_user_scoping(factory, tmp_path):
    import asyncio
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.database.base import Base
    from app.models import AssignmentEvent, MarshalProfile, Property

    assignment_id = await offer(factory)
    async with await make_client(factory, 1) as client:
        path = f'/api/v1/marshal/assignments/{assignment_id}'
        accept = await client.post(f'/api/v1/dispatch/offers/{assignment_id}/accept', json={'expected_version': 1})
        assert accept.status_code == 200
        version = accept.json()['version']

        # 1. Submit queued note with client_request_id X
        first = await client.post(
            path + '/notes',
            json={'text': 'Door lock intact.', 'expected_version': version, 'client_request_id': 'note-req-x-001'},
        )
        assert first.status_code == 201, first.text
        first_data = first.json()
        assert first_data['saved'] is True
        assert first_data['deduplicated'] is False

        # 2. Lost-response retry with same client_request_id X and same payload -> deduplicated, only 1 row
        retry = await client.post(
            path + '/notes',
            json={'text': 'Door lock intact.', 'expected_version': version, 'client_request_id': 'note-req-x-001'},
        )
        assert retry.status_code == 201, retry.text
        retry_data = retry.json()
        assert retry_data['id'] == first_data['id']
        assert retry_data['deduplicated'] is True

        # 3. Same ID with conflicting payload -> 409 Conflict
        conflict = await client.post(
            path + '/notes',
            json={'text': 'Different note text.', 'expected_version': version, 'client_request_id': 'note-req-x-001'},
        )
        assert conflict.status_code == 409

        # 4. Different ID creates a distinct note
        second = await client.post(
            path + '/notes',
            json={'text': 'Second observation.', 'expected_version': version, 'client_request_id': 'note-req-y-002'},
        )
        assert second.status_code == 201
        assert second.json()['id'] != first_data['id']

        async with factory() as session:
            count = await session.scalar(
                select(func.count(AssignmentEvent.id)).where(
                    AssignmentEvent.assignment_id == assignment_id,
                    AssignmentEvent.client_request_id.is_not(None),
                )
            )
            assert count == 2

        # 5. Different user cannot collide with user 1's client_request_id
        from app.models import Camera, SecurityEvent
        async with factory() as session, session.begin():
            session.add(User(id=4, subject='marshal:4', active=True))
            await session.flush()
            session.add(PropertyMembership(user_id=4, property_id=1, role='marshal', active=True))
            session.add(MarshalProfile(id=4, user_id=4, property_id=1, active=True, verification_status='APPROVED'))
            session.add(
                SecurityEvent(
                    id=2,
                    property_id=1,
                    camera_id=1,
                    event_type='INTRUSION',
                    object_type='person',
                    confidence=0.9,
                    timestamp=datetime.now(timezone.utc),
                    severity='HIGH',
                    status='OPEN',
                    event_metadata={},
                )
            )
            await session.flush()
            a2 = Assignment(
                property_id=1,
                security_event_id=2,
                marshal_profile_id=4,
                status='ACCEPTED',
                version=1,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                idempotency_key='marshal-4-note-test',
            )
            session.add(a2)
            await session.flush()
            assignment2_id = a2.id
        async with await make_client(factory, 4) as client4:
            u4_note = await client4.post(
                f'/api/v1/marshal/assignments/{assignment2_id}/notes',
                json={'text': 'User 4 note.', 'expected_version': 1, 'client_request_id': 'note-req-x-001'},
            )
            assert u4_note.status_code == 201, u4_note.text
            assert u4_note.json()['deduplicated'] is False

    # 6. Concurrent duplicate submissions across separate DB connections -> only 1 row created
    conc_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'conc_notes.db'}")
    async with conc_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    conc_factory = async_sessionmaker(conc_engine, expire_on_commit=False)
    async with conc_factory() as session, session.begin():
        session.add(Property(id=1, slug='p1', name='Prop 1', active=True))
        session.add(User(id=1, subject='marshal:1', active=True))
        await session.flush()
        session.add(Camera(id=1, property_id=1, name='Cam 1', frigate_camera_name='cam_1'))
        session.add(PropertyMembership(user_id=1, property_id=1, role='marshal', active=True))
        session.add(MarshalProfile(id=1, user_id=1, property_id=1, active=True, verification_status='APPROVED'))
        await session.flush()
        session.add(
            SecurityEvent(
                id=1,
                property_id=1,
                camera_id=1,
                event_type='INTRUSION',
                object_type='person',
                confidence=0.9,
                timestamp=datetime.now(timezone.utc),
                severity='HIGH',
                status='OPEN',
                event_metadata={},
            )
        )
        await session.flush()
        session.add(
            Assignment(
                id=1,
                property_id=1,
                security_event_id=1,
                marshal_profile_id=1,
                status='ACCEPTED',
                version=1,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                idempotency_key='conc-note-assign',
            )
        )
    async with await make_client(conc_factory, 1) as conc_client:
        c1, c2 = await asyncio.gather(
            conc_client.post(
                '/api/v1/marshal/assignments/1/notes',
                json={'text': 'Concurrent note.', 'expected_version': 1, 'client_request_id': 'note-req-conc-003'},
            ),
            conc_client.post(
                '/api/v1/marshal/assignments/1/notes',
                json={'text': 'Concurrent note.', 'expected_version': 1, 'client_request_id': 'note-req-conc-003'},
            ),
        )
        assert c1.status_code == 201 and c2.status_code == 201
        assert c1.json()['id'] == c2.json()['id']
        async with conc_factory() as session:
            conc_count = await session.scalar(
                select(func.count(AssignmentEvent.id)).where(
                    AssignmentEvent.assignment_id == 1,
                    AssignmentEvent.client_request_id == 'note-req-conc-003',
                )
            )
            assert conc_count == 1
    await conc_engine.dispose()
