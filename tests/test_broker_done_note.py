"""A turn he started himself ends with one quiet notification; a fast one or a job's does not."""
from unittest.mock import patch
from commandcenter import broker, inbox, registry, transcript
from tests.harness import Case


class DoneNote(Case):
    def test_only_his_slow_turns_notify(self):
        rec = registry.create('Crow', str(self.dir / 'ergo/crow'))
        with patch.object(transcript, 'last_message', return_value='Fixed it. Tests pass.'), \
                patch.object(inbox, 'add', return_value={'id': 'x'}) as add:
            self.assertIsNone(broker._tell_done(rec['id']))            # nobody sent anything
            broker.his_message(rec['id'])
            self.assertIsNone(broker._tell_done(rec['id']))            # answered at once
            broker.his_message(rec['id'])
            broker._his_turn[rec['id']] -= 60
            self.assertEqual(broker._tell_done(rec['id']), {'id': 'x'})
        self.assertEqual(add.call_args.args[1], 'Crow is done: Fixed it')
        self.assertEqual(add.call_args.kwargs['kind'], 'note')
