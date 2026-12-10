"""Resolve a reviewed Upper22 bundle by its original recording ID."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


PACKAGE = Path(__file__).resolve().parent
RECORDINGS = PACKAGE / 'recordings'
LEGACY_APPROVAL = PACKAGE / 'recording_test_source.json'
LEGACY_SOURCE = Path('/home/walker/.upper22-whole-recording.YwPN27/whole-source.json')
LEGACY_JOB = '8f89b012cec84b229acf7d215ec80117'
SESSION = re.compile(r'teleop_\d{8}_\d{6}_[0-9a-f]{8}')


class PreflightRequired(ValueError):
    """A saved recording needs a bundle for this process or hold."""


def read_object(path):
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('本体回放记录格式无效')
    return value


def checked_bytes(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f'本体文件摘要不匹配：{path.name}')
    return raw


@dataclass(frozen=True)
class RecordingBundle:
    approval: dict
    source: Path
    plan: Path
    return_plan: Path
    evidence: Path | None = None

    def check_identity(self, identity):
        if self.approval.get('guard_release_id') != identity.get('release_id') or (
                self.evidence is not None and self.approval.get('guard_identity') != identity):
            raise PreflightRequired('本体写入保护进程已变化，等待重新预检')


def recording_bundle(session):
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        raise ValueError('录制编号无效')
    root = RECORDINGS / session
    folder = root
    pointer = root / 'auto_current.json'
    if pointer.is_file():
        revision = read_object(pointer).get('revision', '')
        if not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{64}', revision):
            raise ValueError('录制预检版本无效')
        folder = root / 'revisions' / revision
    review = folder / 'approval.json'
    if review.is_file():
        if folder.resolve() != folder:
            raise ValueError('录制凭证目录无效')
        approval = read_object(review)
        if approval.get('schema') != 'cruzr_upper22_recording_review_v1' or approval.get('session') != session:
            raise ValueError('本体录制凭证与所选录制不匹配')
        report = json.loads(checked_bytes(folder / 'preflight.json', approval.get('preflight_sha256')))
        if (report.get('state') != 'passed' or report.get('native_writer_preflight') is not True or
                report.get('session') != session or report.get('speed') != approval.get('speed') or
                report.get('source_sha256') != approval.get('sha256') or
                report.get('guard_identity') != approval.get('guard_identity') or
                report.get('desktop_plan_sha256') != approval.get('desktop_plan_sha256') or
                report.get('desktop_return_sha256') != approval.get('desktop_return_sha256')):
            raise ValueError('本体离线预检报告与轨迹不匹配')
        evidence = root / 'qualification.json'
        if folder != root:
            key = hashlib.sha256(json.dumps([approval['guard_identity'], approval['sha256'], approval.get('speed')],
                                            sort_keys=True).encode()).hexdigest()
            current = root / f'qualification-{key}.json'
            if approval.get('speed') is not None or current.is_file() or not evidence.is_file() or (
                    read_object(evidence).get('identity') != approval['guard_identity']):
                evidence = current
        return RecordingBundle(approval, folder / 'source.json', folder / 'prepared.json',
                               folder / 'return.json', evidence)
    preflight = folder / 'preflight.json'
    if preflight.is_file():
        report = read_object(preflight)
        if report.get('session') == session and report.get('state') == 'blocked':
            raise ValueError('预检未通过：' + str(report.get('message', '请检查离线报告')))
    approval = read_object(LEGACY_APPROVAL) if LEGACY_APPROVAL.is_file() else {}
    if approval.get('session') != session:
        raise PreflightRequired('录制已保存，等待本体回放预检')
    return RecordingBundle(approval, LEGACY_SOURCE, PACKAGE / 'desktop_prepared.json',
                           PACKAGE / 'desktop_return.json')


def check_source(source, bundle, digest):
    if (not isinstance(source, dict) or not re.fullmatch('[0-9a-f]{64}', bundle.approval.get('sha256', '')) or
            any(source.get(k) != bundle.approval.get(k)
            for k in ('session', 'sha256', 'manual_interval')) or
            source.get('head_policy') != 'hold_at_start' or source.get('grip_policy') != 'cruzr_pico_mode0_slew' or
            source.get('sha256') != digest({k: v for k, v in source.items() if k != 'sha256'})):
        raise ValueError('整段实机验收轨迹与已核对的录制来源不一致')
    return bundle.approval


def verify_handoff(bundle, identity, root):
    """Require evidence from this exact guard process for a qualified replay."""
    bundle.check_identity(identity)
    if bundle.evidence is not None and not bundle.evidence.exists():
        return False
    evidence = read_object(bundle.evidence) if bundle.evidence else {'job': LEGACY_JOB}
    job = evidence.get('job')
    if not isinstance(job, str) or not re.fullmatch('[0-9a-f]{32}', job):
        raise ValueError('本体实机验收凭证编号无效')
    folder = root / job
    request = read_object(folder / 'request.json')
    result = read_object(folder / 'result.json')
    end = read_object(folder / 'supervisor_result.json')
    if (request.get('identity') != identity or not result.get('successful') or not result.get('feedback_verified') or
            not result.get('hold_verified') or not end.get('matching_fence_resolved') or
            request.get('session') != result.get('session') or request.get('goal_id') != result.get('goal_id')):
        raise ValueError('当前本体和录制的实机验收凭证不匹配')
    if bundle.evidence is not None:
        if (request.get('desktop_return') or evidence.get('identity') != identity or
                evidence.get('session') != bundle.approval['session'] or
                evidence.get('source_sha256') != bundle.approval['sha256'] or
                evidence.get('speed') != bundle.approval.get('speed')):
            raise ValueError('本体实机验收凭证来源不匹配')
    recorded = read_object(folder / 'recorded_plan.json')
    if (recorded.get('session') != bundle.approval['session'] or recorded.get('sha256') != bundle.approval['sha256']):
        raise ValueError('本体实机验收结果与原录制不匹配')
    return True
