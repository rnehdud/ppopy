"""Executable synthetic use-events, never canned engine outputs."""
from copy import deepcopy

def use(id,product,**kw):
    return dict({'id':id,'product_id':product,'site':'face','session':'morning','order':1,'mode':'sequential',
        'discomfort':'none','instruction':'none','flow':'none','tool':'hands','action':'spread','friction':'gentle',
        'label_followed':'yes','frequency':'하루 1회','amount':'소량'},**kw)

def document(*uses):return {'project':'Poppy','mode':'development_preview','name':'합성 검토 사례','uses':list(uses),'history':[]}

def cases():
    def pair(a,b,**kw):return document(use('a',a,**kw),use('b',b,order=2,**kw))
    mix={'mode':'palm_mix','mix_group':'mix1'}
    items=[
      ('mix-sun','선크림·보습제 즉석 혼합',pair('SYN-S','SYN-M',**mix),'B-G04','difference'),
      ('mix-store','두 완제품을 혼합해 보관',pair('SYN-T','SYN-M',mode='container_mix',mix_group='mix1'),'B-G04','difference'),
      ('mix-system','정확한 합성 혼합 시스템',pair('SYN-T','SYN-M',**mix,mix_contract='SYN-SYSTEM',method='specified_equal_parts'),'B-G04','exception'),
      ('normal-layers','보습제 후 선크림 순차 도포',pair('SYN-M','SYN-S'),'B-I02','aligned'),
      ('damp','촉촉한 피부의 토너·보습제',pair('SYN-T','SYN-M',skin_state='damp'),'B-M01','aligned'),
      ('no-wait','불편 없는 순차 도포',pair('SYN-T','SYN-M'),'B-I02','aligned'),
      ('pilling','밀림·흘러내림',pair('SYN-T','SYN-M',flow='pilling'),'B-I02','difference'),
      ('wait30','비타민C·카퍼, 30분 대기',pair('SYN-C','SYN-P',wait_minutes=30),'B-G18','difference'),
      ('friction','일반 토너 반복 닦기',document(use('a','SYN-T',action='wipe',tool='cotton',friction='repeated')),'B-G05','difference'),
      ('remove','표시대로 솜으로 메이크업 제거',document(use('a','SYN-X',action='wipe',tool='cotton')),'B-G05','aligned'),
      ('mask','패드를 문지르지 않고 붙이기',document(use('a','SYN-F',action='attach',tool='pad')),'B-G05','aligned'),
      ('acid-friction','각질 패드·레티노이드·마찰',document(use('a','SYN-A',action='wipe',tool='pad',friction='strong'),use('b','SYN-R')),'B-G13','difference'),
      ('copper','순수 비타민C·카퍼 같은 회차',pair('SYN-C','SYN-P'),'B-G18','difference'),
      ('derivative','유도체·카퍼는 일괄 확대하지 않음',pair('SYN-D','SYN-P'),'B-G18',None),
      ('general','일반 펩타이드로 확대하지 않음',pair('SYN-C','SYN-G'),'B-G18',None),
      ('compound','단일 복합 완제품',document(use('a','SYN-B')),'B-G18',None),
      ('different-session','다른 회차·같은 부위',document(use('a','SYN-C'),use('b','SYN-P',session='evening')),'B-G18','not_applicable'),
      ('different-site','같은 회차·다른 부위',document(use('a','SYN-C'),use('b','SYN-P',site='neck')),'B-G18','not_applicable'),
      ('unknown','미등록 제품·모르는 사용행동',document(use('a','TEMP-1',temporary_name='확인할 제품',site='unknown',mode='unknown')),'B-G18',None),
      ('edit','추가 질문·답 수정·재평가',document(use('a','SYN-C',site='unknown'),use('b','SYN-P')),'B-G18','unknown')]
    return [{'id':i,'name':name,'input':doc,'expected_card':c,'expected_status':s,'kind':'synthetic'} for i,name,doc,c,s in items]

def menu():
    chosen=['mix-sun','mix-system','normal-layers','pilling','friction','mask','acid-friction','copper','derivative','edit']
    return [deepcopy(c) for c in cases() if c['id'] in chosen]
