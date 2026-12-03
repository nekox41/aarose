import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from injection.game.download_gate import LaunchGate

class GateTests(unittest.TestCase):
    def client(self,phase='GameStart'):
        client=Mock(ok=True);client.base='https://localhost'
        client.session.get.return_value.json.return_value=phase
        client.session.get.return_value.ok=True
        return client

    def test_only_configured_game_is_closed_and_connection_handed_off(self):
        gate=LaunchGate();gate.stop=Mock();gate.stop.wait.return_value=False;gate.stop.is_set.return_value=False
        client=self.client()
        game=Mock(info={'exe':str(Path('testgame/League of Legends.exe').resolve()),'create_time':100,'name':'League of Legends.exe'})
        other=Mock(info={'exe':str(Path('other/League of Legends.exe').resolve()),'create_time':100,'name':'League of Legends.exe'})
        with patch('lcu.core.lcu_connection.LCUConnection',return_value=client),patch('injection.game.download_gate.psutil.process_iter',return_value=[other,game]),patch('injection.game.download_gate.kill_game',return_value=True) as kill:
            gate.watch('testgame',100)
            kill.assert_called_once_with(game)
            self.assertIs(gate.take(),client)
            self.assertIsNone(gate.take())

    def test_finished_match_is_not_interrupted(self):
        gate=LaunchGate();gate.stop=Mock();gate.stop.wait.side_effect=[False,True]
        with patch('lcu.core.lcu_connection.LCUConnection',return_value=self.client('EndOfGame')),patch('injection.game.download_gate.kill_game') as kill:
            gate.watch('testgame',100)
            kill.assert_not_called()

    def test_failure_finish_requests_reconnect_once(self):
        gate=LaunchGate();gate.connection=self.client()
        with patch('injection.game.download_gate.reconnect_to_game') as reconnect:
            gate.finish();gate.finish()
            reconnect.assert_called_once()
