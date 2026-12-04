"""Weather remains optional across saved v1 sessions and packaged workers."""
from copy import deepcopy
import json
import subprocess
import sys
from zipfile import ZipFile

import pytest

from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.v3_contracts import RuntimeTurnRequestV3
from tools.ios_lambda_runtime import export_session, restore_session
from tools.package_ios_lambda_runtime import build


def test_pre_weather_v1_session_restores_unknown_region_without_weakening_validation():
    hub = ControlPlaneV3()
    hub.handle_turn_sync(RuntimeTurnRequestV3(request_id='legacy-weather-session'))
    state = export_session(hub, 'legacy-weather-session')
    state['values'].pop('weather_region')
    original = deepcopy(state)
    resumed = ControlPlaneV3()
    restore_session(resumed, state, 'legacy-weather-session')
    restored = export_session(resumed, 'legacy-weather-session')
    assert restored['values'].pop('weather_region') is None
    assert restored == original == state
    invalid = deepcopy(state)
    invalid['values'].pop('turn_index')
    with pytest.raises(ValueError):
        restore_session(ControlPlaneV3(), invalid, 'legacy-weather-session')
    with pytest.raises(ValueError):
        restore_session(ControlPlaneV3(), state, 'another-session')


def test_weather_region_survives_json_cold_start():
    hub = ControlPlaneV3()
    hub.handle_turn_sync(RuntimeTurnRequestV3(request_id='region-session', weather_region='busan'))
    state = json.loads(json.dumps(export_session(hub, 'region-session')))
    resumed = ControlPlaneV3()
    restore_session(resumed, state, 'region-session')
    assert export_session(resumed, 'region-session') == state
    assert resumed._sessions['region-session'].weather_region == 'busan'


def test_packaged_worker_imports_with_weather_policy_without_source_checkout(tmp_path):
    archive = tmp_path / 'runtime.zip'
    build(archive)
    extracted = tmp_path / 'extracted'
    with ZipFile(archive) as bundle:
        bundle.extractall(extracted)
    script = (
        "import sys;sys.path.insert(0,sys.argv[1]);"
        "import tools.ios_lambda_runtime;"
        "from beauty_agent.weather import POLICY;"
        "assert POLICY['schema_version']=='kma-slm-context-v1';"
        "assert POLICY['timeout_seconds']==2.0"
    )
    result = subprocess.run([sys.executable, '-I', '-c', script, str(extracted)],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
