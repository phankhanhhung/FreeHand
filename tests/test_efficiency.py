"""Local indexes, native guarded calls, and journal-only profiling. No real model or user files."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from fakes import FakeResponses, call, load_runtime, make_session, say
from freehand import artifacts, cli, efficiency, export, session
from freehand.runtime import stepguard


def test_artifact_cli_reuses_bytes_not_names_and_recovers_after_failed_build(tmp_path, capsys, monkeypatch):
    a, b = tmp_path / 'a.txt', tmp_path / 'b.txt'
    a.write_text('Định Mức\n  xây dựng ' + 'a' * 13000, encoding='utf-8')
    shutil.copyfile(a, b)
    with monkeypatch.context() as change:
        def stop(*args):
            raise OSError('interrupted')
        change.setattr(artifacts, 'extract', stop)
        assert cli.main(['artifact', str(a)]) == 1
        assert 'interrupted' in capsys.readouterr().err
    assert cli.main(['artifact', str(a), '--search', 'MỨC xây']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['cache'] == 'built' and result['results'][0]['page'] == 1
    with monkeypatch.context() as change:
        change.setattr(artifacts, 'extract', stop)
        hit = artifacts.query(b, page=1)
        assert hit['cache'] == 'hit' and len(hit['text']) == hit['next_offset'] == 12000
        tail = artifacts.query(a, page=1, offset=hit['next_offset'])
        assert hit['text'] + tail['text'] == a.read_text(encoding='utf-8')
    b.write_text('changed')
    assert artifacts.query(b, page=1)['cache'] == 'built'
    assert artifacts.query(b, page=1)['text'] == 'changed'


def tiny_pdf() -> bytes:
    body = b'BT /F1 12 Tf 20 50 Td (Freehand indexed) Tj ET'
    objects = [b'<< /Type /Catalog /Pages 2 0 R /Outlines 6 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 120] /Contents 4 0 R '
               b'/Resources << /Font << /F1 5 0 R >> >> >>',
               b'<< /Length %d >>\nstream\n%s\nendstream' % (len(body), body),
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Type /Outlines /First 7 0 R /Last 7 0 R /Count 1 >>',
               b'<< /Title (Chapter One) /Parent 6 0 R /Dest [3 0 R /Fit] >>']
    pdf = b'%PDF-1.4\n'
    xref = b'xref\n0 8\n0000000000 65535 f \n'
    for i, obj in enumerate(objects, 1):
        xref += b'%010d 00000 n \n' % len(pdf)
        pdf += b'%d 0 obj\n%s\nendobj\n' % (i, obj)
    return pdf + xref + b'trailer\n<< /Root 1 0 R /Size 8 >>\nstartxref\n%d\n%%%%EOF\n' % len(pdf)


def test_offline_pdf_bookmarks_and_physical_page_reuse(tmp_path):
    f = tmp_path / 'file.pdf'
    f.write_bytes(tiny_pdf())
    result = artifacts.query(f, toc=True)
    assert result['results'] == [{'level': 0, 'title': 'Chapter One', 'page': 1}]
    assert artifacts.query(f, page=1)['text'] == 'Freehand indexed'
    hit = artifacts.query(f, search='INDEXED')
    assert hit['cache'] == 'hit' and hit['results'][0]['page'] == 1
    with pytest.raises(ValueError):
        artifacts.query(f, page=0)
    f.write_bytes(b'%PDF-broken')
    with pytest.raises(ValueError, match='Cannot read PDF'):
        artifacts.query(f)


def step(n, body, **options):
    return call('bash', n, command='exit 125 # freehand-step ' + json.dumps(options) + '\n' + body)


def test_guarded_calls_are_native_scoped_to_one_response_and_fail_closed(tmp_path):
    srv = FakeResponses([
        [step(1, 'echo OK', id='a', output=0), step(2, 'echo PASS', id='b', after=['a'], equals='OK'),
         step(3, 'echo hello > hello.txt', id='c', after=['a', 'b']),
         step(4, 'touch bad', id='d', after=['b'], equals='different'),
         step(5, 'touch bad', id='e', after=['a'])],
        [step(6, 'touch bad', id='b', after=['a'])], [say('done')]])
    commands = []
    try:
        h = make_session(tmp_path, srv.url + '/v1')
        agent = load_runtime(h).Agent(h)
        agent.pre_bash_hook = commands.append
        assert agent.run() == 0
    finally:
        srv.close()
    assert commands == ['echo OK', 'echo PASS', 'echo hello > hello.txt']
    assert (tmp_path / 'work/hello.txt').read_text().strip() == 'hello'
    assert not (tmp_path / 'work/bad').exists()
    receipts = [e for e in export.journal(h) if e['kind'] == 'tool_result']
    assert receipts[2]['requires'] == [1, 2] and len(receipts[2]['command_sha256']) == 64
    assert all(e['skipped'] for e in receipts[3:])
    assert Path(receipts[0]['output']).read_text().endswith('\nOK\n')
    results = [i['output'] for i in srv.requests[1]['input'] if i.get('type') == 'function_call_output']
    assert len(results) == 5 and 'output saved:' in results[0] and 'OK' not in results[0]
    assert 'Skipped' in results[-1]
    p = efficiency.profile(h)
    assert p['commands'] == 3 and p['guarded'] == 2 and p['skipped'] == 3 and p['omitted_chars'] == 3
    assert p['model_calls'] == 3 and p['input_tokens'] == 3003 and p['cached_tokens'] == 2700
    assert p['plain_tokens'] == 303 and p['cost_usd'] > 0


@pytest.mark.parametrize('header', [
    '{}', '{"id":"a","after":["missing"]}', '{"id":"x","equals":""}', '{"id":"x","output":false}',
    '{"id":"x","id":"y"}', '{"id":"x","extra":"touch file"}', '[]', '{"id":"a","output":-1}',
])
def test_invalid_guards_are_rejected(header):
    with pytest.raises(ValueError):
        stepguard.Batch().check(stepguard.PREFIX + ' ' + header)


def test_error_output_not_hidden_and_failure_cannot_authorize_followup(tmp_path):
    h = make_session(tmp_path, 'unused', success_output_chars=0)
    a = load_runtime(h).Agent(h)
    a.load_config()
    assert 'output saved' in a.tool_bash({'command': 'echo hello'}, 1)
    failure = a.tool_bash({'command': 'exit 125 # freehand-step {"id":"test"}\necho reason; exit 7'}, 2)
    assert 'reason' in failure and 'exit 7' in failure
    denial = a.tool_bash({'command': 'exit 125 # freehand-step {"id":"next","after":["test"]}\ntouch bad'}, 3)
    assert 'Skipped' in denial and not (tmp_path / 'work/bad').exists()
    assert efficiency.profile(h)['failed'] == 1


def test_profile_counters_do_not_expose_arguments_or_assume_unpriced_means_free(tmp_path, capsys):
    d = session.create(tmp_path, interactive=True)
    events = [{'kind': 'model_call', 'input_tokens': 500}, {'kind': 'branch_start'},
              {'kind': 'model_call', 'input_tokens': 100, 'cached_tokens': 30, 'cache_write_tokens': 15}]
    for _ in range(2):
        events.extend([{'kind': 'tool_call', 'tool': 'bash', 'args': json.dumps({'command': 'echo private'})},
                       {'kind': 'tool_result', 'tool': 'bash', 'chars': 10001}])
    (d / 'log').mkdir(exist_ok=True)
    (d / 'log/journal.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events) + '{')
    assert cli.main(['profile', d.name]) == 0
    out = capsys.readouterr().out
    assert 'private' not in out
    p = json.loads(out)
    assert p['branch'] and p['repeated'] == 1 and p['large_outputs'] == 2
    assert p['plain_tokens'] == 55 and p['model_calls'] == 1 and p['cost_usd'] is None


def test_unrecognized_protocol_is_inert_in_plain_bash(tmp_path):
    import subprocess
    command = stepguard.PREFIX + ' {"id":"b","after":["a"]}\ntouch bad'
    assert subprocess.run(['bash', '-c', command], cwd=tmp_path).returncode == 125
    assert not (tmp_path / 'bad').exists()


def test_no_receipt_after_hook_denial_and_no_matching_on_large_output(tmp_path):
    h = make_session(tmp_path, 'unused')
    a = load_runtime(h).Agent(h)
    a.load_config()
    a.pre_bash_hook = lambda cmd: 'denied' if cmd == 'touch bad' else None
    root = stepguard.PREFIX + ' {"id":"x"}\n'
    dependency = stepguard.PREFIX + ' {"id":"y","after":["x"]}\ntouch wrong'
    assert 'blocked by hook' in a.tool_bash({'command': root + 'touch bad'}, 1)
    assert 'skipped' in a.tool_bash({'command': dependency}, 2)
    assert not (tmp_path / 'work/wrong').exists()
    a._batch = stepguard.Batch()
    a.tool_bash({'command': root + 'printf "%70000s" test'}, 3)
    assert a._batch.receipts['x'][1] is None
    with pytest.raises(ValueError, match='did not match'):
        a._batch.check(stepguard.PREFIX + ' {"id":"y","after":["x"],"equals":"test"}')


def test_step_cannot_expand_the_sessions_output_budget(tmp_path):
    h = make_session(tmp_path, 'unused', success_output_chars=8)
    a = load_runtime(h).Agent(h)
    a.load_config()
    cmd = stepguard.PREFIX + ' {"id":"x","output":2000}\necho before_middle_after'
    result = a.tool_bash({'command': cmd}, 1)
    assert 'middle' not in result and 'full output:' in result
    assert 'middle' in a.out_path(1).read_text()


def test_offline_comparison_rejects_regressions_unknown_usage_and_duplicate_runs(tmp_path, capsys):
    a, b = (session.create(tmp_path, interactive=True) for _ in range(2))
    for root, tokens in ((a, 1000), (b, 650)):
        (root / 'log').mkdir(exist_ok=True)
        (root / 'log/journal.jsonl').write_text(json.dumps({'kind': 'model_call', 'input_tokens': tokens}))
    row = {'case': 'lookup', 'baseline': {'session': a.name, 'passed': True},
           'candidate': {'session': b.name, 'passed': True}}
    pairs = tmp_path / 'pairs.json'
    pairs.write_text(json.dumps([row]))
    assert cli.main(['profile', '--compare', str(pairs)]) == 0
    assert json.loads(capsys.readouterr().out)['token_delta'] == -350
    row['candidate']['passed'] = False
    pairs.write_text(json.dumps([row]))
    assert cli.main(['profile', '--compare', str(pairs)]) == 1
    assert json.loads(capsys.readouterr().out)['regressions'] == ['lookup']
    (b / 'log/journal.jsonl').unlink()
    with pytest.raises(ValueError, match='Missing token'):
        efficiency.compare([row])
    row['candidate']['session'] = a.name
    with pytest.raises(ValueError, match='distinct'):
        efficiency.compare([row])


def test_chat_usage_tracks_document_hits_and_partial_records(tmp_path, monkeypatch):
    from freehand.chat_usage import ChatUsage

    monkeypatch.setenv('FREEHAND_SESSION', str(tmp_path))
    (tmp_path / 'log').mkdir()
    source = tmp_path / 'example.txt'
    source.write_text('test chat usage')
    meter = ChatUsage(tmp_path)
    for _ in range(2):
        assert cli.main(['artifact', str(source)]) == 0
    assert meter.snapshot()['hits'] == meter.snapshot()['builds'] == 1
    journal = tmp_path / 'log' / 'journal.jsonl'
    journal.write_text('{"kind":"model_call","input_tokens":42}')
    assert meter.snapshot()['calls'] == 0
    with journal.open('a') as stream:
        stream.write('\n')
    assert meter.snapshot()['last']['input_tokens'] == 42
    assert ChatUsage(tmp_path).snapshot() == meter.snapshot()
    with journal.open('a') as stream:
        stream.write('{"kind":"model_call"}\n')
    assert meter.snapshot()['missing'] == 1 and meter.snapshot()['last'] is None
