import copy
import unittest
from getqad.engine import full, lite, new_session

CONTEXT={'tests':'Select and remove topping','changes':'Price recalculation','code':'async recalculate()','brief':'Cart must match selected extras'}

def suggestion(**overrides):
    return dict(title='Race on price',hypothesis='Stale price after change',profile='impulsive',dimension='concurrency',preconditions=['Test cart'],steps=['Select topping','Add immediately'],expected='Cart matches selection',oracle_status='grounded',evidence=['brief'],impact=5,plausibility=4,gap=5,effort=2,**{}) | overrides

def response(*items):
    return dict(summary='Price change',impact=['brief: cart'],residual_risks=['Inventory unknown'],questions=['Is checkout asynchronous?'],suggestions=list(items))

def live(*items, patterns=None):
    return dict(patterns=patterns or [],open_hypotheses=['Stale price'],questions=[],suggestions=list(items))

class FakeModel:
    def __init__(self,*responses): self.responses=list(responses); self.calls=[]
    def complete(self,system,data):
        self.calls.append(copy.deepcopy(data)); return self.responses.pop(0)

class EngineTest(unittest.TestCase):
    def test_full_dedup_and_stop(self):
        model=FakeModel(response(suggestion()),response(suggestion(title='Renamed')))
        out=full(model,CONTEXT)
        self.assertEqual(out['stop_reason'],'no_novel_suggestions')
        self.assertEqual(len(out['suggestions']),1)
        self.assertEqual(out['suggestions'][0]['execution_status'],'not_executed')
        self.assertEqual(out['suggestions'][0]['risk_score'],93)
        self.assertEqual(len(model.calls[1]['previous_suggestions']),1)
    def test_full_requires_four_inputs(self):
        with self.assertRaises(ValueError): full(FakeModel(),{'brief':'text'})
    def test_round_limit(self):
        out=full(FakeModel(response(suggestion())),CONTEXT,rounds=1)
        self.assertEqual(out['stop_reason'],'round_budget')
    def test_invalid_evidence_repair(self):
        model=FakeModel(response(suggestion(evidence=['invented'])),response(suggestion()))
        full(model,CONTEXT,rounds=1)
        self.assertIn('repair',model.calls[1])
    def test_repeated_invalid_output_fails(self):
        with self.assertRaises(ValueError): full(FakeModel({},{}),CONTEXT,rounds=1)
    def test_context_budget(self):
        with self.assertRaises(ValueError): full(FakeModel(),CONTEXT|{'code':'a'*170000})
    def test_lite_feedback(self):
        session=new_session('Explore cart',CONTEXT)
        model=FakeModel(live(suggestion()),live(suggestion(hypothesis='Response ordering',steps=['Repeat with slow network'],evidence=['O-001','O-002'],oracle_status='inferred'),patterns=[{'description':'Price flickers','evidence':['O-001','O-002']}]))
        first=lite(model,session,'Price flickers')
        second=lite(model,session,'Price flickers again',outcome='failed',suggestion_id=first['suggestions'][0]['id'])
        self.assertEqual(second['observation']['suggestion_id'],'L-001')
        self.assertEqual(second['suggestions'][0]['id'],'L-002')
        self.assertEqual(len(model.calls[1]['events']),2)
        self.assertEqual(second['patterns'][0]['evidence'],['O-001','O-002'])
    def test_lite_failed_validation_preserves_session(self):
        session=new_session('Explore cart',{})
        prior=copy.deepcopy(session)
        invalid=live(patterns=[{'description':'Fake','evidence':['O-999']}])
        with self.assertRaises(ValueError): lite(FakeModel(invalid,invalid),session,'Observed something')
        self.assertEqual(prior,session)
    def test_lite_no_duplicate(self):
        session=new_session('Explore',CONTEXT)
        model=FakeModel(live(suggestion()),live(suggestion()))
        lite(model,session,'One')
        self.assertEqual(lite(model,session,'Two')['suggestions'],[])
    def test_feedback_requires_id(self):
        with self.assertRaises(ValueError): lite(FakeModel(),new_session('Explore',{}),'Test',outcome='failed')
    def test_invalid_score(self):
        with self.assertRaises(ValueError): full(FakeModel(response(suggestion(impact=True)),response(suggestion(impact=6))),CONTEXT,rounds=1)
    def test_grounded_oracle_requires_evidence(self):
        with self.assertRaises(ValueError): full(FakeModel(response(suggestion(evidence=[])),response(suggestion(evidence=[]))),CONTEXT,rounds=1)
