"""Regenerate the offline, synthetic door inspection example with a local kf executable."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
KF = os.environ.get('KF_BIN', 'kf')


def run(*args):
    return subprocess.check_output([KF, '--path', ROOT, *args], cwd=ROOT, encoding='utf-8', timeout=30)


def main():
    print(run('check', 'doorway.k').strip())
    answers = {}
    for name, expected in [('SourceOnly', None), ('Below', False), ('Overlap', None),
                           ('Above', True), ('UnknownDoor', None)]:
        result = json.loads(run('--trust', 'ask', 'doorway.k', '-s', name, '-q', 'd.meetsMinimum', '--json',
                                '--no-retry'))
        value = (result.get('value') or {}).get('value')
        print(name, result['execution'], result.get('logical'), value)
        status = 'undetermined' if expected is None else 'proven'
        if result['execution'] != 'completed' or result.get('logical') != status or value is not expected:
            raise ValueError(f'Unexpected result: {name}')
        answers[name] = result
    raw = json.dumps(answers, ensure_ascii=False, indent=1)
    template = (ROOT / 'template.html').read_text(encoding='utf-8')
    html = template.replace('/*DATA*/', raw.replace('</', '<\\/'))
    (ROOT / 'answers.json').write_text(raw + '\n', encoding='utf-8')
    (ROOT / 'index.html').write_text(html, encoding='utf-8')


if __name__ == '__main__':
    main()
