"""Structured links admit reviewed inputs only when they refer to the right instrument and scope."""
import json
import os

import pytest

from freehand import cli, document_effect_review as review
from freehand.document_structure import digest
from test_document_effect import value
from test_document_review import MAIL

RULES = ('Điều 1. Các bên\n1.1. Đại diện có thẩm quyền: bà Hà Lan, hộp thư a@lan.test.\n'
         '1.2. Đại diện có thẩm quyền: ông Lê Bảo, hộp thư b@bao.test.\n'
         '1.4. Chỉ Nhà xưởng số 2.\n1.5. Hai đại diện thỏa thuận đơn giá.\n'
         'Điều 2. Hình thức\n2.1. Theo tên miền.\n2.2. Có thư hoặc biên bản hai chữ ký.')
SUPPORT = [
    'Giấy ủy quyền UQ-01: bà Hà Lan được duyệt đơn giá từ 01/03/2025 tới trước 01/07/2025.',
    'Giấy ủy quyền UQ-02: ông Lê Bảo được duyệt đơn giá từ 01/03/2025 tới trước 01/07/2025.',
    'Thu hồi UQ-02 quyền duyệt đơn giá của ông Lê Bảo từ 12/04/2025.',
    'Thu hồi UQ-03 quyền duyệt đơn giá của ông Lê Bảo từ 12/04/2025.',
    'Biên bản BB-06, chính thức, về cùng đề nghị.',
    'BB-06 có chữ ký của bà Hà Lan.',
    'BB-06 có chữ ký của ông Lê Bảo.',
    'BB-07 có chữ ký của ông Lê Bảo.',
    'Giả định rà đủ hồ sơ và điều kiện trao đổi.',
]


def refs(line):
    return [dict(doc='support', block=f'1:{line}', quote=SUPPORT[line-1])]


def grant(line, role, holder):
    return dict(instrument=f'UQ-0{line}', holder=holder, role=role, act='unit_price', identity=True,
                recognized=True, start='2025-03-01', until='2025-07-01', revocations_complete=True,
                evidence=refs(line))


@pytest.fixture
def prepare(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path/'home'))
    monkeypatch.setattr(review, 'D2', digest(RULES))

    def call(*args):
        rc = cli.main(['document', *map(str, args)])
        out, err = capsys.readouterr()
        assert rc == 0 and not err, err
        return json.loads(out)

    for name,text in [('rules',RULES),('letters',MAIL+' Nhà xưởng số 2.'),('support','\n'.join(SUPPORT))]:
        f=tmp_path/name
        f.write_text(text,encoding='utf-8')
        call('extract',f,'--doc',name,'--out',tmp_path/(name+'.json'))
    args=['effect',tmp_path/'letters','--doc','letters','--ir',tmp_path/'letters.json',
          '--rules',tmp_path/'rules','--rules-doc','rules','--rules-ir',tmp_path/'rules.json','--profile','d2',
          '--request-line','1:8','--line','1:16','--support',tmp_path/'support','--support-doc','support',
          '--support-ir',tmp_path/'support.json']
    if kf:=os.getenv('FREEHAND_TEST_KF'):
        args.extend(['--kf',kf])
    return call,args,tmp_path/'plan.json'


@pytest.mark.skipif(not os.getenv('FREEHAND_TEST_KF'), reason='requires real kf')
@pytest.mark.parametrize('case,email,minutes,effective', [
    ('paired',True,None,True), ('drop_grant',None,None,None), ('wrong_role',None,None,None),
    ('wrong_doc',None,None,None), ('wrong_date',None,None,None), ('revoked',False,None,None),
    ('other_instrument',None,None,None), ('minutes',None,True,True), ('wrong_record',None,None,None),
    ('wrong_signer_role',None,None,None), ('remove_scope',True,None,None),
])
def test_structural_links_and_missing_evidence(prepare,case,email,minutes,effective):
    call,args,f=prepare
    r=call(*args)
    plan=r['template']
    assert r['selected']['request']['named_role']=='owner' and r['selected']['reply']['named_role']=='contractor'
    plan['projects']=[dict(evidence=[dict(doc='letters',block=r['selected']['reply']['block'],quote='Nhà xưởng số 2')])]
    plan['facts']=[dict(input=k,value=True,evidence=refs(9)) for k in (
        'emailTerms','oppositeParties','emailChannel','replyAssent')]
    plan['request']=[grant(1,'owner','Hà Lan')]
    g=grant(2,'contractor','Lê Bảo')
    plan['reply']=[g]
    if case=='wrong_role':
        g['role']='owner'
    elif case=='wrong_doc':
        g['evidence']=refs(1)
    elif case=='wrong_date':
        g['start']='2025-03-02'
    elif case in ('revoked','other_instrument'):
        g['revocations']=[dict(instrument='UQ-02' if case=='revoked' else 'UQ-03',holder='Lê Bảo',
                               act='unit_price',at='2025-04-12',evidence=refs(3 if case=='revoked' else 4))]
        plan['facts'] += [dict(input='replyComplete',value=True,evidence=refs(9))]
    elif case=='remove_scope':
        plan['projects']=[]
    if case in ('drop_grant','minutes','wrong_record','wrong_signer_role'):
        plan['reply']=[]
    if case in ('minutes','wrong_record','wrong_signer_role'):
        plan['minutes']=[dict(record='BB-06',same=True,final=True,evidence=refs(5),signatures=[
            dict(record='BB-06',role='owner',signer='Hà Lan',authority=True,evidence=refs(6)),
            dict(record='BB-06',role='owner' if case=='wrong_signer_role' else 'contractor',signer='Lê Bảo',
                 authority=True,evidence=refs(8 if case=='wrong_record' else 7)),
        ])]
    f.write_text(json.dumps(plan),encoding='utf-8')
    r=call(*args,'--plan',f,'--evaluate')
    assert [value(r,k) for k in ('emailRoute','minutesRoute','effective')]==[email,minutes,effective]
    assert 'p.directorGate' not in r['results'] and not r['published'] and not r['model_calls']
    if case in ('wrong_role','wrong_doc','wrong_date','wrong_record','wrong_signer_role','other_instrument'):
        assert r['link_gaps']


def test_dates_must_bind_to_their_role_not_just_appear_in_the_quote():
    q = 'từ 01/03/2025 tới trước 01/07/2025'
    assert review.has_date(q,'2025-03-01','start') and review.has_date(q,'2025-07-01','end')
    assert not review.has_date(q,'2025-07-01','start') and not review.has_date(q,'2025-03-01','end')
    assert not review.has_date(q+' hoặc từ 01/06/2025','2025-03-01','start')
