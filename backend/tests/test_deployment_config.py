"""Render Compose without starting containers or loading deployment secrets."""
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess

from cryptography.fernet import Fernet
import pytest
import yaml

from app.core.config import Settings
from scripts.init_frigate_config import seed_config


@pytest.fixture
def compose_command():
    """Select an available Compose CLI or skip rendering checks when none is installed."""
    if os.getenv('COMPOSE_BINARY'):
        return [os.environ['COMPOSE_BINARY']]
    if shutil.which('docker'):
        return ['docker', 'compose']
    if shutil.which('docker-compose'):
        return ['docker-compose']
    pytest.skip('Requires Compose CLI for configuration rendering; no daemon needed')


def render(command, overrides=None):
    """Render canonical Compose as JSON using isolated, overridable test settings.

    Ignore deployment env files, capture output and never start containers or
    print rendered credentials. Fail if configuration rendering is unsuccessful.
    """
    env = {**os.environ, 'POSTGRES_PASSWORD': 'compose-test-only',
        'MQTT_BACKEND_PASSWORD': 'compose-test-only', 'MQTT_FRIGATE_PASSWORD': 'compose-test-only',
        'DATABASE_URL': '', 'DATABASE_URL_UNPOOLED': '', 'NEON_AUTH_BASE_URL': '', 'NEON_AUTH_JWKS_URL': '',
        'AUTH_ENABLED': 'true', 'APP_ENV': 'production', 'JWT_SECRET': 'compose-test-secret-at-least-32-characters',
        'DISPATCH_NOTIFICATION_PROVIDER': 'disabled', 'MARSHAL_IDENTITY_KEY': '', 'EXPO_PUSH_ACCESS_TOKEN': '',
        'ALERT_ROUTING_DESTINATIONS': '', 'PROPERTY_ALERT_DESTINATIONS': 'null',
        'TWILIO_ACCOUNT_SID': '', 'TWILIO_AUTH_TOKEN': '',
        'TWILIO_SMS_FROM': '', 'TWILIO_VOICE_FROM': '', 'TWILIO_WHATSAPP_FROM': '',
        'EMERGENCY_POLICE_WEBHOOK_URL': '', 'EMERGENCY_FIRE_WEBHOOK_URL': '',
        'EMERGENCY_AMBULANCE_WEBHOOK_URL': '', 'EMERGENCY_WEBHOOK_SECRET': '',
        'WEBRTC_TURN_CREDENTIAL': 'compose-test-only',
        'EVIDENCE_STORAGE': 'local', 'CORS_ORIGINS': 'https://dashboard.example.test', **(overrides or {})}
    path = Path(__file__).resolve().parents[1] / 'deployment/docker-compose.yml'
    result = subprocess.run([*command, '--project-name', 'securepulse-config-check',
        '--env-file', os.devnull, '-f', str(path), 'config', '--format', 'json'],
        env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, 'Compose config must render successfully with isolated test settings'
    return json.loads(result.stdout)


def settings_from_environment(environment):
    """Parse Compose values through the same environment source as the container.

    Constructor arguments bypass BaseSettings' JSON decoding for dictionaries
    and other complex fields, including the serialized JSON value ``null``.
    """
    with pytest.MonkeyPatch.context() as patch:
        for key, value in environment.items():
            patch.setenv(key, str(value))
        return Settings(_env_file=None)


def test_default_delivery_stays_disabled_and_identity_files_have_private_persistent_storage(compose_command):
    """Check disabled delivery and a separate writable, persistent identity volume."""
    config = render(compose_command)
    backend = config['services']['backend']
    settings = settings_from_environment(backend['environment'])
    assert settings.dispatch_notification_provider == 'disabled'
    assert settings.auto_dispatch_perimeter_incidents is False
    assert not settings.marshal_identity_key and not settings.marshal_identity_insecure_test_mode
    mount = next(v for v in backend['volumes'] if v['source'] == 'marshal_identities')
    assert mount['type'] == 'volume' and not mount.get('read_only', False)
    assert 'marshal_identities' in config['volumes']
    assert PurePosixPath(settings.marshal_identity_root).is_relative_to(mount['target'])
    assert settings.marshal_identity_root != mount['target']  # application creates a private child
    assert not settings.marshal_identity_root.startswith(settings.evidence_root)
    for name, service in config['services'].items():
        if name != 'backend':
            assert not any(v.get('source') == 'marshal_identities' for v in service.get('volumes', []))


@pytest.mark.parametrize('has_legacy_config', [False, True])
def test_frigate_config_seed_preserves_existing_cameras(tmp_path, has_legacy_config):
    template = tmp_path / 'template.yml'
    template.write_text('template', encoding='utf-8')
    if has_legacy_config:
        (tmp_path / 'config.yml').write_text('legacy cameras', encoding='utf-8')
    seed_config(tmp_path, template)
    active = tmp_path / 'config.yaml'
    assert active.read_text(encoding='utf-8') == 'template'
    if has_legacy_config:
        assert (tmp_path / 'config.yml').read_text(encoding='utf-8') == 'legacy cameras'
    active.write_text('onboarded cameras', encoding='utf-8')
    seed_config(tmp_path, template)
    assert active.read_text(encoding='utf-8') == 'onboarded cameras'


def test_camera_config_and_secrets_are_mounted_by_both_services(compose_command):
    overrides = {
        'CAMERA_CREDENTIAL_KEY': Fernet.generate_key().decode(),
        'CAMERA_DISCOVERY_ALLOWED_CIDRS': '192.168.1.0/24',
        'WEBRTC_ICE_SERVERS': 'turns:turn.example.test',
        'WEBRTC_TURN_USERNAME': 'test-user',
        'WEBRTC_TURN_CREDENTIAL': 'test-password',
    }
    services = render(compose_command, overrides)['services']
    backend = services['backend']
    frigate = services['frigate']
    seed = services['frigate-config-init']
    for service in (backend, frigate, seed):
        config_mount = next(v for v in service['volumes'] if v['target'] == '/config')
        assert config_mount['source'] == 'frigate_config'
    for service in (backend, frigate):
        assert service['depends_on']['frigate-config-init']['condition'] == 'service_completed_successfully'
    assert 'config.yaml' in frigate['environment']['CONFIG_FILE']
    assert backend['environment']['FRIGATE_CONFIG_PATH'] == frigate['environment']['CONFIG_FILE']
    assert backend['environment']['FRIGATE_AUTO_RELOAD'] == 'true'
    read_mount = next(v for v in frigate['volumes'] if v['target'] == '/run/secrets')
    write_mount = next(v for v in backend['volumes']
                       if v['target'] == backend['environment']['FRIGATE_STREAM_SECRETS_DIR'])
    assert read_mount['source'] == write_mount['source'] == 'frigate_stream_secrets'
    assert read_mount['read_only'] and not write_mount.get('read_only', False)
    for key, value in overrides.items():
        assert backend['environment'][key] == value

def test_webcam_profile_keeps_existing_camera_and_transport_contract():
    backend = Path(__file__).resolve().parents[1]
    config_dir = backend / 'frigate' / 'config'
    normal = yaml.safe_load((config_dir / 'frigate.yml').read_text())
    webcam = yaml.safe_load((config_dir / 'webcam.yml').read_text())
    assert set(webcam['cameras']) == set(webcam['go2rtc']['streams']) == {'laptop_camera'}
    assert webcam['mqtt'] == normal['mqtt']
    assert webcam['go2rtc']['streams']['laptop_camera'] == normal['go2rtc']['streams']['laptop_camera']
    assert webcam['cameras']['laptop_camera']['ffmpeg'] == normal['cameras']['laptop_camera']['ffmpeg']


def test_webcam_profile_compose_mount_and_readiness(compose_command):
    services = render(compose_command, {
        'FRIGATE_CONFIG_FILE': '../frigate/config/webcam.yml',
        'RTSP_REQUIRED_PATHS': 'webcam',
    })['services']
    mount = next(volume for volume in services['frigate-config-init']['volumes']
                 if volume['target'] == '/seed/frigate.yml')
    assert Path(mount['source']).name == 'webcam.yml'
    assert mount['read_only']
    command = services['video-readiness']['command']
    assert command[command.index('--paths') + 1] == 'webcam'


@pytest.mark.parametrize('mode', ['expo', 'routing'])
def test_provider_and_identity_settings_reach_backend_configuration(compose_command, mode):
    """Check provider settings and a valid identity key survive Compose interpolation."""
    values = {'DISPATCH_NOTIFICATION_PROVIDER': mode, 'MARSHAL_IDENTITY_KEY': Fernet.generate_key().decode(),
        'EXPO_PUSH_ACCESS_TOKEN': 'test-expo-access', 'TWILIO_ACCOUNT_SID': 'test-twilio-account',
        'TWILIO_AUTH_TOKEN': 'test-twilio-auth', 'TWILIO_SMS_FROM': '+15550001',
        'TWILIO_VOICE_FROM': '+15550002', 'TWILIO_WHATSAPP_FROM': '+15550003',
        'ALERT_ROUTING_DESTINATIONS': 'sms:+15550010,emergency:police',
        'EMERGENCY_POLICE_WEBHOOK_URL': 'https://police.example.test/alerts',
        'EMERGENCY_FIRE_WEBHOOK_URL': 'https://fire.example.test/alerts',
        'EMERGENCY_AMBULANCE_WEBHOOK_URL': 'https://ambulance.example.test/alerts',
        'EMERGENCY_WEBHOOK_SECRET': 'test-agency-secret'}
    config = render(compose_command, values)
    environment = config['services']['backend']['environment']
    for key, value in values.items():
        assert environment[key] == value
    settings = settings_from_environment(environment)
    assert settings.dispatch_notification_provider == mode
    assert settings.parsed_alert_routing_destinations == ('sms:+15550010', 'emergency:police')
    Fernet(settings.marshal_identity_key.encode())


@pytest.mark.parametrize(('serialized', 'expected'), [
    ('null', None),
    ('{}', {}),
    ('{"1":["email:owner@example.test"],"2":[]}', {1: ('email:owner@example.test',), 2: ()}),
])
def test_property_alert_routing_survives_compose_json_configuration(compose_command, serialized, expected):
    environment = render(compose_command, {'PROPERTY_ALERT_DESTINATIONS': serialized})['services']['backend']['environment']
    assert environment['PROPERTY_ALERT_DESTINATIONS'] == serialized
    settings = settings_from_environment(environment)
    # None permits the global fallback; an empty mapping explicitly disables it.
    assert settings.property_alert_destinations == expected


@pytest.mark.parametrize(('configured', 'expected'), [('false', False), ('true', True)])
def test_perimeter_dispatch_opt_in_reaches_container_settings(compose_command, configured, expected):
    environment = render(compose_command, {'AUTO_DISPATCH_PERIMETER_INCIDENTS': configured})['services']['backend']['environment']
    assert settings_from_environment(environment).auto_dispatch_perimeter_incidents is expected
