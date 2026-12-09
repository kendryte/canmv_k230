"""Run the media worker against a deterministic demuxer and clock.

The loader strips top-level imports because board modules cannot load under
CPython. Names used by the tested paths must be supplied in the mock namespace.
"""
import _thread
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace as Struct
from unittest.mock import Mock


def worker_module():
    path = Path(__file__).resolve().parents[2] / "port/builtin_py/media/player.py"
    tree = ast.parse(path.read_text())
    tree.body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
    ns = dict(_thread=_thread, k_mp4_frame_data_s=Struct, k_mp4_config_s=Struct,
              k_mp4_video_info_s=Struct, k_mp4_audio_info_s=Struct,
              k_u64_ptr=lambda: Struct(value=1), K_MP4_CODEC_ID_H264=0,
              K_MP4_CODEC_ID_H265=1, K_MP4_CODEC_ID_G711A=2, K_MP4_CODEC_ID_G711U=3,
              uctypes=Struct(bytes_at=lambda data, length: data[:length]))
    exec(compile(tree, str(path), "exec"), ns)
    return ns


class PlayerWorkerTests(unittest.TestCase):
    def setUp(self):
        self.ns = worker_module()
        self.now = 0
        self.ns["time"] = Struct(ticks_ms=lambda: self.now, ticks_diff=lambda a, b: a - b,
                                 sleep_ms=self.sleep)
        self.player = self.ns["Player"]()
        self.player.audio_track = self.player.video_track = True
        self.player.audio_info = Struct(sample_rate=8000, channels=1)
        self.player.audio_out_stream = Struct(get_play_pts=lambda: 0)
        self.player.vdec = Struct(decode=Mock(return_value=True))
        self.player.callback = Mock()
        self.player._thread_running = True
        self.player.play_status = self.ns["PLAY_START"]

    def sleep(self, ms):
        self.now += ms

    def test_stalled_audio_clock_paces_video_tail_to_eof(self):
        pts = iter(range(0, 1_000_001, 40_000))

        def demux(handle, frame):
            stamp = next(pts, None)
            frame.eof = stamp is None
            frame.codec_id, frame.time_stamp = 0, stamp
            frame.data, frame.data_length = b"v", 1
            return 0

        self.ns["kd_mp4_get_frame"] = demux
        self.player._do_file_data()
        self.assertEqual(self.now, 1000)
        self.assertEqual(self.player.vdec.decode.call_count, 26)
        self.assertEqual(self.player.cur_time_ms, 1000)
        self.player.callback.assert_called_once_with(self.ns["K_PLAYER_EVENT_EOF"], 0)
        self.assertTrue(self.player._play_finishing)

    def test_stereo_g711_uses_full_period_and_advances_pts(self):
        self.player.audio_info.channels = 2
        self.player.adec = Struct(decode=Mock(side_effect=lambda data: data * 2))
        self.player.audio_out_stream.write = Mock()
        periods = [bytes([i]) * 640 for i in range(1, 4)]
        samples = b"".join(periods)
        packets = iter([(123_000, samples[:320]), (143_000, samples[320:])])

        def demux(handle, frame):
            packet = next(packets, None)
            frame.eof = packet is None
            if packet is not None:
                frame.time_stamp, frame.data = packet
                frame.codec_id, frame.data_length = self.ns["K_MP4_CODEC_ID_G711U"], len(frame.data)
            return 0

        self.ns["kd_mp4_get_frame"] = demux
        self.player._do_file_data()
        self.assertEqual([call.args[0] for call in self.player.adec.decode.call_args_list], periods)
        writes = self.player.audio_out_stream.write.call_args_list
        self.assertEqual([len(call.args[0]) for call in writes], [1280, 1280, 1280])
        self.assertEqual([call.kwargs["pts_ms"] for call in writes], [123, 163, 203])

    def test_seek_after_last_video_pts_displays_final_packet(self):
        self.player.audio_track = False
        self.player.video_info = Struct(width=320, height=240)
        self.player._seek_pending = True
        self.player._seek_target_ms = 120
        self.ns["kd_mp4_seek"] = Mock(return_value=0)
        events = Mock()
        self.ns["Display"] = Struct(LAYER_VIDEO0=0, bind_layer=events.bind,
                                    unbind_layer=events.unbind)
        self.player.vdec = Struct(decode=events.decode, drain_output=events.drain,
                                  reset=events.reset, bind_info=lambda **kw: {},
                                  get_vdec_channel=lambda: 0)
        events.decode.return_value = True
        packets = iter([(0, b"key"), (40_000, b"p1"), (80_000, b"p2")])

        def demux(handle, frame):
            packet = next(packets, None)
            frame.eof = packet is None
            if packet is not None:
                frame.time_stamp, frame.data = packet
                frame.codec_id, frame.data_length = self.ns["K_MP4_CODEC_ID_H264"], len(frame.data)
            return 0

        self.ns["kd_mp4_get_frame"] = demux
        self.player._do_file_data()
        self.assertEqual([entry[0] for entry in events.mock_calls],
                         ["unbind", "reset", "decode", "drain", "decode", "drain",
                          "drain", "bind", "decode"])
        self.assertEqual(events.drain.call_args.kwargs["expected_frames"], 2)
        self.assertEqual(events.decode.call_args.args, (b"p2",))
        self.assertEqual(events.decode.call_args.kwargs["pts"], 80)
        self.player.callback.assert_called_once_with(self.ns["K_PLAYER_EVENT_EOF"], 0)

    def test_demux_failure_is_not_eof(self):
        self.ns["kd_mp4_get_frame"] = lambda handle, frame: -1
        with self.assertRaisesRegex(OSError, "get frame data failed"):
            self.player._do_file_data()
        self.player.callback.assert_not_called()
        self.assertFalse(self.player._thread_running)
        self.assertFalse(self.player._play_finishing)
        self.assertEqual(self.player.play_status, self.ns["PLAY_STOP"])


if __name__ == "__main__":
    unittest.main()
