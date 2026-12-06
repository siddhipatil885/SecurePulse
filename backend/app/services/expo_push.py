"""Opt-in Expo delivery with per-device tickets, receipts and bounded retries.

An accepted ticket is not delivery. SENT means Expo's receipt reports hand-off
to the platform provider; physical receipt/viewing still needs device acceptance.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import re
import logging

import httpx
from sqlalchemy import or_, select

from app.models import (Assignment, MarshalProfile, NotificationAttempt, NotificationOutbox,
    Property, PropertyMembership, ReporterIncident, SecurityEvent, User)
from app.models.operations import NotificationPreference, UserDeviceToken
from app.repositories.dispatch import OutboxRepository

TOKEN = re.compile(r'^(?:ExponentPushToken|ExpoPushToken)\[[A-Za-z0-9_-]+\]$')
logger = logging.getLogger(__name__)


class ExpoPushWorker:
    def __init__(self, factory, access_token='', transport=None):
        self.factory, self.access_token, self.transport = factory, access_token, transport

    async def api(self, action, body):
        headers = {'Accept': 'application/json'}
        if self.access_token:
            headers['Authorization'] = 'Bearer ' + self.access_token
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as client:
            response = await client.post('https://exp.host/--/api/v2/push/' + action, json=body, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or 'data' not in payload:
                raise ValueError('Invalid Expo response')
            return payload['data']

    async def recipients(self, session, row):
        payload = row.payload or {}
        dispatch = (row.kind.startswith(('ASSIGNMENT_', 'DISPATCH_'))
                    or (row.destination or '').endswith(':dispatchers'))
        category = 'DISPATCH_UPDATES' if dispatch else 'INCIDENT_UPDATES' if payload.get('reporter_incident_id') else 'SECURITY_ALERTS'
        if row.kind == 'PUSH_SELF_TEST' and payload.get('category') in ('SECURITY_ALERTS', 'INCIDENT_UPDATES', 'DISPATCH_UPDATES'):
            category = payload['category']
        candidates = set()
        destination = row.destination or ''
        if destination.startswith('marshal:'):
            try:
                profile = await session.scalar(select(MarshalProfile).join(
                    PropertyMembership, PropertyMembership.user_id == MarshalProfile.user_id
                ).join(Property, Property.id == PropertyMembership.property_id).where(
                    MarshalProfile.id == int(destination.split(':')[1]),
                    MarshalProfile.active.is_(True), PropertyMembership.property_id == row.property_id,
                    PropertyMembership.role == 'marshal', PropertyMembership.active.is_(True),
                    Property.active.is_(True)))
                if profile:
                    candidates.add(profile.user_id)
            except ValueError:
                pass
        elif destination.startswith('reporter:'):
            try:
                candidates.add(int(destination.split(':')[1]))
            except ValueError:
                pass
        else:
            roles = ('owner', 'dispatcher') if destination.endswith(':dispatchers') else ('owner', 'reporter', 'dispatcher')
            candidates.update((await session.scalars(select(PropertyMembership.user_id).where(
                PropertyMembership.property_id == row.property_id, PropertyMembership.role.in_(roles),
                PropertyMembership.active.is_(True)))).all())
        report_id = payload.get('reporter_incident_id')
        if report_id and not destination.startswith('marshal:'):
            report = await session.get(ReporterIncident, report_id)
            if report and report.property_id == row.property_id:
                candidates.add(report.reporter_user_id)
        # Every retry rechecks active membership, account, device and explicit opt-in.
        devices = (await session.scalars(select(UserDeviceToken).join(User).join(
            PropertyMembership, PropertyMembership.user_id == User.id).join(Property,
            Property.id == PropertyMembership.property_id).join(NotificationPreference,
            NotificationPreference.user_id == User.id).where(User.id.in_(candidates), User.active.is_(True),
            Property.id == row.property_id, Property.active.is_(True), PropertyMembership.active.is_(True),
            NotificationPreference.category == category, NotificationPreference.enabled.is_(True),
            UserDeviceToken.active.is_(True), UserDeviceToken.provider == 'expo').distinct())).all()
        return devices, category

    async def run_once(self, limit=25):
        async with self.factory() as session, session.begin():
            rows = await OutboxRepository(session).claim_batch('expo-push', datetime.now(timezone.utc), limit,
                exclude_destination_prefixes=('sms:', 'voice:', 'whatsapp:', 'emergency:', 'webhook:', 'email:'))
            ids = [row.id for row in rows]
        for row_id in ids:
            try:
                await self.deliver(row_id)
            except Exception:
                logger.exception('Expo work item failed', extra={'outbox_id': row_id})
        return len(ids)

    async def deliver(self, row_id):
        now = datetime.now(timezone.utc)
        async with self.factory() as session, session.begin():
            row = await session.scalar(select(NotificationOutbox).where(NotificationOutbox.id == row_id).with_for_update())
            if not row or row.status != 'PROCESSING':
                return
            is_assignment_offer = row.kind == 'ASSIGNMENT_OFFERED' and (row.destination or '').startswith('marshal:')
            offer_expiration = None
            if is_assignment_offer:
                assignment_id = (row.payload or {}).get('assignment_id')
                assignment = await session.get(Assignment, assignment_id) if assignment_id else None
                if (assignment and assignment.property_id == row.property_id and assignment.status == 'OFFERED'
                        and row.destination == f'marshal:{assignment.marshal_profile_id}'):
                    expires_at = assignment.expires_at
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=timezone.utc)
                    offer_expiration = int(expires_at.timestamp())
                if not offer_expiration or offer_expiration <= int(now.timestamp()):
                    row.status = 'SKIPPED'
                    return
            if row.kind == 'RESPONSE_SLA_BREACHED':
                payload = row.payload or {}
                if row.security_event_id is not None:
                    incident = await session.get(SecurityEvent, row.security_event_id)
                    still_open = incident is not None and incident.status == 'OPEN'
                else:
                    reporter_id = payload.get('reporter_incident_id')
                    report = await session.get(ReporterIncident, reporter_id) if isinstance(reporter_id, int) else None
                    still_open = report is not None and report.status in {'RECEIVED', 'OPEN'}
                if not still_open:
                    row.status = 'SKIPPED'
                    return
            devices, category = await self.recipients(session, row)
            destination = row.destination or ''
            if row.kind == 'INCIDENT_OPENED' and row.security_event_id:
                event = await session.get(SecurityEvent, row.security_event_id)
                if event and (event.event_type == 'DETECTION' or event.severity == 'INFO'):
                    row.status = 'SKIPPED'
                    return
            if not devices:
                row.status = 'SKIPPED'
                return
            previous = await session.scalar(select(NotificationAttempt).where(
                NotificationAttempt.outbox_id == row.id, NotificationAttempt.provider == 'expo')
                .order_by(NotificationAttempt.attempt_number.desc()).limit(1))
            state = deepcopy((previous.response_metadata or {}).get('devices', {})) if previous else {}
            device_map = {str(d.id): d for d in devices}
            languages = dict((await session.execute(select(User.id, User.preferred_language).where(
                User.id.in_({device.user_id for device in devices})))).all())
            state = {key: value for key, value in state.items() if key in device_map}
            for key, device in device_map.items():
                fingerprint = hashlib.sha256(device.push_token.encode()).hexdigest()
                if not TOKEN.fullmatch(device.push_token):
                    device.active = False
                    state[key] = {'status': 'disabled', 'fingerprint': fingerprint}
                elif state.get(key, {}).get('fingerprint') != fingerprint:
                    state[key] = {'status': 'retry', 'fingerprint': fingerprint}
            for value in state.values():
                if value.get('status') == 'ticket' and now.timestamp() - value.get('submitted_at', now.timestamp()) >= 86400:
                    value['status'] = 'permanent'
            tickets = {v['ticket']: key for key, v in state.items() if v.get('status') == 'ticket'}
            try:
                if tickets:
                    receipts = {}
                    ticket_ids = list(tickets)
                    for offset in range(0, len(ticket_ids), 1000):
                        batch = await self.api('getReceipts', {'ids': ticket_ids[offset:offset + 1000]})
                        if not isinstance(batch, dict):
                            raise ValueError('Invalid receipt response')
                        receipts.update(batch)
                    for ticket, key in tickets.items():
                        receipt = receipts.get(ticket)
                        if not receipt:
                            age = now.timestamp() - state[key].get('submitted_at', now.timestamp())
                            if age >= 86400:
                                state[key]['status'] = 'permanent'
                            continue
                        if receipt.get('status') == 'ok':
                            state[key]['status'] = 'sent'
                        else:
                            self.failed_device(device_map[key], state[key], receipt)
                pending = [key for key, value in state.items() if value['status'] == 'retry']
                attempts = previous.attempt_number if previous else 0
                if pending and attempts < 5:
                    payload = row.payload or {}
                    report_id = payload.get('reporter_incident_id')
                    event_id = row.security_event_id or payload.get('incident_id')
                    kind = 'reporter_incident' if report_id else 'camera_event' if event_id else 'home'
                    assignment_id = payload.get('assignment_id') if is_assignment_offer else None
                    notification_type = self.notification_type(row.kind, payload)
                    urgent = notification_type in {'emergency_sos', 'escalation', 'marshal_assignment'}
                    property_row = await session.get(Property, row.property_id)
                    property_name = property_row.name if property_row else 'your property'
                    incident = await session.get(ReporterIncident, report_id) if report_id else None
                    if incident and incident.incident_type == 'SOS':
                        urgent = True
                        notification_type = 'emergency_sos'
                    messages = []
                    for key in pending:
                        device = device_map[key]
                        title, body = self.copy_for(notification_type, property_name, assignment_id,
                            languages.get(device.user_id, 'en'))
                        messages.append({
                            'to': device.push_token,
                            'title': title,
                            'body': body,
                            'sound': 'assignment-alarm.wav' if is_assignment_offer else 'default',
                            'channelId': 'dispatch-alerts' if is_assignment_offer else 'emergency-alerts' if urgent else 'security-updates',
                            'priority': 'high' if urgent else 'default',
                            **({'expiration': offer_expiration, 'interruptionLevel': 'time-sensitive'}
                               if offer_expiration else {}),
                            'data': {'kind': kind, 'id': report_id or event_id, 'assignment_id': assignment_id,
                                     'property_id': row.property_id, 'user_id': device.user_id,
                                     'category': category, 'notification_type': notification_type,
                                     'notification_id': row.id, 'property_name': property_name,
                                     'route': (f'/marshal/assignments/{assignment_id}' if assignment_id else
                                               f'/incidents/{report_id}' if report_id else
                                               f'/alerts/{event_id}' if event_id else '/')},
                        })
                    for offset in range(0, len(messages), 100):
                        batch = messages[offset:offset + 100]
                        results = await self.api('send', batch)
                        if isinstance(results, dict) and len(batch) == 1:
                            results = [results]
                        if not isinstance(results, list) or len(results) != len(batch) or not all(isinstance(item, dict) for item in results):
                            raise ValueError('Invalid ticket response')
                        for key, result in zip(pending[offset:offset + 100], results):
                            if result.get('status') == 'ok' and isinstance(result.get('id'), str):
                                state[key].update(status='ticket', ticket=result['id'], submitted_at=now.timestamp())
                            else:
                                self.failed_device(device_map[key], state[key], result)
                    receipt = NotificationAttempt(outbox_id=row.id, attempt_number=attempts + 1,
                        provider='expo', status='ACCEPTED', attempted_at=now, response_metadata={'devices': state})
                    session.add(receipt)
                    previous = receipt
                elif pending:
                    for key in pending:
                        state[key]['status'] = 'permanent'
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                attempts = previous.attempt_number if previous else 0
                if attempts >= 5:
                    for value in state.values():
                        if value['status'] == 'retry':
                            value['status'] = 'permanent'
                else:
                    previous = NotificationAttempt(outbox_id=row.id, attempt_number=attempts + 1,
                        provider='expo', status='FAILED', error_code='EXPO_UNAVAILABLE', attempted_at=now,
                        response_metadata={'devices': state})
                    session.add(previous)
            if previous:
                previous.response_metadata = {'devices': state}
            statuses = {value['status'] for value in state.values()}
            if statuses & {'disabled', 'permanent'} and previous is None:
                errors = [value.get('error_code') for value in state.values() if value.get('status') in {'disabled', 'permanent'}]
                previous = NotificationAttempt(outbox_id=row.id, attempt_number=1, provider='expo',
                    status='FAILED', error_code=next((code for code in errors if code), 'INVALID_PUSH_TOKEN'),
                    attempted_at=now, response_metadata={'devices': state})
                session.add(previous)
            if statuses & {'ticket', 'retry'}:
                row.status = 'PENDING'
                row.available_at = now + timedelta(seconds=60 if 'ticket' in statuses else min(5 * 2 ** (previous.attempt_number if previous else 0), 300))
            elif 'permanent' in statuses:
                row.status = 'EXHAUSTED'
                if previous:
                    previous.status = 'FAILED'
                    previous.error_code = 'EXPO_DELIVERY_FAILED'
            elif 'sent' in statuses:
                row.status, row.sent_at = 'SENT', now
                if previous:
                    previous.status = 'DELIVERED'
            else:
                row.status = 'SKIPPED'
                if previous and statuses & {'disabled', 'permanent'}:
                    previous.status = 'FAILED'

    @staticmethod
    def failed_device(device, state, result):
        code = (result.get('details') or {}).get('error')
        state['error_code'] = code if code in ('DeviceNotRegistered', 'MessageTooBig', 'InvalidCredentials', 'MismatchSenderId', 'MessageRateExceeded') else 'EXPO_RETRYABLE_ERROR'
        if code == 'DeviceNotRegistered':
            device.active = False
            state['status'] = 'disabled'
        elif code in ('MessageTooBig', 'InvalidCredentials', 'MismatchSenderId'):
            state['status'] = 'permanent'
        else:
            state['status'] = 'retry'

    @staticmethod
    def notification_type(kind, payload):
        """Map existing outbox event names to stable, client-safe notification types."""
        if kind == 'SOS_RECEIVED':
            return 'emergency_sos'
        if kind == 'ASSIGNMENT_OFFERED':
            return 'marshal_assignment'
        if kind == 'DISPATCH_ESCALATION_REQUIRED' or kind.startswith('DISPATCH_NO_'):
            return 'escalation'
        if kind == 'ASSIGNMENT_ACCEPTED':
            return 'assignment_accepted'
        if kind in {'ASSIGNMENT_DECLINED', 'ASSIGNMENT_REJECTED'}:
            return 'assignment_rejected'
        if kind == 'ASSIGNMENT_EN_ROUTE':
            return 'marshal_en_route'
        if kind in {'ASSIGNMENT_ON_SCENE', 'ASSIGNMENT_ARRIVED'}:
            return 'marshal_arrived'
        if kind in {'REPORTER_EVIDENCE_SUBMITTED', 'MARSHAL_EVIDENCE_SUBMITTED'}:
            return 'evidence_submitted'
        if kind in {'SUPERVISOR_DECISION', 'ASSIGNMENT_PENDING_REVIEW', 'ASSIGNMENT_RETURNED'}:
            return 'supervisor_decision'
        if kind == 'CASE_STATUS_CHANGED' and str(payload.get('status', '')).upper() in {'CLOSED', 'RESOLVED', 'COMPLETED'}:
            return 'incident_closed'
        if kind in {'ASSIGNMENT_COMPLETED', 'INCIDENT_CLOSED'}:
            return 'incident_closed'
        if kind in {'CASE_STATUS_CHANGED', 'INCIDENT_UPDATED'}:
            return 'incident_update'
        if kind == 'PUSH_SELF_TEST':
            return 'push_test'
        return 'incident_update'

    @staticmethod
    def copy_for(notification_type, property_name, assignment_id, language='en'):
        """Keep lock-screen copy useful while omitting addresses, names and evidence."""
        english = {
            'emergency_sos': ('Emergency SOS received', f'An emergency was reported at {property_name}. Open SecurePulse for details.'),
            'marshal_assignment': ('New response assignment', f'Assignment #{assignment_id} at {property_name} needs your response.'),
            'assignment_accepted': ('Response accepted', f'A marshal accepted the response at {property_name}.'),
            'assignment_rejected': ('Response assignment updated', f'An assignment at {property_name} was declined or reassigned.'),
            'marshal_en_route': ('Marshal en route', f'A marshal is on the way to {property_name}.'),
            'marshal_arrived': ('Marshal arrived', f'A marshal has arrived at {property_name}.'),
            'evidence_submitted': ('Evidence submitted', f'New incident evidence is ready to review at {property_name}.'),
            'supervisor_decision': ('Supervisor decision', f'The response at {property_name} has a supervisor update.'),
            'incident_closed': ('Incident closed', f'The incident at {property_name} has been closed.'),
            'escalation': ('Emergency response needs attention', f'No responder is available for {property_name}; dispatch review is needed.'),
            'push_test': ('SecurePulse notification test', 'Push notifications are connected to this device.'),
            'incident_update': ('SecurePulse incident update', f'There is an update for {property_name}. Open SecurePulse to review it.'),
        }
        translations = {
            'hi': {
                'emergency_sos': ('आपातकालीन SOS प्राप्त हुआ', f'{property_name} पर आपातकाल की सूचना मिली है। विवरण देखने के लिए SecurePulse खोलें।'),
                'marshal_assignment': ('नया आपातकालीन असाइनमेंट', f'{property_name} पर असाइनमेंट #{assignment_id} के लिए प्रतिक्रिया दें।'),
                'assignment_accepted': ('प्रतिक्रिया स्वीकार की गई', f'{property_name} पर तैनात मार्शल ने प्रतिक्रिया स्वीकार की है।'),
                'assignment_rejected': ('प्रतिक्रिया असाइनमेंट बदला गया', f'{property_name} पर असाइनमेंट अस्वीकार किया गया या फिर से सौंपा गया है।'),
                'marshal_en_route': ('मार्शल रवाना हो गया है', f'मार्शल {property_name} की ओर जा रहा है।'),
                'marshal_arrived': ('मार्शल पहुँच गया है', f'मार्शल {property_name} पहुँच गया है।'),
                'evidence_submitted': ('साक्ष्य जमा किए गए', f'{property_name} की घटना के नए साक्ष्य समीक्षा के लिए उपलब्ध हैं।'),
                'supervisor_decision': ('पर्यवेक्षक का निर्णय', f'{property_name} की प्रतिक्रिया पर पर्यवेक्षक ने अपडेट दिया है।'),
                'incident_closed': ('घटना बंद की गई', f'{property_name} की घटना बंद कर दी गई है।'),
                'escalation': ('आपातकालीन प्रतिक्रिया पर ध्यान दें', f'{property_name} के लिए कोई मार्शल उपलब्ध नहीं है। डिस्पैच समीक्षा आवश्यक है।'),
                'push_test': ('SecurePulse सूचना जाँच', 'इस डिवाइस पर पुश सूचनाएँ जुड़ी हुई हैं।'),
                'incident_update': ('SecurePulse घटना अपडेट', f'{property_name} के लिए अपडेट है। देखने के लिए SecurePulse खोलें।'),
            },
            'mr': {
                'emergency_sos': ('आपत्कालीन SOS मिळाला', f'{property_name} येथे आपत्कालाची सूचना मिळाली. तपशील पाहण्यासाठी SecurePulse उघडा.'),
                'marshal_assignment': ('नवीन आपत्कालीन काम', f'{property_name} येथील काम #{assignment_id} साठी प्रतिसाद द्या.'),
                'assignment_accepted': ('प्रतिसाद स्वीकारला', f'{property_name} येथे मार्शलने प्रतिसाद स्वीकारला आहे.'),
                'assignment_rejected': ('प्रतिसादाचे काम बदलले', f'{property_name} येथील काम नाकारले किंवा दुसऱ्याला दिले आहे.'),
                'marshal_en_route': ('मार्शल निघाले आहेत', f'मार्शल {property_name} कडे येत आहेत.'),
                'marshal_arrived': ('मार्शल पोहोचले आहेत', f'मार्शल {property_name} येथे पोहोचले आहेत.'),
                'evidence_submitted': ('पुरावा सादर केला', f'{property_name} येथील घटनेचा नवीन पुरावा पाहण्यासाठी उपलब्ध आहे.'),
                'supervisor_decision': ('पर्यवेक्षकाचा निर्णय', f'{property_name} येथील प्रतिसादाबाबत पर्यवेक्षकाने माहिती दिली आहे.'),
                'incident_closed': ('घटना बंद केली', f'{property_name} येथील घटना बंद केली आहे.'),
                'escalation': ('आपत्कालीन प्रतिसादाकडे लक्ष द्या', f'{property_name} साठी मार्शल उपलब्ध नाही. डिस्पॅच पुनरावलोकन आवश्यक आहे.'),
                'push_test': ('SecurePulse सूचना चाचणी', 'या डिव्हाइसवर पुश सूचना जोडल्या आहेत.'),
                'incident_update': ('SecurePulse घटना अपडेट', f'{property_name} साठी अपडेट आहे. पाहण्यासाठी SecurePulse उघडा.'),
            },
        }
        return (translations.get(language, {}).get(notification_type)
                or english.get(notification_type, english['incident_update']))
