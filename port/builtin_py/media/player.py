from media.media import *
from mpp.mp4_format import *
from mpp.mp4_format_struct import *
from media.pyaudio import *
import media.g711 as g711
from mpp.payload_struct import *
import media.vdecoder as vdecoder
from media.display import *
import uctypes
import time
import _thread
import os

K_PLAYER_EVENT_EOF = 0
K_PLAYER_EVENT_PROGRESS = 1
DIV = 25

PLAY_START = 0
PLAY_STOP = 1
PLAY_PAUSE = 2

class Player:
    def __init__(self,display_type = None,display_to_ide = True):
        """Initialize the object.
        Args:
            display_type: Display device type.
            display_to_ide: Whether to send display output to the IDE.
        """
        self.mp4_cfg = k_mp4_config_s()
        self.video_info = k_mp4_video_info_s()
        self.video_track = False
        self.audio_info = k_mp4_audio_info_s()
        self.audio_track = False
        self.mp4_handle = k_u64_ptr()
        self.play_status = PLAY_STOP
        self.display_type = display_type
        self.display_to_ide = display_to_ide
        self.callback = None
        self.duration_ms = 0
        self.cur_time_ms = 0
        self.speed = 1
        self._seek_pending = False
        self._seek_target_ms = 0
        self._play_finishing = False
        self._thread_running = False
        self._ctrl_lock = _thread.allocate_lock()

    def _init_media_buffer(self):
        """Internal helper method.
        """
        if (self.audio_track):
            CHUNK = self.audio_info.sample_rate//DIV
            self.pyaudio = PyAudio()
            if (self.audio_info.codec_id == K_MP4_CODEC_ID_G711A):
                self.adec = g711.Decoder(K_PT_G711A,CHUNK)
            elif (self.audio_info.codec_id == K_MP4_CODEC_ID_G711U):
                self.adec = g711.Decoder(K_PT_G711U,CHUNK)

        if (self.video_track):
            if (self.video_info.codec_id == K_MP4_CODEC_ID_H264):
                self.vdec = vdecoder.Decoder(K_PT_H264)
            elif (self.video_info.codec_id == K_MP4_CODEC_ID_H265):
                self.vdec = vdecoder.Decoder(K_PT_H265)

            if (not self.audio_track):
                self.pyaudio = PyAudio()

        if (self.display_type == None):
            self.display_type = Display.VIRT

        if (self.display_type == Display.VIRT):
            Display.init(self.display_type,width = self.video_info.width, height = self.video_info.height, to_ide = True)
        else:
            Display.init(self.display_type,to_ide = self.display_to_ide)

        if (self.video_track):
            self.vdec.create()

        bind_info = self.vdec.bind_info(width=self.video_info.width,height=self.video_info.height,chn=self.vdec.get_vdec_channel())
        Display.bind_layer(**bind_info, layer = Display.LAYER_VIDEO0)

        if (self.audio_track):
            self.adec.create()


    def _deinit_media_buffer(self):
        """Internal helper method.
        """
        if (self.video_track):
            self.vdec.destroy()

        if (self.audio_track):
            self.adec.destroy()

        if (self.video_track):
            os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
            time.sleep(1)
            os.exitpoint(os.EXITPOINT_ENABLE)
            Display.deinit()

        self.video_track = False
        self.audio_track = False

    def _do_file_data(self):
        """Internal helper method.
        """
        frame_data = k_mp4_frame_data_s()
        base_wall_ms = None
        base_video_ms = 0
        local_speed = self.speed
        audio_channels = self.audio_info.channels if (self.audio_track and self.audio_info.channels > 0) else 1
        audio_chunk = ((self.audio_info.sample_rate // DIV) * audio_channels) if self.audio_track else 0
        audio_buf = bytearray()
        audio_buf_pts_us = 0
        pending_video = None
        video_bound = self.video_track
        seek_video_target_us = None
        seek_audio_target_us = None
        preroll_video_sent = 0
        last_preroll_video = None
        reached_eof = False

        def _stop_requested():
            return self.play_status == PLAY_STOP

        def _drain_cancelled():
            if self.play_status != PLAY_START:
                return True
            with self._ctrl_lock:
                return self._seek_pending

        def _bind_video():
            bind_info = self.vdec.bind_info(width=self.video_info.width,
                                            height=self.video_info.height,
                                            chn=self.vdec.get_vdec_channel())
            Display.bind_layer(**bind_info, layer=Display.LAYER_VIDEO0)

        try:
            while (self.play_status == PLAY_START or self.play_status == PLAY_PAUSE):
                with self._ctrl_lock:
                    do_seek = self._seek_pending
                    target_ms = self._seek_target_ms
                    self._seek_pending = False
                    cur_speed = self.speed
                if do_seek:
                    if kd_mp4_seek(self.mp4_handle.value, target_ms * 1000) == 0:
                        if self.video_track:
                            if video_bound:
                                Display.unbind_layer(Display.LAYER_VIDEO0)
                                video_bound = False
                            self.vdec.reset()
                            preroll_video_sent = 0
                            last_preroll_video = None
                            seek_video_target_us = target_ms * 1000
                        if self.audio_track:
                            self.audio_out_stream.reset()
                            seek_audio_target_us = target_ms * 1000
                        pending_video = None
                        audio_buf = bytearray()
                        audio_buf_pts_us = target_ms * 1000
                        self.cur_time_ms = target_ms
                        base_wall_ms = None
                    continue

                if cur_speed != local_speed:
                    local_speed = cur_speed
                    base_wall_ms = None
                    if local_speed > 1:
                        audio_buf = bytearray()

                if (self.play_status == PLAY_PAUSE):
                    base_wall_ms = None
                    time.sleep(0.05)
                    continue

                if pending_video is not None:
                    video_data, pts_us = pending_video
                    pending_video = None
                    is_video = True
                    is_audio = False
                else:
                    ret = kd_mp4_get_frame(self.mp4_handle.value, frame_data)
                    if (ret < 0):
                        raise OSError("get frame data failed")

                    if (frame_data.eof):
                        with self._ctrl_lock:
                            if self._seek_pending:
                                continue
                            self._play_finishing = True
                        if last_preroll_video is not None:
                            self.vdec.drain_output(expected_frames=preroll_video_sent,
                                                   timeout_ms=200,
                                                   cancel_cb=_stop_requested)
                            if not _stop_requested():
                                _bind_video()
                                data, stamp = last_preroll_video
                                self.vdec.decode(data, pts=stamp, cancel_cb=_stop_requested)
                        reached_eof = True
                        break

                    is_video = (frame_data.codec_id == K_MP4_CODEC_ID_H264 or frame_data.codec_id == K_MP4_CODEC_ID_H265)
                    is_audio = (frame_data.codec_id == K_MP4_CODEC_ID_G711A or frame_data.codec_id == K_MP4_CODEC_ID_G711U)
                    if is_video:
                        pts_us = frame_data.time_stamp
                        video_data = uctypes.bytes_at(frame_data.data, frame_data.data_length)

                if is_video:
                    pts_ms = pts_us // 1000
                    if seek_video_target_us is not None:
                        if last_preroll_video is not None:
                            data, stamp = last_preroll_video
                            last_preroll_video = None
                            if self.vdec.decode(data, pts=stamp, cancel_cb=_stop_requested):
                                preroll_video_sent += 1
                                self.vdec.drain_output(expected_frames=0)
                        if pts_us < seek_video_target_us:
                            # Keep one packet to display if the seek lands past the last video PTS.
                            last_preroll_video = (video_data, pts_ms)
                            continue
                        if preroll_video_sent > 0:
                            self.vdec.drain_output(expected_frames=preroll_video_sent,
                                                   timeout_ms=200,
                                                   cancel_cb=_drain_cancelled)
                            preroll_video_sent = 0
                            with self._ctrl_lock:
                                seek_now = self._seek_pending
                            if self.play_status == PLAY_STOP or seek_now:
                                continue
                            if self.play_status == PLAY_PAUSE:
                                pending_video = (video_data, pts_us)
                                continue
                        if not video_bound:
                            _bind_video()
                            video_bound = True
                        seek_video_target_us = None
                        base_wall_ms = None

                    if base_wall_ms is None:
                        base_wall_ms = time.ticks_ms()
                        base_video_ms = pts_ms
                    target_elapsed = (pts_ms - base_video_ms) // local_speed
                    while self.play_status == PLAY_START:
                        with self._ctrl_lock:
                            if self._seek_pending or self.speed != local_speed:
                                break
                        # The same worker feeds AO. A stalled or ended audio
                        # track must not add a timeout to every video frame.
                        elapsed = time.ticks_diff(time.ticks_ms(), base_wall_ms)
                        rem = target_elapsed - elapsed
                        if rem <= 0:
                            break
                        if self.audio_track and local_speed == 1:
                            ao_pts = self.audio_out_stream.get_play_pts()
                            if ao_pts is not None and pts_us <= ao_pts:
                                base_wall_ms = time.ticks_ms()
                                base_video_ms = pts_ms
                                break
                        time.sleep_ms(min(rem, 5))

                    with self._ctrl_lock:
                        seek_now = self._seek_pending
                        speed_changed = (self.speed != local_speed)
                    if self.play_status == PLAY_STOP or seek_now:
                        continue
                    if self.play_status == PLAY_PAUSE or speed_changed:
                        pending_video = (video_data, pts_us)
                        continue

                    if self.vdec.decode(video_data, pts=pts_ms, cancel_cb=_stop_requested):
                        self.cur_time_ms = pts_ms
                elif is_audio:
                    if local_speed == 1 and audio_chunk > 0:
                        data = uctypes.bytes_at(frame_data.data, frame_data.data_length)
                        pkt_pts_us = frame_data.time_stamp
                        if seek_audio_target_us is not None:
                            if pkt_pts_us < seek_audio_target_us:
                                skip_samples = ((seek_audio_target_us - pkt_pts_us) * self.audio_info.sample_rate) // 1000000
                                skip_bytes = skip_samples * audio_channels
                                if skip_bytes >= len(data):
                                    continue
                                if skip_bytes > 0:
                                    data = data[skip_bytes:]
                                    pkt_pts_us += (skip_samples * 1000000) // self.audio_info.sample_rate
                            seek_audio_target_us = None
                        if not audio_buf:
                            audio_buf_pts_us = pkt_pts_us
                        audio_buf.extend(data)
                        chunk_us = (audio_chunk * 1000000) // (self.audio_info.sample_rate * audio_channels)
                        pkt_off = 0
                        buf_len = len(audio_buf)
                        while buf_len - pkt_off >= audio_chunk and self.play_status == PLAY_START:
                            with self._ctrl_lock:
                                if self._seek_pending or self.speed != 1:
                                    break
                            pkt = bytes(audio_buf[pkt_off:pkt_off + audio_chunk])
                            pkt_off += audio_chunk
                            self.audio_out_stream.write(self.adec.decode(pkt),
                                                        pts_ms=audio_buf_pts_us // 1000,
                                                        timeout_ms=500,
                                                        cancel_cb=_stop_requested)
                            audio_buf_pts_us += chunk_us
                        if pkt_off > 0:
                            audio_buf = audio_buf[pkt_off:] if pkt_off < buf_len else bytearray()
        finally:
            with self._ctrl_lock:
                self._thread_running = False
                if not reached_eof:
                    self.play_status = PLAY_STOP
            if reached_eof and self.play_status != PLAY_STOP and self.callback:
                self.callback(K_PLAYER_EVENT_EOF, 0)

    def debug_codec_info(self):
        """Print media codec information.
        """
        if (self.video_track):
            if (self.video_info.codec_id == K_MP4_CODEC_ID_H264):
                print("video track h264")
            elif (self.video_info.codec_id == K_MP4_CODEC_ID_H265):
                print("video track h265")

        if (self.audio_track):
            if (self.audio_info.codec_id == K_MP4_CODEC_ID_G711A):
                print("audio track g711a")
            elif (self.audio_info.codec_id == K_MP4_CODEC_ID_G711U):
                print("audio track g711u")

    def load(self,filename):
        """Load a media file.
        Args:
            filename: Media file path.
        """
        self.mp4_cfg.config_type = K_MP4_CONFIG_DEMUXER
        self.mp4_cfg.muxer_config.file_name[:] = bytes(filename, 'utf-8')
        self.mp4_cfg.muxer_config.fmp4_flag = 0
        ret = kd_mp4_create(self.mp4_handle, self.mp4_cfg)
        if ret:
            raise OSError("kd_mp4_create failed:",filename)

        file_info = k_mp4_file_info_s()
        kd_mp4_get_file_info(self.mp4_handle.value, file_info)
        self.duration_ms = file_info.duration // 1000
        self.cur_time_ms = 0
        #print("=====file_info: track_num:",file_info.track_num,"duration:",file_info.duration)

        for i in range(file_info.track_num):
            track_info = k_mp4_track_info_s()
            ret = kd_mp4_get_track_by_index(self.mp4_handle.value, i, track_info)
            if (ret < 0):
                raise ValueError("kd_mp4_get_track_by_index failed")

            if (track_info.track_type == K_MP4_STREAM_VIDEO):
                if (track_info.video_info.codec_id == K_MP4_CODEC_ID_H264 or track_info.video_info.codec_id == K_MP4_CODEC_ID_H265):
                    self.video_track = True
                    # Nested uctypes views point inside track_info's backing
                    # buffer; keep player-owned structs across GC cycles.
                    info = track_info.video_info
                    self.video_info = k_mp4_video_info_s(width=info.width, height=info.height,
                                                         track_id=info.track_id, codec_id=info.codec_id)
                    print("    codec_id: ", self.video_info.codec_id)
                    print("    track_id: ", self.video_info.track_id)
                    print("    width: ", self.video_info.width)
                    print("    height: ", self.video_info.height)
                else:
                    print("video not support codecid:",track_info.video_info.codec_id)
            elif (track_info.track_type == K_MP4_STREAM_AUDIO):
                if (track_info.audio_info.codec_id == K_MP4_CODEC_ID_G711A or track_info.audio_info.codec_id == K_MP4_CODEC_ID_G711U):
                    self.audio_track = True
                    info = track_info.audio_info
                    self.audio_info = k_mp4_audio_info_s(channels=info.channels, sample_rate=info.sample_rate,
                                                         bit_per_sample=info.bit_per_sample, track_id=info.track_id,
                                                         codec_id=info.codec_id)
                    print("    codec_id: ", self.audio_info.codec_id)
                    print("    track_id: ", self.audio_info.track_id)
                    print("    channels: ", self.audio_info.channels)
                    print("    sample_rate: ", self.audio_info.sample_rate)
                    print("    bit_per_sample: ", self.audio_info.bit_per_sample)
                    #self.audio_info.channels = 2
                else:
                    print("audio not support codecid:",track_info.audio_info.codec_id)

        self.debug_codec_info()

        if (self.video_track == True and self.display_type == Display.ST7701):
            if (self.video_info.width > 800 or self.video_info.height > 480):
                raise ValueError("Display.ST7701 max support 800x480")
            else:
                self.video_info.width = ALIGN_UP(self.video_info.width, 16)

    def start(self):
        """Start processing.
        """
        self._init_media_buffer()

        if (self.video_track):
            self.vdec.start()

        if (self.audio_track):
            self.audio_out_stream = self.pyaudio.open(format=paInt16,
                                        channels=self.audio_info.channels,
                                        rate=self.audio_info.sample_rate,
                                        output=True,
                                        frames_per_buffer=self.audio_info.sample_rate//DIV,
                                        avsync=self.video_track)

        with self._ctrl_lock:
            self._seek_pending = False
            self._play_finishing = False
            self._thread_running = True
            self.speed = 1
            self.cur_time_ms = 0
        self.play_status = PLAY_START
        #self._do_file_data()
        try:
            _thread.start_new_thread(self._do_file_data,())
        except Exception:
            with self._ctrl_lock:
                self._thread_running = False
            self.play_status = PLAY_STOP
            raise

    def stop(self):
        """Stop processing.
        """
        with self._ctrl_lock:
            was_eof = self._play_finishing
        self.play_status = PLAY_STOP
        wait_deadline = time.ticks_add(time.ticks_ms(), 3000)
        running = False
        while True:
            with self._ctrl_lock:
                running = self._thread_running
            if not running or time.ticks_diff(wait_deadline, time.ticks_ms()) <= 0:
                break
            time.sleep_ms(10)

        if running:
            raise OSError("player worker did not stop in time")

        if (self.video_track):
            self.vdec.stop(wait_eos=was_eof)
        Display.unbind_layer(Display.LAYER_VIDEO0)

        if self.mp4_handle.value:
            ret = kd_mp4_destroy(self.mp4_handle.value)
            self.mp4_handle.value = 0
            if (ret < 0):
                raise OSError("destroy mp4 failed.")

        if (self.audio_track):
            self.audio_out_stream.stop_stream()
            self.audio_out_stream.close()

        self._deinit_media_buffer()

    def pause(self):
        """Pause processing.
        """
        self.play_status = PLAY_PAUSE

    def resume(self):
        """Resume processing.
        """
        self.play_status = PLAY_START

    def seek(self, time_ms):
        """Seek playback to time_ms (milliseconds). Returns True if queued."""
        if time_ms < 0:
            time_ms = 0
        if self.duration_ms > 0 and time_ms > self.duration_ms:
            time_ms = self.duration_ms
        with self._ctrl_lock:
            if self.play_status == PLAY_STOP or self._play_finishing:
                return False
            self._seek_target_ms = int(time_ms)
            self._seek_pending = True
        return True

    def seek_relative(self, delta_ms):
        """Seek relative to current playback position by delta_ms (milliseconds)."""
        with self._ctrl_lock:
            if self.play_status == PLAY_STOP or self._play_finishing:
                return False
            base = self._seek_target_ms if self._seek_pending else self.cur_time_ms
            target = base + int(delta_ms)
            if target < 0:
                target = 0
            if self.duration_ms > 0 and target > self.duration_ms:
                target = self.duration_ms
            self._seek_target_ms = target
            self._seek_pending = True
        return True

    def set_speed(self, speed):
        """Set playback speed multiplier (1, 2, or 4). Returns True on success."""
        if speed not in (1, 2, 4):
            raise ValueError("speed must be 1, 2, or 4")
        with self._ctrl_lock:
            if self.play_status == PLAY_STOP or self._play_finishing:
                return False
            prev = self.speed
            self.speed = speed
            if speed == 1 and prev > 1 and self.audio_track:
                self._seek_target_ms = self.cur_time_ms
                self._seek_pending = True
        return True

    def get_progress(self):
        """Return (cur_time_ms, duration_ms)."""
        return (self.cur_time_ms, self.duration_ms)

    def set_event_callback(self,callback):
        """Set the playback event callback.
        Args:
            callback: Playback event callback function.
        """
        self.callback = callback

    def destroy_mp4(self):
        """Destroy the MP4 container.
        """
        ret = kd_mp4_destroy(self.mp4_handle.value)
        if (ret < 0):
            raise OSError("destroy mp4 failed.")
