import io, json, tempfile, unittest
from pathlib import Path
import whos_listening as w


def node(i, cls, name='n', client=None, **p):
    props = {'media.class': cls, 'node.name': name, **p}
    if client: props['client.id'] = client
    return {'id': i, 'type': 'PipeWire:Interface:Node', 'info': {'props': props}}


def client(i, binary, **p): return {'id': i, 'type': 'PipeWire:Interface:Client', 'info': {'props': {'application.process.binary': binary, **p}}}
def link(i, a, b, state='active'): return {'id': i, 'type': 'PipeWire:Interface:Link', 'info': {'output-node-id': a, 'input-node-id': b, 'state': state}}


class Kinds(unittest.TestCase):
    def see(self, *o): g = w.Graph(); g.update(o); return set(g.active())
    def test_microphone(self):
        self.assertEqual(self.see(node(1, 'Audio/Source'), client(9, 'vesktop.bin'), node(2, 'Stream/Input/Audio', client=9), link(3, 1, 2)), {('vesktop', 'mic')})
    def test_computer_sound_is_not_the_microphone(self):
        self.assertEqual(self.see(node(1, 'Audio/Sink'), node(2, 'Stream/Input/Audio', 'rec'), link(3, 1, 2)), {('rec', 'sound')})
    def test_screen(self):
        self.assertEqual(self.see(node(1, 'Stream/Output/Video', 'kwin'), node(2, 'Stream/Input/Video', 'obs'), link(3, 1, 2)), {('obs', 'screen')})
        self.assertEqual(self.see(node(1, 'Video/Source', 'gnome-shell'), node(2, 'Stream/Input/Video', 'obs'), link(3, 1, 2)), {('obs', 'screen')})
    def test_camera(self):
        self.assertEqual(self.see(node(1, 'Video/Source', 'v4l2_input.cam'), node(2, 'Stream/Input/Video', 'zoom'), link(3, 1, 2)), {('zoom', 'camera')})
    def test_paused_is_not_listening(self):
        self.assertEqual(self.see(node(1, 'Audio/Source'), node(2, 'Stream/Input/Audio'), link(3, 1, 2, 'paused')), set())
    def test_playing_music_is_not_listening(self):
        self.assertEqual(self.see(node(1, 'Stream/Output/Audio'), node(2, 'Audio/Sink'), link(3, 1, 2)), set())
    def test_noise_filter_is_not_an_app(self):
        g = {'node.link-group': 'f'}
        self.assertEqual(self.see(node(1, 'Audio/Source'), node(2, 'Stream/Input/Audio', 'filter', **g), node(4, 'Audio/Source', 'clean', **g), link(3, 1, 2)), set())
    def test_app_that_stops(self):
        g = w.Graph(); g.update([node(1, 'Audio/Source'), node(2, 'Stream/Input/Audio', 'a'), link(3, 1, 2)]); self.assertTrue(g.active())
        g.update([{'id': 3, 'info': None}]); self.assertFalse(g.active())


class Saved(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.p = Path(self.d.name) / 'h/x.db'
    def tearDown(self): self.d.cleanup()
    def test_start_and_end(self):
        h = w.History(self.p); h.begin(0); a = {('app', 'mic'): {'flatpak': '', 'source': 's'}}
        self.assertEqual(h.update(a, 10), [('app', 'mic', True)]); self.assertEqual(h.update(a, 20), []); h.update({}, 25)
        self.assertEqual(h.since(0)[0][4:], (10, 25, 1)); self.assertEqual(h.update(a, 30), [('app', 'mic', False)]); h.close(40)
    def test_crash_keeps_last_seen_time(self):
        h = w.History(self.p); h.begin(0); h.update({('app', 'mic'): {'flatpak': '', 'source': ''}}, 10); h.beat(40); h.db.close()
        h = w.History(self.p); h.begin(500); self.assertEqual(h.since(0)[0][4:], (10, 40, 1)); h.close(501)
    def test_only_you_can_read_it(self):
        w.History(self.p).db.close(); self.assertEqual(self.p.stat().st_mode & 0o777, 0o600)
    def test_stream_of_lists(self):
        got = []; w.read_changes(io.StringIO('[\n  {"id": 1}\n]\n[\n  {"id": 2}\n]\n'), got.append); self.assertEqual(got, [[{'id': 1}], [{'id': 2}]])


if __name__ == '__main__': unittest.main()
