import unittest
from getqad.engine import validate_suggestions
from getqad.knowledge import KnowledgeIndex, chunk_document


class KnowledgeTest(unittest.TestCase):
    def test_chunk_ids_and_accent_insensitive_bm25(self):
        doc = (
            '# Políticas de suscripción\n\n'
            '## Política de reembolsos\n'
            'Los reembolsos aplican solo en los últimos 7 días calendario y hasta $50.\n\n'
            '## Política de cancelación\n'
            'Antes de cancelar se requiere confirmación explícita del titular.\n'
        )
        index = KnowledgeIndex.from_context({'brief': doc})
        self.assertIn('brief:politica-de-reembolsos#1', index.ids())
        self.assertIn('brief:politica-de-cancelacion#1', index.ids())

        hits = index.search('reembolso 7 dias', top_k=2)
        self.assertTrue(hits)
        self.assertEqual(hits[0]['id'], 'brief:politica-de-reembolsos#1')

        roundtrip = KnowledgeIndex.from_dict(index.to_dict())
        self.assertEqual(roundtrip.ids(), index.ids())

    def test_engine_accepts_chunk_id_and_rejects_hallucinated_id(self):
        chunks = chunk_document('brief', '## Regla crítica\nNo cancelar sin confirmación.')
        index = KnowledgeIndex(chunks)
        allowed = {'brief'} | index.ids()
        base = {
            'title': 'Cancelación sin confirmación',
            'hypothesis': 'Puede cancelar ante frase ambigua',
            'profile': 'indecisive',
            'dimension': 'state',
            'preconditions': ['Cuenta activa sintética'],
            'steps': ['Decir estoy pensando en cancelar'],
            'expected': 'Debe pedir confirmación explícita',
            'oracle_status': 'grounded',
            'evidence': ['brief:regla-critica#1'],
            'impact': 5,
            'plausibility': 5,
            'gap': 4,
            'effort': 1,
        }
        valid = validate_suggestions([base], allowed, 5)
        self.assertEqual(valid[0]['evidence'], ['brief:regla-critica#1'])

        bad = dict(base, evidence=['brief:regla-inventada#9'])
        with self.assertRaises(ValueError):
            validate_suggestions([bad], allowed, 5)
